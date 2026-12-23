"""Cross-version Docker image comparison. Shared with the remote Python receiver."""

import hashlib
import json
import re
import subprocess


def fingerprint(info):
    layers = info["RootFS"]["Layers"]
    if not layers or not all(
        re.fullmatch(r"sha256:[0-9a-f]{64}", layer) for layer in layers
    ):
        raise ValueError("Docker не вернул контрольные суммы слоёв")
    config = info["Config"]
    # Old engines can reserialize image metadata during docker load. Compare
    # ordered filesystem layers and the effective Linux runtime configuration.
    keys = (
        "User",
        "Env",
        "Entrypoint",
        "Cmd",
        "WorkingDir",
        "Volumes",
        "ExposedPorts",
        "Healthcheck",
        "StopSignal",
        "Shell",
        "OnBuild",
    )
    values = [
        info["Os"],
        info["Architecture"],
        layers,
        [config.get(k) or None for k in keys],
    ]
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def inspect_image(ref):
    proc = subprocess.run(
        ["docker", "image", "inspect", ref],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    if proc.returncode:
        return None
    return json.loads(proc.stdout)[0]


def local_id(image, signature, candidates=()):
    for ref in dict.fromkeys([image, "iptv-monitor-probe:latest", *candidates]):
        info = inspect_image(ref)
        if not info:
            continue
        actual = info["Id"]
        if re.fullmatch("sha256:[0-9a-f]{64}", actual) and (
            actual == image or fingerprint(info) == signature
        ):
            return actual
    return None
