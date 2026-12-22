"""Verify channel deltas and reconnects without a network or a running server."""

import asyncio
import json
import sys
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path("probe").resolve()))
import agent


class Socket:
    def __init__(self, known):
        self.sent = asyncio.Queue()
        self.controls = asyncio.Queue()
        self.controls.put_nowait(json.dumps(dict(delta=1, known=known)))

    async def send(self, data):
        await self.sent.put(json.loads(data))

    async def recv(self):
        return await self.controls.get()

    async def read(self):
        return await asyncio.wait_for(self.sent.get(), 1)


async def run():
    monitor = agent.Monitor()
    monitor.cfg = dict(id="p", rev=1, iface="", settings=dict(interval=86400))
    c = agent.Channel(
        dict(id="c", ip="127.0.0.1", port=30000, iface="", source=None, interval=None),
        monitor.cfg,
    )
    monitor.channels["c"] = c
    c.due = time.monotonic() + 3600
    c.shot = 100
    c.jpeg = b"jpeg"
    for known in ({}, {"c": 100}):
        ws = Socket(known)
        task = asyncio.create_task(monitor.sync(ws))
        try:
            assert (await ws.read())["delta"] == 1
            first = (await ws.read())["metrics"][0]
            assert ("jpeg" in first) == (not known)
            heartbeat = await ws.read()
            assert "heartbeat" in heartbeat and "metrics" not in heartbeat
            c.rate += 1
            monitor.dirty["c"] = None
            monitor.changed.set()
            assert (await ws.read())["metrics"] == [dict(id="c", rate=c.rate)]
            monitor.active = "c"
            monitor.changed.set()
            packet = await ws.read()
            assert packet["active"] == "c" and "metrics" not in packet
            monitor.active = None
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


with patch.object(agent, "HEARTBEAT", 0.1):
    asyncio.run(run())
print("Changed fields only, idle heartbeat and JPEG reuse OK")
