"""Run in the probe image with python - < tests/codecs.py."""

import asyncio, subprocess
from screenshot import decode


def source(codec):
    return subprocess.check_output(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=480x360:rate=25",
            "-t",
            "1",
            "-c:v",
            codec,
            "-threads",
            "1",
            "-g",
            "10",
            *(
                ["-x265-params", "pools=none:log-level=error"]
                if codec == "libx265"
                else []
            ),
            "-f",
            "mpegts",
            "-",
        ]
    )


async def test():
    s = dict(width=320, height=180, quality=75)
    for codec in ("mpeg2video", "libx264", "libx265"):
        img = await decode(source(codec), 1, s)
        assert img
        raw = subprocess.check_output(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-i",
                "-",
                "-threads",
                "1",
                "-pix_fmt",
                "gray",
                "-f",
                "rawvideo",
                "-",
            ],
            input=img,
        )
        assert len(raw) == 320 * 180 and max(raw[320 * 40 : 320 * 40 + 30]) < 10
        print(codec, "JPEG 320x180, pillarbox OK")
    multi = subprocess.check_output(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=black:s=320x180:d=1",
            "-f",
            "lavfi",
            "-i",
            "color=white:s=320x180:d=1",
            "-map",
            "0:v",
            "-map",
            "1:v",
            "-c:v",
            "mpeg2video",
            "-threads",
            "1",
            "-program",
            "program_num=101:st=0",
            "-program",
            "program_num=202:st=1",
            "-f",
            "mpegts",
            "-",
        ]
    )
    a, b = await decode(multi, 101, s), await decode(multi, 202, s)
    assert a and b and a != b and not await decode(multi, 999, s)
    print("MPTS Service ID OK")


asyncio.run(test())
