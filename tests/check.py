"""Destructive to availability: run only against a local test deployment."""

from load import api, wall, jar
import json, time, subprocess, getpass, urllib.error, secrets, sys


def wait(fn, timeout=22):
    with wall() as ws:
        for _ in range(timeout):
            r = json.loads(ws.recv(timeout=5))
            if fn(r):
                return r
    raise AssertionError(str(r)[:500])


def compose(service, *cmd):
    subprocess.run(
        ["docker", "compose", "-f", service + "/docker-compose.yml", *cmd], check=True
    )


def main(password):
    login = dict(name="admin", password=password)
    api("login", login)
    p = next(
        x
        for x in wait(lambda r: any(x["online"] for x in r["probes"]))["probes"]
        if x["online"]
    )
    ids = []
    try:
        for text in [
            "#EXTM3U\n#EXTINF:-1,Lab MPEG\nudp://@127.0.0.1:32341",
            "name,protocol,ip,port\nLab RTP,rtp,239.22.1.1,32342",
        ]:
            ids += api("api/import", dict(probe=p["id"], text=text))
        assert len(ids) == 2

        def selected(r):
            return [x for x in r["channels"] if x["id"] in ids]

        def allstatus(s):
            return lambda r: len(selected(r)) == 2 and all(
                x["status"] == s for x in selected(r)
            )

        def refresh():
            for i in ids:
                assert api("api/channels/" + i + "/refresh", {})["request"]

        refresh()
        wait(allstatus("OFFLINE"))
        subprocess.run(["tests/signal.sh", "32"], check=True)
        refresh()
        initial = selected(wait(allstatus("ONLINE")))
        assert all(x["rate"] > 0 for x in initial)
        refresh()
        wait(
            lambda r: allstatus("ONLINE")(r)
            and min(x["shot"] for x in selected(r)) > max(x["shot"] for x in initial)
        )
        print("M3U, CSV, UDP, RTP, JPEG refresh OK", flush=True)
        compose("probe", "stop", "-t", "2")
        try:
            wait(
                lambda r: not next(x for x in r["probes"] if x["id"] == p["id"])[
                    "online"
                ]
                and allstatus("UNKNOWN")(r)
            )
        finally:
            compose("probe", "start")
        wait(lambda r: any(x["online"] and x["id"] == p["id"] for x in r["probes"]))
        refresh()
        wait(allstatus("OFFLINE"))
        print("Probe timeout, reconnect and NO SIGNAL OK", flush=True)
        viewer = dict(
            name="test-" + secrets.token_hex(4), password=secrets.token_urlsafe(24)
        )
        api("api/viewer", viewer)
        try:
            api("login", viewer)
            assert api("api/me")["role"] == "Viewer"
            try:
                api("api/channels/" + ids[0] + "/refresh", {})
            except urllib.error.HTTPError as e:
                assert e.code == 403
            else:
                raise AssertionError("Viewer write allowed")
        finally:
            api("login", login)
        print("Viewer access OK")
    finally:
        for i in ids:
            api("api/channels/" + i, method="DELETE")


if __name__ == "__main__":
    main(getpass.getpass() if sys.stdin.isatty() else sys.stdin.readline().strip())
