"""Run from the repository root with FastAPI and uvicorn installed."""

import asyncio
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path("server").resolve()))


async def check():
    from app.main import (
        Probe,
        Channel,
        addprobe,
        save,
        snapshot,
        backfill_links,
        q,
        db,
        remove,
        action,
    )

    site = (await addprobe(Probe(name="Test", site="Москва / Центр")))["id"]

    def channel():
        return Channel(
            name="Первый канал HD",
            probe=site,
            protocol="udp",
            ip="239.1.1.1",
            port=1234,
        )

    def links():
        return {c["id"]: c["slug"] for c in snapshot()["channels"]}

    a, b = channel(), channel()
    await save([a, b])
    path = "moskva-tsentr/pervyy-kanal-hd"
    expected = {a.id: path, b.id: path + "-2"}
    assert links() == expected
    with db:
        q("delete from channel_links")
    backfill_links()
    backfill_links()
    assert links() == expected
    a.name = "Новое название"
    await save([a])
    assert links() == expected
    await remove(a.id)
    assert links() == {b.id: path + "-2"}
    await action(site, "delete")
    assert q("select count(*) from channel_links").fetchone()[0] == 0


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        os.chdir(tmp)
        asyncio.run(check())
    print("Channel links: transliteration, duplicate names, migration and edits passed")
