import asyncio


async def decode(buf, service, s):
    w, h = s["width"], s["height"]
    vf = f"scale=w='if(gt(dar,{w}/{h}),{w},max(2,trunc({h}*dar/2)*2))':h='if(gt(dar,{w}/{h}),max(2,trunc({w}/dar/2)*2),{h})',setsar=1,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"
    args = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-threads",
        "1",
        "-filter_threads",
        "1",
        "-protocol_whitelist",
        "pipe",
        "-f",
        "mpegts",
        "-i",
        "pipe:0",
        "-map",
        f"0:p:{service}:v:0" if service else "0:v:0",
        "-an",
        "-frames:v",
        "1",
        "-vf",
        vf,
        "-threads",
        "1",
        "-q:v",
        str(round(31 - s["quality"] * 0.29)),
        "-c:v",
        "mjpeg",
        "-f",
        "image2pipe",
        "pipe:1",
    ]
    proc = await asyncio.create_subprocess_exec(
        *args, stdin=-1, stdout=-1, stderr=asyncio.subprocess.DEVNULL
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(buf), 8)
        if out.startswith(b"\xff\xd8") and len(out) <= 1500000:
            return out
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()
