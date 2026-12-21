"""Simulate 50 WSS probes and a subscriber. For isolated lab use."""

import asyncio, base64, json, time, subprocess, getpass, sys
from load import api, ctx, jar
from websockets.asyncio.client import connect


async def run():
    p = []
    jpeg = base64.b64encode(
        subprocess.check_output(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=320x180",
                "-frames:v",
                "1",
                "-threads",
                "1",
                "-f",
                "mjpeg",
                "-",
            ]
        )
    ).decode()

    async def send(probe):
        async with connect(
            "wss://localhost:8080/agent",
            ssl=ctx,
            additional_headers={"Authorization": "Bearer " + probe["token"]},
            proxy=None,
            compression=None,
        ) as ws:
            await ws.send(json.dumps(dict(rev=0, metrics=[], heartbeat={})))
            cfg = json.loads(await ws.recv())
            assert len(cfg["channels"]) == 200
            for tick in range(20):
                t = time.monotonic()
                report = dict(rev=cfg["rev"], probe=cfg["id"], metrics=[])
                if tick % 5 == 0:
                    report["heartbeat"] = {}
                for index, c in enumerate(cfg["channels"]):
                    m = dict(
                        id=c["id"],
                        rate=1.0,
                        shot=100 + index % 10 + 10 * ((tick - index % 10) // 10),
                        status="ONLINE",
                    )
                    if index % 10 == tick % 10:
                        m["jpeg"] = jpeg
                    report["metrics"].append(m)
                await ws.send(json.dumps(report))
                assert json.loads(await ws.recv()).get("ok")
                await asyncio.sleep(max(0, t + 1 - time.monotonic()))

    async def watch():
        async with connect(
            "wss://localhost:8080/wall",
            ssl=ctx,
            origin="https://localhost:8080",
            additional_headers={"Cookie": "session=" + next(iter(jar)).value},
            proxy=None,
            max_size=16777216,
        ) as ws:
            ids = {x["id"] for x in p}
            start = time.monotonic()
            peak = 0
            while time.monotonic() - start < 19:
                state = json.loads(await ws.recv())
                count = sum(
                    x["probe"] in ids and x["status"] == "ONLINE"
                    for x in state["channels"]
                )
                peak = max(peak, count)
                print(round(time.monotonic() - start, 1), count, flush=True)
            assert peak == 10000

    try:
        for i in range(50):
            p.append(api("api/probes", dict(name="Sim" + str(i), site="Synthetic")))
            api(
                "api/channels",
                [
                    dict(
                        name="Channel " + str(j),
                        protocol="udp",
                        ip="239.42.1." + str(j + 1),
                        port=1234,
                        probe=p[-1]["id"],
                    )
                    for j in range(200)
                ],
            )
        await asyncio.gather(watch(), *(send(x) for x in p))
    finally:
        for x in p:
            api("api/probes/" + x["id"] + "/delete", {})


if __name__ == "__main__":
    api(
        "login",
        dict(
            name="admin",
            password=(
                getpass.getpass()
                if sys.stdin.isatty()
                else sys.stdin.readline().strip()
            ),
        ),
    )
    asyncio.run(run())
