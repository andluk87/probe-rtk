"""Executed through SSH by image_transfer.py on Debian 10+."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

os.umask(0o077)
image, expected, length = sys.argv[1:]
size = int(length)
folder = Path("/opt/iptv-monitor/probe/.transfer")
folder.mkdir(exist_ok=True, mode=0o700)
lock = (folder / "lock").open("a")
try:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    print("Передача ещё выполняется", file=sys.stderr)
    sys.exit(75)


def present():
    return (
        subprocess.call(
            ["docker", "image", "inspect", image],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        == 0
    )


part = folder / "probe.tar.gz.part"
if present():
    print("installed", flush=True)
    sys.exit(0)


def blocks(src):
    return iter(lambda: src.read(1024 * 1024), b"")


# Compare full blocks and the last partial block. Never trust just the file length.
with part.open("a+b") as dst:
    dst.seek(0)
    hashes = [(len(b), hashlib.sha256(b).hexdigest()) for b in blocks(dst)]
    print(json.dumps(hashes, separators=(",", ":")), flush=True)
    pipe = sys.stdin.buffer
    line = pipe.readline()
    if not line:
        sys.exit(75)
    offset = int(line)
    if not 0 <= offset <= min(size, dst.tell()):
        sys.exit("Неверное смещение")
    dst.truncate(offset)
    dst.seek(offset)
    last = -1
    while offset < size:
        data = pipe.read1(min(256 * 1024, size - offset))
        if not data:
            dst.flush()
            os.fsync(dst.fileno())
            sys.exit(75)
        dst.write(data)
        offset += len(data)
        pct = offset * 100 // size
        if pct != last:
            dst.flush()
            print(pct, flush=True)
            last = pct
    dst.flush()
    os.fsync(dst.fileno())
    dst.seek(0)
    digest = hashlib.sha256()
    for block in blocks(dst):
        digest.update(block)
    if digest.hexdigest() != expected:
        print("Контрольная сумма архива не совпадает", file=sys.stderr)
        sys.exit(75)
print("verified", flush=True)
subprocess.run(["docker", "load", "-i", str(part)], stdout=sys.stderr, check=True)
if not present():
    sys.exit("Docker не нашёл ожидаемый ID образа после загрузки")
part.unlink()
print("installed", flush=True)
