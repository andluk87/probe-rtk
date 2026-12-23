"""Run inside the probe image with tools/probe_start.py mounted at /probe_start.py."""

import importlib.util
import os
import subprocess
import sys
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("launcher", "/probe_start.py")
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)
# Reproduce the older Docker response with a second, restrictive test rule.
with patch.object(launcher.errno, "ENOSYS", launcher.errno.EPERM):
    launcher.deny_clone3()
try:
    launcher.check_thread()
except RuntimeError as err:
    assert str(err) == "can't start new thread"
    print("Reproduced:", err, flush=True)
else:
    raise AssertionError("Expected the old Docker thread error")
old = os.uname_result(("Linux", "probe", "4.19.0-8-amd64", "test", "x86_64"))
with patch.object(os, "uname", return_value=old):
    assert launcher.check() == "legacy"
# Verify the filter is inherited across exec by Python and by FFmpeg.
subprocess.run(
    [
        sys.executable,
        "-c",
        "import agent,threading; t=threading.Thread(); t.start(); t.join()",
    ],
    check=True,
)
subprocess.run(
    [
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=128x72",
        "-frames:v",
        "1",
        "-threads",
        "1",
        "-f",
        "mjpeg",
        "-",
    ],
    stdout=subprocess.DEVNULL,
    check=True,
)
print("Legacy thread, exec and FFmpeg checks OK")
