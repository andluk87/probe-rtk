#!/usr/bin/env python3
"""Ship only changed probe modules over a single SSH connection."""

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import zlib

ROOT = Path(__file__).resolve().parents[1]
INVENTORY = ROOT / "state" / "probes.ssh"
DEFAULT = "iptv-monitor-probe"


def targets():
    result = {}
    if INVENTORY.exists():
        for line in INVENTORY.read_text().splitlines():
            fields = line.partition("#")[0].split()
            if not fields:
                continue
            if len(fields) > 2:
                raise SystemExit("Ожидается SSH-адрес и необязательное имя контейнера")
            result[(fields[0], fields[1] if len(fields) == 2 else DEFAULT)] = None
    return list(result)


def validate(host, container):
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.@:-]*", host):
        raise SystemExit("Некорректный SSH-адрес")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", container):
        raise SystemExit("Некорректное имя контейнера")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "host", nargs="?", help="SSH destination, e.g. root@192.168.137.19"
    )
    parser.add_argument("--container", default=DEFAULT)
    parser.add_argument(
        "--all", action="store_true", help="Обработать state/probes.ssh"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--add", action="store_true", help="Запомнить SSH-адрес")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--rollback", action="store_true")
    args = parser.parse_args()
    if args.all:
        if args.host or args.add or args.rollback or args.container != DEFAULT:
            parser.error("--all допускает только --check")
        hosts = targets()
        if not hosts:
            parser.error("Список пуст. Добавьте адрес через --add root@IP")
    elif args.host:
        hosts = [(args.host, args.container)]
    else:
        parser.error("Укажите адрес или --all")
    for host, container in hosts:
        validate(host, container)
    if args.add:
        INVENTORY.parent.mkdir(exist_ok=True)
        if hosts[0] not in targets():
            with INVENTORY.open("a") as out:
                out.write(("\n" if out.tell() else "") + host + " " + container + "\n")
        print("В списке обновления:", host, container)
        return
    files = {f.name: f.read_bytes() for f in sorted((ROOT / "probe").glob("*.py"))}
    if not files:
        parser.error("Нет модулей в probe")
    failed = []
    changes = size = 0
    for i, (host, container) in enumerate(hosts, 1):
        print(f"[{i}/{len(hosts)}] {host} ({container})", flush=True)
        try:
            count = transfer(host, container, files, args.check, args.rollback)
        except (OSError, ValueError, RuntimeError) as exc:
            print("Ошибка:", host, exc, flush=True)
            failed.append(host)
            continue
        changes += int(count > 0)
        size += count
    if args.all:
        label = "Требуют обновления" if args.check else "Обновлено"
        print(
            f"{label}: {changes}. Без изменений: {len(hosts)-changes-len(failed)}. "
            f"Ошибок: {len(failed)}. Размер успешных пакетов кода: {size} байт."
        )
    if failed:
        raise SystemExit("Не подтверждено: " + ", ".join(failed))


def transfer(host, container, files, check, rollback):
    remote = ROOT / "tools" / "probe_remote.py"
    size = 0
    packed = base64.b64encode(zlib.compress(remote.read_bytes(), 9))
    command = "import base64,zlib;exec(zlib.decompress(base64.b64decode(%r)))" % packed
    directory = Path(os.environ.get("IPTV_SSH_DIR", ROOT / "state/ssh"))
    identity = []
    if re.fullmatch(r"root@[0-9.]+", host):
        key = directory / host.split("@")[1]
        if key.is_file():
            identity = [
                "-i",
                str(key),
                "-oIdentitiesOnly=yes",
                f"-oUserKnownHostsFile={directory}/known_hosts ~/.ssh/known_hosts",
            ]
    # SSH handles authentication via the terminal. stdin carries only the update.
    with subprocess.Popen(
        [
            "ssh",
            "-T",
            *identity,
            *(
                ["-oBatchMode=yes", "-oStrictHostKeyChecking=yes"]
                if os.getenv("IPTV_EXPECTED_TOKEN_HASH")
                else []
            ),
            "-oConnectTimeout=10",
            "-oServerAliveInterval=15",
            "-oServerAliveCountMax=3",
            host,
            "python3 -c " + shlex.quote(command),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as ssh:
        request = dict(container=container, rollback=rollback, check=check)
        if os.getenv("IPTV_EXPECTED_TOKEN_HASH"):
            request["expected"] = os.environ["IPTV_EXPECTED_TOKEN_HASH"]
        request["hashes"] = {k: hashlib.sha256(v).hexdigest() for k, v in files.items()}
        ssh.stdin.write(json.dumps(request).encode() + b"\n")
        ssh.stdin.flush()
        result = ssh.stdout.readline()
        if result:
            changed = json.loads(result)
            if not isinstance(changed, list) or not all(
                isinstance(k, str) and k in files for k in changed
            ):
                raise ValueError("Некорректный ответ пробника")
            if changed:
                data = zlib.compress(
                    json.dumps(
                        {k: base64.b64encode(files[k]).decode() for k in changed}
                    ).encode(),
                    9,
                )
                size = len(data)
                print("Изменены файлы:", ", ".join(changed), flush=True)
                print("Сжатый пакет кода: %d байт" % len(data), flush=True)
                if not check:
                    ssh.stdin.write(data)
        ssh.stdin.close()
        if ssh.wait() or not result:
            raise RuntimeError(
                "Обновление не подтверждено. Проверьте сообщения SSH и Docker."
            )
    return size


if __name__ == "__main__":
    main()
