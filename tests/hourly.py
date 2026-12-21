"""Verify migration from the hourly schedule and timestamps exposed to the wall."""

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path("server").resolve()))


async def check():
    from app import main as app

    site = (await app.addprobe(app.Probe(name="Test", site="Lab")))["id"]
    c = app.Channel(
        name="Test", probe=site, protocol="udp", ip="239.1.1.1", port=1234, interval=60
    )
    await app.save([c])
    with app.db:
        app.q("pragma user_version=2")
        app.q(
            "update settings set body=?",
            (json.dumps(dict(app.settings(), interval=3600, quality=82)),),
        )
    rev = app.getprobe(site)["revision"]
    app.migrate_schedule()
    assert app.settings()["interval"] == 86400 and app.settings()["quality"] == 82
    assert app.channels()[0]["interval"] is None
    assert app.getprobe(site)["revision"] == rev + 1
    app.health[site] = dict(last=app.time.time(), ack=rev + 1)
    app.live[c.id] = dict(status="OFFLINE", next_poll=app.time.time() + 120)
    assert app.snapshot()["channels"][0]["last_frame"] is None
    app.images[c.id] = (app.time.time() - 30, b"jpeg")
    snapshot = app.snapshot()
    item = snapshot["channels"][0]
    assert item["shot"] is None and item["status"] == "OFFLINE"
    assert round(snapshot["now"] - item["last_frame"]) == 30
    assert round(item["next_poll"] - snapshot["now"]) == 120
    app.connections[site] = object()
    app.health[site]["stats"] = dict(on_demand=True)
    assert (await app.refresh_channel("all", "status"))["count"] == 0
    app.health[site]["stats"]["selective"] = True
    assert (await app.refresh_channel("all", "status"))["count"] == 1
    assert app.pending[c.id].startswith("status:")
    assert (await app.refresh_channel("all", "rate"))["count"] == 0
    app.pending.clear()
    assert (await app.refresh_channel(c.id, "frame"))["request"].startswith("frame:")
    app.pending.clear()
    app.health.clear()
    assert (await app.refresh_channel("all"))["count"] == 0
    assert app.snapshot()["channels"][0]["next_poll"] is None
    await app.save([c])
    app.migrate_schedule()
    assert app.channels()[0]["interval"] == 60


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        os.chdir(tmp)
        asyncio.run(check())
    print("Daily migration, timestamps and offline state passed")
