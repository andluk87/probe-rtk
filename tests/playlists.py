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

    from app import main, playlist_url
    from unittest.mock import patch
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread

    for url in ("file:///etc/hosts", "http://127.0.0.1/", "http://169.254.169.254/"):
        try:
            playlist_url.fetch(url)
        except HTTPException as error:
            assert error.status_code == 422
        else:
            raise AssertionError("Invalid address accepted")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/link":
                self.send_response(302)
                self.send_header("Location", "/playlist")
                self.end_headers()
                return
            body = sample.encode("cp1251")
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    other = (await addprobe(Probe(name="Other", site="Lab")))["id"]
    await bulk(Import(probe=other, text=sample))
    rev = main.getprobe(probe)["revision"]
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            with patch.object(playlist_url, "address", return_value="127.0.0.1"):
                entries = await main.preview_playlist(
                    probe,
                    main.PlaylistLink(
                        url=f"http://iptv.test:{server.server_port}/link"
                    ),
                )
        finally:
            server.shutdown()
    assert len(channels(probe)) == 4 and entries[0].name == "Тест & HD"
    entries[0].probe = other
    main.images[first["id"]] = b"old"
    await main.apply_playlist(
        probe, main.PlaylistApply(entries=entries, replace_revision=rev)
    )
    assert len(channels(probe)) == 2 and first["id"] not in main.images
    try:
        await main.clear_playlist(probe, rev)
    except HTTPException as error:
        assert error.status_code == 409
    else:
        raise AssertionError("Stale revision accepted")
    assert await main.clear_playlist(probe, rev + 1) == {"deleted": 2}
    assert not channels(probe) and len(channels(other)) == 2


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        os.chdir(tmp)
        asyncio.run(check())
    print("XSPF, invalid playlists, M3U and CSV passed")
