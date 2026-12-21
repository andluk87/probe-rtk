"""Run inside the probe image with python - < tests/sequential.py."""

import asyncio
from unittest.mock import patch
from pathlib import Path
import tempfile
import agent


async def test():
    attempts = []
    active = set()
    overlaps = []
    complete = asyncio.Event()
    release = asyncio.Event()

    async def sample(key, *args):
        port = key[1]
        if active:
            overlaps.append(port)
        active.add(port)
        attempts.append(port)
        await asyncio.sleep(0.001)
        if port == 1002:
            active.remove(port)
            return 0, None
        if port == 1003:
            active.remove(port)
            raise OSError("test socket failure")
        return 2.5, bytes([port - 1000])

    async def decode(buf, *args):
        try:
            if len(attempts) == 5:
                complete.set()
                await release.wait()
            await asyncio.sleep(0.001)
            return b"jpeg"
        finally:
            active.discard(buf[0] + 1000)

    cfg = dict(
        settings=dict(interval=0.16, timeout=1, warning=30),
        iface="",
        channels=[
            dict(
                id=i,
                enabled=i != 4,
                ip="127.0.0.1",
                port=1000 + i,
                source=None,
                iface="",
                interval=None,
                protocol="udp",
                service=None,
            )
            for i in range(1, 6)
        ],
    )
    monitor = agent.Monitor()
    with tempfile.TemporaryDirectory() as d, patch.object(
        agent, "cache", Path(d) / "cfg.json"
    ), patch.object(agent, "sample", sample), patch.object(agent, "decode", decode):
        await monitor.apply(cfg)
        await asyncio.wait_for(complete.wait(), 2)
        assert not overlaps and attempts == [1001, 1002, 1003, 1005, 1001], attempts
        assert monitor.channels[1].report()["status"] == "ONLINE"
        assert monitor.channels[2].status == "OFFLINE"
        assert monitor.channels[3].status == "WARNING"
        assert monitor.channels[5].rate == 2.5
        await monitor.apply(dict(cfg, channels=[]))
        await monitor.worker
        assert not active and not monitor.channels

        # A manual request wakes an idle worker without moving future slots.
        cfg["settings"]["interval"] = 3600
        attempts.clear()
        await monitor.apply(cfg)
        due = [c.due for c in monitor.channels.values()]
        assert [round(t - due[0]) for t in due] == [0, 900, 1800, 2700]
        await asyncio.sleep(0.05)
        monitor.request({5: "manual"})
        await asyncio.sleep(0.05)
        monitor.request({5: "manual"})
        await asyncio.sleep(0.05)
        assert attempts == [1001, 1005], attempts
        assert monitor.channels[5].due == due[-1]
        assert monitor.channels[1].due == due[0] + 3600
        assert monitor.channels[5].report()["completed"] == "manual"
        await monitor.apply(dict(cfg, channels=[]))
        await monitor.worker
        # Each selective poll changes just one timestamp, even without a prior full poll.
        release.set()
        ch = agent.Channel(cfg["channels"][0], cfg)
        for mode, attr in (
            ("status", "status_time"),
            ("rate", "rate_time"),
            ("frame", "shot"),
        ):
            before = ch.report()
            await ch.poll(mode)
            after = ch.report()
            for key in ("status_time", "rate_time", "shot"):
                assert (after[key] != before[key]) == (key == attr)
            active.clear()
        assert ch.status == "ONLINE" and ch.rate == 2.5 and ch.jpeg == b"jpeg"
        # 100 enabled channels start every 864 seconds in a daily cycle.
        cfg["settings"]["interval"] = 86400
        hundred = [dict(cfg["channels"][0], id=i) for i in range(100)]
        await monitor.apply(dict(cfg, channels=hundred))
        due = [c.due for c in monitor.channels.values()]
        assert [round(t - due[0]) for t in due] == list(range(0, 86400, 864))
        await monitor.apply(dict(cfg, channels=[]))
        await monitor.worker
    print("Sequential polling, failure isolation, disabled channel, cancellation OK")


asyncio.run(test())
