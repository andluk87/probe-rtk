"""Measure both directions of idle WSS on an isolated local Compose lab."""

import asyncio, getpass, json, sys, tempfile, time
from pathlib import Path
from unittest.mock import patch
from load import api, ctx

sys.path.insert(0, str(Path("probe").resolve()))
import agent


async def run(site):
    counts = [0, 0]

    async def relay(client, down):
        server, up = await asyncio.open_connection("localhost", 8080)

        async def copy(reader, writer, index):
            try:
                while data := await reader.read(65536):
                    counts[index] += len(data)
                    writer.write(data)
                    await writer.drain()
            finally:
                writer.close()

        await asyncio.gather(copy(client, up, 0), copy(server, down, 1))

    ids = api(
        "api/channels",
        [
            dict(
                name=f"test-{n}",
                probe=site["id"],
                protocol="udp",
                ip="127.0.0.1",
                port=36000 + n,
            )
            for n in range(100)
        ],
    )
    monitor = agent.Monitor()
    with tempfile.TemporaryDirectory() as tmp, patch.object(
        agent, "cache", Path(tmp) / "cfg"
    ):
        async with await asyncio.start_server(relay, "127.0.0.1", 0) as listener:
            port = listener.sockets[0].getsockname()[1]
            async with agent.connect(
                f"wss://localhost:{port}/agent",
                host="127.0.0.1",
                ssl=ctx,
                proxy=None,
                ping_interval=30,
                additional_headers={"Authorization": "Bearer " + site["token"]},
            ) as ws:
                assert (
                    "permessage-deflate"
                    in ws.response.headers["Sec-WebSocket-Extensions"]
                )
                task = asyncio.create_task(monitor.sync(ws))
                try:
                    async with asyncio.timeout(10):
                        while (
                            not monitor.channels
                            or not monitor.channels[ids[0]].measured
                        ):
                            if task.done():
                                await task
                            await asyncio.sleep(0.1)
                    await asyncio.sleep(0.5)
                    counts[:] = [0, 0]
                    await asyncio.sleep(61)
                    if task.done():
                        await task
                    print(
                        "Idle TLS bytes, up/down",
                        counts,
                        "bits/s",
                        round(sum(counts) * 8 / 61),
                        flush=True,
                    )
                    assert 0 < sum(counts) < 61 * 1000 / 8
                    start = time.monotonic()
                    api(f"api/channels/{ids[1]}/refresh?mode=status", {})
                    async with asyncio.timeout(3):
                        while monitor.active != ids[1]:
                            await asyncio.sleep(0.01)
                    print("Push latency", round(time.monotonic() - start, 3))
                    api(
                        "api/probes/" + site["id"],
                        dict(name="Delta2", site="Lab", iface=""),
                        "PUT",
                    )
                    async with asyncio.timeout(4):
                        rev = monitor.cfg["rev"]
                        while monitor.cfg["rev"] == rev:
                            await asyncio.sleep(0.05)
                    print("Configuration push OK")
                finally:
                    task.cancel()
                    if monitor.worker:
                        monitor.worker.cancel()
                    await asyncio.gather(task, return_exceptions=True)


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
    site = api("api/probes", dict(name="Delta", site="Lab"))
    try:
        asyncio.run(run(site))
    finally:
        api("api/probes/" + site["id"] + "/delete", {})
