"""Integration test with isolated SQLite, local Git and simulated SSH/Docker."""

import asyncio, os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    (root / "server").mkdir()
    os.chdir(root / "server")
    from app import main as app

    for folder in ("tools", "probe"):
        (root / folder).mkdir()
        for file in (ROOT / folder).glob("*.py"):
            shutil.copy(file, root / folder)
    (root / "state").mkdir()
    (root / "state/probes.ssh").write_text("one\ntwo\nwrong\n")
    for args in (
        ["init", "-b", "main"],
        ["add", "probe"],
        [
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "-qm",
            "init",
        ],
        ["remote", "add", "origin", str(root)],
    ):
        subprocess.run(["git", *args], cwd=root, check=True)
    (root / "ssh").write_text("""#!/bin/bash
export SITE=${@: -2:1}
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
exec) cat "$SITE/token" ;;
cp) if [[ $2 == *:/app/* ]]; then
    cp "$SITE/${2##*/}" "$3"
else
    cp "$2" "$SITE/${3##*/}"
fi ;;
restart) echo "$SITE" >> restarts ;;
logs) echo Connected ;;
*) exit 1 ;;
esac
""")
    for name in ("docker", "ssh"):
        (root / name).chmod(0o755)
    proc = subprocess.Popen(
        [sys.executable, "tools/web-updater.py"],
        cwd=root,
        env=dict(os.environ, PATH=tmp + ":" + os.environ["PATH"], HOME=tmp),
    )

    def wait(cond):
        for _ in range(150):
            if cond():
                return
            assert proc.poll() is None
            time.sleep(0.1)
        raise AssertionError(app.update_state())

    def denied(coro):
        try:
            asyncio.run(coro)
        except HTTPException as e:
            assert e.status_code in (400, 409, 403)
        else:
            raise AssertionError()

    try:
        wait(lambda: app.update_state()["ready"])
        ids = []
        for host in ("one", "two", "wrong"):
            item = asyncio.run(app.addprobe(app.Probe(name=host, site=host)))
            key = item["id"]
            ids.append(key)
            shutil.copytree(root / "probe", root / host)
            (root / host / "token").write_text(
                app.digest(item["token"]) if host != "wrong" else "wrong"
            )
            if host != "two":
                (root / host / "agent.py").write_text("old")
            denied(app.bind_update(key, app.Binding(target="unknown")))
            asyncio.run(
                app.bind_update(key, app.Binding(target=host + " iptv-monitor-probe"))
            )
        assert asyncio.run(app.enqueue_update("all"))["count"] == 3
        denied(app.enqueue_update("all"))

        def phases():
            return [app.update_state()["jobs"][i]["phase"] for i in ids]

        wait(lambda: phases() == ["done", "same", "error"])
        assert (root / "wrong/agent.py").read_text() == "old"
        assert asyncio.run(app.enqueue_update(ids[0]))["count"] == 1
        wait(lambda: phases() == ["same", "same", "error"])
        assert (root / "restarts").read_text() == "one\n"
        first = asyncio.run(app.joblog("update", ids[0]))
        assert any("Изменены файлы" in x["line"] for x in first)
        assert not any(
            "Изменены файлы" in x["line"]
            for x in asyncio.run(app.joblog("update", ids[1]))
        )
        print("Web updates OK")
    finally:
        proc.terminate()
        proc.wait()
