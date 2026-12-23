"""Remote portion of update-probe.py. Compatible with Debian 10 Python 3.7."""

import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import zlib


def log(*args):
    print(*args, file=sys.stderr, flush=True)


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def snapshot(container, names, directory):
    result = {}
    for name in names:
        path = directory / name
        docker("cp", container + ":/app/" + name, str(path))
        result[name] = path.read_bytes()
    return result


def install(container, files, directory):
    for name, data in files.items():
        path = directory / name
        path.write_bytes(data)
        path.chmod(0o644)
        docker("cp", str(path), container + ":/app/" + name)
    actual = snapshot(container, files, directory)
    if actual != files:
        raise RuntimeError("Ошибка проверки файлов после копирования")
    log("Контрольные суммы проверены. Перезапуск контейнера.")
    docker("restart", "-t", "5", container)


def connected(container):
    since = docker("inspect", "-f", "{{.State.StartedAt}}", container)
    for _ in range(25):
        logs = subprocess.run(
            ["docker", "logs", "--since", since, "--tail", "30", container],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        ).stdout
        if (
            b"Connected" in logs.splitlines()
            and docker("inspect", "-f", "{{.State.Running}}", container) == "true"
        ):
            return True
        time.sleep(1)
    return False


def main():
    os.umask(0o077)
    req = json.loads(sys.stdin.buffer.readline())
    name = req["container"]
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", name):
        raise SystemExit("Неверное имя контейнера")
    container = docker("inspect", "--type", "container", "-f", "{{.Id}}", name)
    if req.get("expected"):
        actual = docker(
            "exec",
            container,
            "python",
            "-c",
            "import hashlib,os,pathlib;print(hashlib.sha256(pathlib.Path(os.environ['PROBE_TOKEN_FILE']).read_bytes().strip()).hexdigest())",
        )
        if actual != req["expected"]:
            raise SystemExit("Токен пробника не совпадает")
    root = Path.home() / ".iptv-monitor-updates" / container
    root.mkdir(parents=True, exist_ok=True)
    lock = (root / "lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    backup = root / "previous.json"
    modules = req["hashes"]
    if not all(re.fullmatch(r"[a-zA-Z0-9_]+\.py", k) for k in modules):
        raise SystemExit("Неверное имя модуля")
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        log("Проверка файлов в контейнере", name)
        current = snapshot(container, modules, directory)
        if req["rollback"]:
            if not backup.exists():
                raise SystemExit("Нет резервной копии для этого контейнера")
            saved = json.loads(backup.read_text())
            if set(saved) != set(current):
                raise SystemExit("Состав модулей изменился")
            target = {k: base64.b64decode(v) for k, v in saved.items()}
            print("[]", flush=True)
        else:
            changed = [k for k in modules if digest(current[k]) != modules[k]]
            print(json.dumps(changed), flush=True)
            if not changed:
                log("Файлы совпадают, перезапуск не требуется.")
                return
            if req["check"]:
                return
            payload = json.loads(zlib.decompress(sys.stdin.buffer.read()))
            target = current.copy()
            for k in changed:
                target[k] = base64.b64decode(payload[k], validate=True)
                if digest(target[k]) != modules[k]:
                    raise SystemExit("Контрольная сумма не совпала: " + k)
        delta = {k: v for k, v in target.items() if current[k] != v}
        if not delta:
            log("Версия уже установлена.")
            return
        if not req["rollback"]:
            staging = backup.with_suffix(".tmp")
            staging.write_text(
                json.dumps(
                    {k: base64.b64encode(v).decode() for k, v in current.items()}
                )
            )
            staging.replace(backup)
        try:
            log("Установка модулей:", ", ".join(delta))
            install(container, delta, directory)
            log("Ожидание подключения к центру")
            if not connected(container):
                raise RuntimeError(
                    "Нет подтверждения подключения к центру за 25 секунд"
                )
        except Exception:
            log("Возвращаю предыдущие файлы.")
            install(container, {k: current[k] for k in delta}, directory)
            log("Подключение после восстановления:", connected(container))
            raise
        log(
            "Откат выполнен." if req["rollback"] else "Обновление выполнено.",
            "Пробник подключён.",
        )


if __name__ == "__main__":
    main()
