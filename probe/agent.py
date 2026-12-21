import asyncio, time, os, ssl, json, base64, socket
from pathlib import Path
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException
from receiver import Receiver, payload
from screenshot import decode

D = Path("data")
D.mkdir(exist_ok=True)
cache = D / "config.json"
decoders = asyncio.Semaphore(max(1, int(os.getenv("DECODERS", "4"))))
captures = asyncio.Semaphore(80)


class Channel:
    def __init__(self, c, s, receiver, phase):
        self.c = c
        self.s = s
        self.receiver = receiver
        self.count = 0
        self.tick = self.start = time.monotonic()
        self.last = 0
        self.arrival = 0
        self.buf = None
        self.rate = 0
        self.shot = None
        self.jpeg = None
        self.updated = 0
        self.error = ""
        self.interval = c["interval"] or s["interval"]
        self.task = asyncio.create_task(self.capture(phase))

    def ingest(self, b, t):
        self.count += len(b)
        if t - self.last >= self.s["timeout"]:
            self.arrival = t
            self.shot = self.jpeg = None
        self.last = t
        if self.buf is not None and len(self.buf) < 6 * 1024 * 1024:
            self.buf.extend(payload(b, self.c["protocol"]))

    def measure(self, t):
        self.rate = round(self.count * 8 / (t - self.tick) / 1e6, 2)
        self.count = 0
        self.tick = t
        if t - self.last >= self.s["timeout"]:
            self.shot = self.jpeg = None

    def report(self, t):
        if not self.last and t - self.start < self.s["timeout"]:
            status = "UNKNOWN"
        elif t - self.last >= self.s["timeout"]:
            status = "OFFLINE"
        elif self.shot and t - self.updated <= self.s["warning"]:
            status = "ONLINE"
        elif t - self.arrival < self.s["warning"]:
            status = "UNKNOWN"
        else:
            status = "WARNING"
        return dict(
            id=self.c["id"],
            status=status,
            rate=self.rate if status != "OFFLINE" else 0,
            shot=self.shot,
            time=time.time(),
            error=self.receiver.error or self.error,
        )

    async def capture(self, phase):
        await asyncio.sleep(phase)
        while True:
            start = time.monotonic()
            try:
                async with captures:
                    self.buf = bytearray()
                    await asyncio.sleep(min(2.5, max(0.85, self.interval * 0.65)))
                    buf, self.buf = self.buf, None
                    sampled_at = time.monotonic()
                    if buf:
                        async with decoders:
                            jpeg = await decode(buf, self.c["service"], self.s)
                        if (
                            jpeg
                            and time.monotonic() - self.last < self.s["timeout"]
                            and self.arrival <= sampled_at
                        ):
                            self.shot = time.time()
                            self.updated = time.monotonic()
                            self.jpeg = jpeg
                            self.error = ""
                        else:
                            self.error = "FFmpeg: no video frame"
            except (OSError, TimeoutError) as e:
                self.error = str(e) or "FFmpeg timeout"
            await asyncio.sleep(max(0.1, start + self.interval - time.monotonic()))


class Monitor:
    def __init__(self):
        self.cfg = {}
        self.channels = {}
        self.receivers = {}

    async def apply(self, cfg):
        reset = any(
            cfg.get(k) != self.cfg.get(k)
            for k in ("id", "restart", "settings", "iface")
        )
        desired = {x["id"]: x for x in cfg["channels"] if x["enabled"]}
        pending = []
        for i, c in list(self.channels.items()):
            if reset or desired.get(i) != c.c:
                c.receiver.channels.remove(c)
                c.task.cancel()
                pending.append(c.task)
                del self.channels[i]
        for key, r in list(self.receivers.items()):
            if not r.channels:
                r.task.cancel()
                pending.append(r.task)
                del self.receivers[key]
        await asyncio.gather(*pending, return_exceptions=True)
        for n, (i, c) in enumerate(desired.items()):
            if i in self.channels:
                continue
            key = (c["ip"], c["port"], c["iface"] or cfg["iface"], c["source"])
            if key not in self.receivers:
                self.receivers[key] = Receiver(key)
            r = self.receivers[key]
            phase = n / len(desired) * (c["interval"] or cfg["settings"]["interval"])
            channel = Channel(c, cfg["settings"], r, phase)
            self.channels[i] = channel
            r.channels.append(channel)
        tmp = cache.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg))
        tmp.replace(cache)
        self.cfg = cfg
        await asyncio.sleep(0)

    async def meter(self):
        while True:
            await asyncio.sleep(1)
            now = time.monotonic()
            for c in self.channels.values():
                c.measure(now)

    async def sync(self, ws):
        sent = {}
        heartbeat = 0
        while True:
            t = time.monotonic()
            metrics = []
            size = 0
            for i, c in self.channels.items():
                m = c.report(t)
                if c.jpeg and c.shot != sent.get(i) and size < 12 * 1024**2:
                    m["jpeg"] = base64.b64encode(c.jpeg).decode()
                    sent[i] = c.shot
                    size += len(m["jpeg"])
                metrics.append(m)
            b = dict(
                metrics=metrics, rev=self.cfg.get("rev", 0), probe=self.cfg.get("id")
            )
            if t - heartbeat >= 5 or not heartbeat:
                b["heartbeat"] = stats()
                heartbeat = t
            await ws.send(json.dumps(b))
            r = json.loads(await asyncio.wait_for(ws.recv(), 10))
            if "rev" in r:
                await self.apply(r)
                sent.clear()
                continue
            await asyncio.sleep(max(0.01, 1 + t - time.monotonic()))


def cpu():
    a = list(map(int, Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
    return sum(a), a[3] + a[4]


previous = cpu()


def stats():
    global previous
    current = cpu()
    busy = 100 * (1 - (current[1] - previous[1]) / max(1, current[0] - previous[0]))
    previous = current
    mem = {
        x.split(":")[0]: int(x.split()[1])
        for x in Path("/proc/meminfo").read_text().splitlines()
    }
    return dict(
        cpu=round(busy, 1),
        ram=round(100 * (1 - mem["MemAvailable"] / mem["MemTotal"]), 1),
        version="1.0",
        interfaces=[x[1] for x in socket.if_nameindex()],
    )


async def main():
    monitor = Monitor()
    if cache.exists():
        await monitor.apply(json.loads(cache.read_text()))
    meter = asyncio.create_task(monitor.meter())
    url = os.environ["SERVER_URL"].rstrip("/")
    if not url.startswith("https://"):
        raise ValueError("HTTPS required")
    while True:
        try:
            ctx = ssl.create_default_context()
            if (D / "cert.pem").exists():
                ctx.load_verify_locations(str(D / "cert.pem"))
            token = Path(os.environ["PROBE_TOKEN_FILE"]).read_text().strip()
            async with connect(
                "wss://" + url[8:] + "/agent",
                ssl=ctx,
                additional_headers={"Authorization": "Bearer " + token},
                proxy=None,
                max_size=16 * 1024**2,
                compression=None,
            ) as ws:
                print("Connected", flush=True)
                await monitor.sync(ws)
        except (OSError, WebSocketException, TimeoutError) as e:
            print(type(e).__name__, str(e)[:160], flush=True)
            await asyncio.sleep(3)


if __name__ == "__main__":
    asyncio.run(main())
