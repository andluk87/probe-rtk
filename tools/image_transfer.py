"""Resumable initial image upload shared by WebGUI and CLI."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess as sp
import sys
import tempfile
import threading
import time

from joblog import diagnostic_pipe
from image_identity import fingerprint, inspect_image

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "state/images"
DELAYS = (5, 10, 20, 30, 60)


def checksum(path):
    digest = hashlib.sha256()
    with path.open("rb") as src:
        for chunk in iter(lambda: src.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def archive_for(image, log):
    # Return an open descriptor so another installation can safely rotate the cache.
    CACHE.mkdir(parents=True, exist_ok=True, mode=0o700)
    name = image.split(":")[1]
    with (CACHE / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for path in CACHE.glob(name + ".*.gz"):
            digest = checksum(path)
            if path.name == name + "." + digest + ".gz":
                log("Используется сохранённый архив образа")
                return path.open("rb"), digest
        log("+ docker save по ID образа | gzip -n -1")
        with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
            path = Path(tmp) / "archive"
            with path.open("wb") as out, diagnostic_pipe(log) as diagnostics:
                with sp.Popen(
                    ["docker", "save", image], stdout=sp.PIPE, stderr=diagnostics
                ) as source:
                    try:
                        sp.run(
                            ["gzip", "-n", "-1"],
                            stdin=source.stdout,
                            stdout=out,
                            stderr=diagnostics,
                            check=True,
                        )
                    finally:
                        source.stdout.close()
                    if source.wait():
                        raise RuntimeError("Не удалось сохранить образ")
            digest = checksum(path)
            saved = CACHE / (name + "." + digest + ".gz")
            path.replace(saved)
        for old in CACHE.glob("*.*.gz"):
            if old != saved and re.fullmatch(
                r"[a-f0-9]{64}\.[a-f0-9]{64}\.gz", old.name
            ):
                old.unlink()
        return saved.open("rb"), digest


def matching_prefix(src, manifest):
    offset = 0
    src.seek(0)
    for count, digest in manifest:
        if not isinstance(count, int) or not 0 < count <= 1024 * 1024:
            raise RuntimeError("Неверное описание части образа")
        block = src.read(count)
        if len(block) != count or hashlib.sha256(block).hexdigest() != digest:
            break
        offset += count
    src.seek(offset)
    return offset


def acknowledgement(line):
    if re.fullmatch(rb"installed sha256:[0-9a-f]{64}", line):
        return line.split()[1].decode()


def attempt(ssh, cmd, src, size, progress, log):
    with diagnostic_pipe(log) as diagnostics, sp.Popen(
        [*ssh, cmd], stdin=sp.PIPE, stdout=sp.PIPE, stderr=diagnostics
    ) as proc:
        header = proc.stdout.readline().strip()
        installed = acknowledgement(header)
        if header and not installed:
            try:
                offset = matching_prefix(src, json.loads(header))
            except Exception:
                proc.kill()
                raise RuntimeError("Пробник не подтвердил данные для докачки") from None
            pct = offset * 100 // size
            action = "Докачка" if offset else "Передача"
            progress(
                50 + pct * 30 // 100,
                f"{action} образа · {pct}% · {offset} из {size} байт",
            )

            # Consume acknowledgements while writing, without waiting one RTT per block.
            def receive():
                nonlocal installed
                for raw in proc.stdout:
                    line = raw.strip()
                    if line.startswith(b"installed "):
                        installed = acknowledgement(line)
                    elif line == b"verified":
                        progress(81, "SHA-256 совпадает. Загрузка образа в Docker")
                    elif line.isdigit() and int(line) <= 100:
                        n = int(line)
                        progress(50 + n * 30 // 100, f"{action} образа · {n}%")

            def transmit():
                try:
                    with proc.stdin:
                        proc.stdin.write(str(offset).encode() + b"\n")
                        for block in iter(lambda: src.read(256 * 1024), b""):
                            proc.stdin.write(block)
                except BrokenPipeError:
                    pass

            writer = threading.Thread(target=transmit, daemon=True)
            writer.start()
            try:
                receive()
            except BaseException:
                proc.kill()
                raise
            finally:
                writer.join()
        code = proc.wait()
    if code in (75, 255):
        return False
    if code or not installed:
        raise RuntimeError(
            f"Ошибка загрузки образа (код {code}). Архив сохранён для повтора"
        )
    return installed


def send_image(ssh, image, progress, log):
    if not re.fullmatch("sha256:[0-9a-f]{64}", image):
        raise RuntimeError("Некорректный ID образа")
    info = inspect_image(image)
    if not info or info.get("Id") != image:
        raise RuntimeError("На центре не найден запрошенный образ")
    signature = fingerprint(info)
    identity = (ROOT / "tools/image_identity.py").read_text()
    probe = identity + f'\nprint(local_id("{image}","{signature}") or "missing")'
    with diagnostic_pipe(log) as diagnostics:
        remote = sp.check_output(
            [*ssh, "python3 -c " + shlex.quote(probe)],
            stderr=diagnostics,
            timeout=60,
            text=True,
        ).strip()
    if re.fullmatch(r"sha256:[a-f0-9]{64}", remote):
        log(
            "Слои и параметры запуска совпадают. Передача не требуется · ID пробника "
            + remote[7:19]
        )
        return remote
    if remote != "missing":
        raise RuntimeError("Не удалось проверить образ пробника")
    log("Подходящего образа нет. Подготовка архива")
    archive, digest = archive_for(image, log)
    with archive:
        size = os.fstat(archive.fileno()).st_size
        receiver = identity + "\n" + (ROOT / "tools/image_receiver.py").read_text()
        cmd = (
            "python3 -c "
            + shlex.quote(receiver)
            + f" {image} {digest} {size} {signature}"
        )
        current = 50

        def report(value, message):
            nonlocal current
            current = value
            progress(value, message)

        for number in range(len(DELAYS) + 1):
            remote = attempt(ssh, cmd, archive, size, report, log)
            if remote:
                log("Образ загружен и проверен · ID пробника " + remote[7:19])
                return remote
            if number < len(DELAYS):
                pause = DELAYS[number]
                progress(
                    current,
                    f"Повтор подключения через {pause} с · {number+1}/{len(DELAYS)}",
                )
                time.sleep(pause)
        raise RuntimeError(
            "Связь прервана. Нажмите «Повторить установку» или запустите установщик снова для докачки"
        )


if __name__ == "__main__":

    def show(message):
        print(message, file=sys.stderr, flush=True)

    print(
        send_image(
            sys.argv[2:], sys.argv[1], lambda value, message: show(message), show
        )
    )
