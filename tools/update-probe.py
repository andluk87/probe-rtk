#!/usr/bin/env python3
"""Ship only changed probe modules over a single SSH connection."""

import argparse
import base64
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import zlib


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", help="SSH destination, e.g. root@192.168.137.19")
    parser.add_argument("--container", default="iptv-monitor-probe")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--rollback", action="store_true")
    args = parser.parse_args()
    here = Path(__file__).resolve().parent
    remote = here / "probe_remote.py"
    source = here.parent / "probe"
    files = {f.name: f.read_bytes() for f in sorted(source.glob("*.py"))}
    if not files or args.host.startswith("-"):
        parser.error("Проверьте адрес SSH и каталог probe")
    packed = base64.b64encode(zlib.compress(remote.read_bytes(), 9))
    command = "import base64,zlib;exec(zlib.decompress(base64.b64decode(%r)))" % packed
    # SSH handles authentication via the terminal. stdin carries only the update.
    with subprocess.Popen(
        ["ssh", "-T", args.host, "python3 -c " + shlex.quote(command)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as ssh:
        request = dict(
            container=args.container, rollback=args.rollback, check=args.check
        )
        request["hashes"] = {k: hashlib.sha256(v).hexdigest() for k, v in files.items()}
        ssh.stdin.write(json.dumps(request).encode() + b"\n")
        ssh.stdin.flush()
        result = ssh.stdout.readline()
        if result:
            changed = json.loads(result)
            if changed:
                data = zlib.compress(
                    json.dumps(
                        {k: base64.b64encode(files[k]).decode() for k in changed}
                    ).encode(),
                    9,
                )
                print("Изменены файлы:", ", ".join(changed), flush=True)
                print("Сжатый пакет кода: %d байт" % len(data), flush=True)
                if not args.check:
                    ssh.stdin.write(data)
        ssh.stdin.close()
        if ssh.wait() or not result:
            raise SystemExit(
                "Обновление не подтверждено. Проверьте сообщения SSH и Docker."
            )


if __name__ == "__main__":
    main()
