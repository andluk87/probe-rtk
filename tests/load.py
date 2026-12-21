"""Run from project root on a dedicated local Compose lab with a registered probe."""

import argparse, ssl, http.cookiejar, urllib.request, json, subprocess, getpass, time
from websockets.sync.client import connect

ctx = ssl.create_default_context(cafile="server/data/cert.pem")
jar = http.cookiejar.CookieJar()
cl = urllib.request.build_opener(
    urllib.request.HTTPSHandler(context=ctx), urllib.request.HTTPCookieProcessor(jar)
)


def api(url, b=None, method=None):
    req = urllib.request.Request(
        "https://localhost:8080/" + url,
        data=json.dumps(b).encode() if b else None,
        headers={"Content-Type": "application/json", "X-Monitor": "1"},
        method=method,
    )
    return json.load(cl.open(req, timeout=10))


def wall():
    return connect(
        "wss://localhost:8080/wall",
        ssl=ctx,
        origin="https://localhost:8080",
        additional_headers={"Cookie": "session=" + next(iter(jar)).value},
        proxy=None,
        max_size=16 * 1024**2,
    )


def run(count, seconds, name):
    with wall() as ws:
        p = next(
            x
            for x in json.loads(ws.recv())["probes"]
            if x["name"] == name and x["online"]
        )
    dc = ["docker", "compose", "-f", "probe/docker-compose.yml", "exec"]
    ids = api(
        "api/import",
        dict(
            probe=p["id"],
            text="name,protocol,ip,port\n"
            + "\n".join(f"Load-{i},udp,127.0.0.1,{40000+i}" for i in range(count)),
        ),
    )
    try:
        subprocess.run(
            dc
            + [
                "-T",
                "probe",
                "ffmpeg",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=320x180:rate=25",
                "-t",
                "5",
                "-threads",
                "1",
                "-g",
                "10",
                "-c:v",
                "mpeg2video",
                "-muxrate",
                "1000000",
                "-f",
                "mpegts",
                "/tmp/load.ts",
            ],
            check=True,
        )
        subprocess.run(
            dc
            + [
                "-d",
                "probe",
                "python",
                "-c",
                """
import time,socket,sys
s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
data=open('/tmp/load.ts','rb').read()
start=time.monotonic();size=0
while time.monotonic()-start<int(sys.argv[2]):
 for k in range(0,len(data),1316):
  b=data[k:k+1316]
  for port in range(40000,40000+int(sys.argv[1])):s.sendto(b,('127.0.0.1',port))
  size+=len(b)
  time.sleep(max(0,start+size/125000-time.monotonic()))
""",
                str(count),
                str(seconds),
            ],
            check=True,
        )
        with wall() as ws:
            start = time.monotonic()
            known = set(ids)
            while time.monotonic() - start < seconds:
                cs = [c for c in json.loads(ws.recv())["channels"] if c["id"] in known]
                print(
                    round(time.monotonic() - start, 1),
                    len(cs),
                    sum(x["status"] == "ONLINE" for x in cs),
                    round(sum(x["rate"] for x in cs), 2),
                    round(
                        max(
                            (time.time() - x["shot"] for x in cs if x["shot"]),
                            default=0,
                        ),
                        2,
                    ),
                    flush=True,
                )
    finally:
        for i in ids:
            api("api/channels/" + i, method="DELETE")


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--count", type=int, default=260)
    a.add_argument("--seconds", type=int, default=45)
    a.add_argument("--probe", default="PROBE-01")
    args = a.parse_args()
    api("login", dict(name="admin", password=getpass.getpass()))
    run(args.count, args.seconds, args.probe)
