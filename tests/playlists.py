"""Run from the repository root with FastAPI and uvicorn installed."""

import asyncio
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path("server").resolve()))


async def check():
    from app.main import Import, Probe, addprobe, bulk, channels, HTTPException

    probe = (await addprobe(Probe(name="Test", site="Lab")))["id"]

    async def upload(text):
        return await bulk(Import(probe=probe, text=text))

    sample = """<playlist xmlns="http://xspf.org/ns/0/"><trackList>
    <track><title>Тест &amp; HD</title><location>udp://@239.1.1.1:1234</location></track>
    <track><location>rtp://10.1.1.1@239.1.1.2:5000</location></track>
    </trackList></playlist>"""
    assert len(await upload(sample)) == 2
    first, second = channels(probe)
    assert (first["name"], first["ip"], first["port"]) == (
        "Тест & HD",
        "239.1.1.1",
        1234,
    )
    assert (second["protocol"], second["source"]) == ("rtp", "10.1.1.1")
    for bad in (
        sample.replace(":5000", ":99999"),
        "<playlist>",
        "<!DOCTYPE playlist>" + sample,
    ):
        try:
            await upload(bad)
        except HTTPException as error:
            assert error.status_code == 422
        else:
            raise AssertionError("Invalid input accepted")
        assert len(channels(probe)) == 2
    assert len(await upload("#EXTM3U\n#EXTINF:-1,Channel\nudp://@239.1.1.3:1234")) == 1
    assert len(await upload("name,protocol,ip,port\nChannel,udp,239.1.1.4,1234")) == 1


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        os.chdir(tmp)
        asyncio.run(check())
    print("XSPF, invalid playlists, M3U and CSV passed")
