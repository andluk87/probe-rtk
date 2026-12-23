"""Integration with isolated DB, real Unix socket, ssh-keygen, and simulated SSH/Docker."""

import asyncio, json, os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    (root / "server").mkdir()
    os.chdir(root / "server")
    from app import main as app

    (root / "server/data/cert.pem").write_text("test-cert")
    shutil.copytree(
        ROOT / "tools", root / "tools", ignore=shutil.ignore_patterns("__pycache__")
    )
    (root / "state").mkdir()
    (root / "probe").mkdir()
    (root / "sshpass").write_text("""#!/bin/sh
echo "$@" >> args
read -r pass
test "$pass" = "test credential" || exit 5
if [ -f simulate ]; then
  for arg do last="$arg"; done
  printf '%s' "$last" | sed "s|/opt/iptv-monitor|$PWD/site|g;s|/etc/os-release|$PWD/release|g;s|^userid=.*|userid=0|" | sh
fi
""")
    (root / "ssh").write_text(r"""#!/bin/bash
echo "$@" >> args
case "${@: -1}" in
'uname -m') uname -m ;;
*'python - --check'*) cat > checked; echo legacy ;;
*'cat > probe_start.py.tmp'*) cat > launcher ;;
'sh -s -- '*) grep -q 'Debian' ;;
*'docker image inspect'*) echo missing ;;
*'def local_id('*|*'probe.tar.gz.part'*) export REMOTE=1; cmd="${@: -1}"; exec sh -c "${cmd//\/opt\/iptv-monitor/$PWD/site}" ;;
*'sha256sum'*)
  tr -d '[:space:]' < received | sha256sum | cut -d' ' -f1
  echo 'mount=/opt/iptv-monitor/probe/data' ;;
*'docker restart'*) echo restarted > restarted ;;
*'data/token.txt'*) cat > received; cat received; echo 'container error' >&2; exit 1 ;;
*'cert.pem'*) cat > cert ;;
*) exit 0 ;;
esac
""")
    (root / "docker").write_text("""#!/bin/sh
case "$1" in
image)
  if [ "$3" = "-f" ]; then printf 'sha256:%064d' 1; exit; fi
  id=1
  if [ -n "$REMOTE" ]; then
    test -f transferred || exit 1
    test "$3" = iptv-monitor-probe:latest || exit 1
    id=2
  fi
  printf '[{"Os":"linux","Architecture":"amd64","Id":"sha256:%064d","RootFS":{"Layers":["sha256:%064d"]},"Config":{}}]' "$id" 1 ;;
load) gzip -dc "$3" > transferred ;;
save) echo test-archive ;;
build) exit 0 ;;
*) exit 1 ;;
esac
""")
    for name in ("docker", "ssh", "sshpass"):
        (root / name).chmod(0o755)
    proc = subprocess.Popen(
        [sys.executable, "tools/web-updater.py"],
        cwd=root,
        env=dict(
            os.environ,
            PATH=tmp + ":" + os.environ["PATH"],
            HOME=tmp,
            SERVER_HOST="192.0.2.1",
        ),
    )

    class Request:
        def __init__(self, ip="192.0.2.9", password="test credential"):
            self.payload = dict(ip=ip, password=password)

        async def json(self):
            return self.payload

    def wait(cond):
        for _ in range(150):
            if cond():
                return
            assert proc.poll() is None
            time.sleep(0.05)
        raise AssertionError(app.update_state())

    def denied(request, code):
        try:
            asyncio.run(app.install_probe(request))
        except HTTPException as e:
            assert e.status_code == code
        else:
            raise AssertionError()

    def phase():
        return app.update_state()["installs"][0]["phase"]

    try:
        wait(lambda: (root / "server/data/install.sock").exists())
        denied(Request("localhost"), 400)
        denied(Request(password="abc\nxyz"), 400)
        assert asyncio.run(app.install_probe(Request(password="wrong")))["started"]
        wait(lambda: phase() == "error")
        assert not app.q("select * from probes").fetchall()
        (root / "simulate").touch()
        (root / "release").write_text("ID=debian\nVERSION_ID=12\n")
        (root / "site/probe/data").mkdir(parents=True)
        (root / "site/probe/data/token.txt").write_text("do-not-log")
        asyncio.run(app.install_probe(Request()))
        wait(lambda: phase() == "error")
        checks = asyncio.run(app.joblog("install", "192.0.2.9"))
        output = "\n".join(r["line"] for r in checks)
        assert "VERSION_ID=12" in output and "Код завершения: 47" in output, output
        assert "do-not-log" not in output and "Уже существует" in output
        (root / "site/probe/data/token.txt").unlink()

        assert asyncio.run(app.install_probe(Request()))["started"]
        wait(lambda: phase() == "error")
        key = app.q("select id from probes").fetchone()[0]
        retry = Request()
        retry.payload["retry"] = True
        saved = (root / "received").read_text()
        (root / "received").write_text("different")
        assert asyncio.run(app.install_probe(retry))["started"]
        wait(lambda: phase() == "error")
        assert not (root / "restarted").exists()
        (root / "received").write_text(saved)
        assert asyncio.run(app.install_probe(retry))["started"]
        wait(lambda: phase() == "done")
        assert (root / "restarted").exists()
        assert [x[0] for x in app.q("select id from probes")] == [key]
        lines = asyncio.run(app.joblog("install", "192.0.2.9"))
        assert "container error" in [x["line"] for x in lines]
        assert not asyncio.run(app.joblog("install", "192.0.2.9", lines[-1]["seq"]))
        denied(Request(), 409)
        denied(retry, 409)
        launches = [
            line
            for line in (root / "args").read_text().splitlines()
            if "docker run -" in line
        ]
        assert len(launches) == 2 and all(
            "sha256:" + str(2).zfill(64) in line for line in launches
        ), launches
        assert (
            (root / "launcher").read_bytes()
            == (root / "checked").read_bytes()
            == (ROOT / "tools/probe_start.py").read_bytes()
        )
        assert "/probe_start.py:ro" in launches[-1]
        token = (root / "received").read_text().strip()
        assert len(token) > 30
        assert app.q("select token from probes").fetchone()[0] == app.digest(token)
        assert (root / "transferred").read_text().strip() == "test-archive"
        assert (root / "cert").read_text() == "test-cert"
        assert (root / "state/ssh/192.0.2.9").stat().st_mode & 0o777 == 0o600
        assert (
            "root@192.0.2.9 iptv-monitor-probe"
            in (root / "state/probes.ssh").read_text()
        )
        for value in ("test credential", token):
            assert value not in (root / "args").read_text()
            assert value not in json.dumps(app.update_state())
            assert value not in str(list(app.db.iterdump()))
        print(
            "Web installation, failure, duplicates, keys, transfer and secret handling OK"
        )
    finally:
        proc.terminate()
        proc.wait()
