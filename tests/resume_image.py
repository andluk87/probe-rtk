"""Simulate a dropped SSH stream, lost installer process and damaged archive."""

from pathlib import Path
import os, sys, tempfile, threading

sys.path.insert(0, str(Path("tools").resolve()))
import image_transfer as transfer

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    os.chdir(root)
    transfer.CACHE = root / "cache"
    os.environ["PATH"] = tmp + ":" + os.environ["PATH"]
    Path("docker").write_text("""#!/bin/sh
case "$1" in
save) echo saved >> saves; cat original ;;
load) gzip -dc "$3" > loaded ;;
image) test -f loaded ;;
esac
""")
    Path("ssh").write_text(r"""#!/bin/bash
cmd="${1//\/opt\/iptv-monitor\/probe/$PWD}"
if [ -f drop ]; then
  rm drop
  head -c 1245680 | sh -c "$cmd"
  exit 255
fi
exec sh -c "$cmd"
""")
    for name in ("docker", "ssh"):
        Path(name).chmod(0o755)
    Path("original").write_bytes(os.urandom(3 * 1024 * 1024))
    part = Path(".transfer/probe.tar.gz.part")
    history = []
    owner = threading.get_ident()

    def progress(pct, msg):
        assert threading.get_ident() == owner
        history.append(msg)

    def send():
        transfer.send_image(["ssh"], "sha256:" + "a" * 64, progress, history.append)
        assert Path("loaded").read_bytes() == Path("original").read_bytes()
        assert not part.exists()
        assert Path("saves").read_text() == "saved\n"

    transfer.DELAYS = (0,)
    Path("drop").touch()
    send()
    assert any("1245678 из" in m for m in history), history
    print("Automatic resume at byte 1245678 OK")
    Path("loaded").unlink()
    Path("drop").touch()
    transfer.DELAYS = ()
    try:
        send()
    except RuntimeError as err:
        assert "докачки" in str(err)
    else:
        raise AssertionError()
    assert part.stat().st_size == 1245678
    with part.open("r+b") as f:
        f.seek(1100000)
        f.write(b"BAD!")
    history.clear()
    send()
    assert any("1048576 из" in m for m in history)
    print("Manual resume and damaged block recovery OK")
