"""Exercise both ends of the update protocol with local SSH and Docker stand-ins."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile

source = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    (root / "tools").mkdir()
    for name in ("update-probe.py", "probe_remote.py"):
        shutil.copy(source / "tools" / name, root / "tools")
    (root / "probe").mkdir()
    for name in ("agent.py", "receiver.py"):
        (root / "probe" / name).write_text("new")
    for host in ("same", "old"):
        shutil.copytree(root / "probe", root / host)
    (root / "old/agent.py").write_text("old")
    (root / "ssh").write_text("""#!/bin/bash
export SITE=${@: -2:1}
[[ $SITE != offline ]] || exit 255
exec bash -c "${@: -1}"
""")
    (root / "docker").write_text("""#!/bin/bash
set -eu
case "$1" in
inspect) case "$*" in
  *Running*) echo true ;;
  *StartedAt*) echo now ;;
  *) echo "$SITE" ;;
esac ;;
cp) if [[ $2 == *:/app/* ]]; then
    cp "$SITE/${2##*/}" "$3"
else
    echo "$SITE ${3##*/}" >> writes
    cp "$2" "$SITE/${3##*/}"
fi ;;
restart) echo "$SITE" >> restarts ;;
logs) echo Connected ;;
*) exit 1 ;;
esac
""")
    for name in ("ssh", "docker"):
        (root / name).chmod(0o755)

    def run(*args, status=0):
        result = subprocess.run(
            ["python3", "tools/update-probe.py", *args],
            cwd=root,
            env=dict(os.environ, HOME=tmp, PATH=tmp + ":" + os.environ["PATH"]),
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert result.returncode == status, (result.stdout, result.stderr)
        return result.stdout

    for host in ("same", "offline", "old", "old"):
        run("--add", host)
    assert "[3/3]" in run("--all", "--check", status=1)
    assert not (root / "writes").exists()
    assert "Обновлено: 1" in run("--all", status=1)
    assert (root / "old/agent.py").read_text() == "new"
    assert "Без изменений: 2" in run("--all", status=1)
    assert (root / "writes").read_text() == "old agent.py\n"
    assert (root / "restarts").read_text() == "old\n"
    run("old", "--rollback")
    assert (root / "old/agent.py").read_text() == "old"
    print("Fleet check, partial failure, delta, repeat and rollback OK")
