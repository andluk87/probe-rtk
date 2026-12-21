"""Integration check for an isolated local Compose deployment."""

import base64, json, ssl, subprocess, time, urllib.request, tempfile
from pathlib import Path

ctx = ssl.create_default_context(cafile="state/ca/root.pem")
auth = (
    "Basic "
    + base64.b64encode(
        b"admin:" + Path("state/central/password").read_bytes().strip()
    ).decode()
)


def api(path, b=None, method=None):
    req = urllib.request.Request(
        "https://localhost:8443/api/v1/" + path,
        json.dumps(b).encode() if b else None,
        {"Authorization": auth, "Content-Type": "application/json"},
        method=method,
    )
    with urllib.request.urlopen(req, context=ctx, timeout=10) as r:
        return (
            json.load(r)
            if r.headers.get_content_type() == "application/json"
            else r.read()
        )


def dc(*args):
    subprocess.run(["docker", "compose", *args], check=True)


def wait(fn, seconds=15):
    for _ in range(seconds):
        value = fn()
        if value:
            return value
        time.sleep(1)
    raise AssertionError(fn)


if __name__ == "__main__":
    assert api("health")["ok"]
    wait(lambda: any(p["online"] and p["id"] == "local" for p in api("probes")))
    with tempfile.TemporaryDirectory() as d:
        video = d + "/sample.ts"
        subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=160x120:rate=25",
                "-t",
                "24",
                "-c:v",
                "mpeg2video",
                "-muxrate",
                "1000000",
                "-f",
                "mpegts",
                video,
            ],
            check=True,
        )
        dc("cp", video, "probe:/tmp/sample.ts")
    ids = []
    try:
        for proto, ip, port in [
            ("udp", "127.0.0.1", 32341),
            ("rtp", "239.22.1.1", 32342),
        ]:
            ids.append(
                api(
                    "streams",
                    dict(name="Smoke", site="local", ip=ip, protocol=proto, port=port),
                )["id"]
            )

        def metrics(i):
            return api("streams/" + i + "/metrics")

        def alarm():
            return next(
                (
                    x
                    for x in api("alarms")
                    if x["stream"] == ids[0] and x["reason"] == "No Signal"
                ),
                None,
            )

        a = wait(alarm)
        api("alarms/" + str(a["id"]) + "/ack", {}, "POST")
        assert alarm()["ack"]
        dc(
            "exec",
            "-d",
            "probe",
            "python",
            "-c",
            """
import socket,time,struct
s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
data=open('/tmp/sample.ts','rb').read()
start=time.monotonic()
for n,k in enumerate(range(0,len(data),1316)):
 b=data[k:k+1316]
 s.sendto(b,('127.0.0.1',32341))
 s.sendto(struct.pack('!BBHII',128,33,n,n*948,123)+b,('239.22.1.1',32342))
 time.sleep(max(0,start+(k+len(b))/125000-time.monotonic()))
""",
        )
        for i in ids:
            wait(lambda: any(m["services"] and m["mbps"] > 0.5 for m in metrics(i)))
            print(metrics(i)[-1], flush=True)
        assert alarm()["end"]
        for fmt, signature in [("ts", b"G"), ("pcap", b"\xd4\xc3\xb2\xa1")]:
            j = api("recordings", dict(stream=ids[0], format=fmt, seconds=2))["id"]
            wait(lambda: any(r["id"] == j and r["done"] for r in api("recordings")))
            assert api("recordings/" + j).startswith(signature)
        dc("stop", "-t", "1", "central")
        try:
            start = time.time()
            time.sleep(5)
            end = time.time()
        finally:
            dc("start", "central")
        time.sleep(3)
        h = wait(
            lambda: [m["time"] for m in metrics(ids[0]) if start < m["time"] < end]
        )
        assert len(h) == len(set(h)) >= 3, h
        print("PASS: alarms, UDP, multicast RTP, TS/PCAP, offline recovery", h)
    finally:
        for i in ids:
            api("streams/" + i, method="DELETE")
