import asyncio, time, os, ssl, json, base64, socket
from pathlib import Path
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException
from receiver import sample
from screenshot import decode

D = Path("data")
D.mkdir(exist_ok=True)
cache = D / "config.json"


class Channel:
    def __init__(self, c, cfg):
        self.c = c
        self.s = cfg["settings"]
        self.key = (c["ip"], c["port"], c["iface"] or cfg["iface"], c["source"])
        self.interval = c["interval"] or self.s["interval"]
        self.due = 0
        self.jpeg = self.shot = self.measured = None
        self.rate = 0
        self.status = "UNKNOWN"
        self.error = ""

    def report(self):
        return dict(
            id=self.c["id"],
            status=self.status,
            rate=self.rate,
            shot=self.shot,
            time=self.measured,
            error=self.error,
        )

    async def poll(self):
        self.due = time.monotonic() + self.interval
        duration = min(2.5, max(1.0, self.interval * 0.65))
        rate, buf = await sample(
            self.key, self.c["protocol"], self.s["timeout"], duration
        )
        measured = time.time()
        jpeg = None
        if buf:
            jpeg = await decode(buf, self.c["service"], self.s)
        # Commit a complete result. Waiting in the queue is not signal loss.
        self.measured = measured
        self.rate = rate
        self.error = ""
        if buf is None:
            self.status = "OFFLINE"
        elif jpeg:
            self.status = "ONLINE"
        else:
            self.error = "FFmpeg: no video frame"
            if self.shot and measured - self.shot <= self.s["warning"]:
                return
            self.status = "WARNING"
        self.jpeg = jpeg
        self.shot = measured if jpeg else None


class Monitor:
    def __init__(self):
        self.cfg = {}
        self.channels = {}
        self.worker = None

    async def apply(self, cfg):
        desired = {x["id"]: x for x in cfg["channels"] if x["enabled"]}
        reset = any(
            cfg.get(k) != self.cfg.get(k)
            for k in ("id", "restart", "settings", "iface")
        )
        # Wait for the previous socket and FFmpeg child to exit before replacing the queue.
        if self.worker:
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)
        if reset:
            self.channels.clear()
        for i in list(self.channels):
            if i not in desired:
                del self.channels[i]
        for i, c in desired.items():
            if i not in self.channels or self.channels[i].c != c:
                self.channels[i] = Channel(c, cfg)
        tmp = cache.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg))
        tmp.replace(cache)
        self.cfg = cfg
        self.worker = asyncio.create_task(self.run())

    async def run(self):
        while self.channels:
            now = time.monotonic()
            for i, c in self.channels.items():
                if c.due <= now:
                    break
            else:
                await asyncio.sleep(min(x.due for x in self.channels.values()) - now)
                continue
            # Rotate after each attempt, including timeouts and socket errors.
            try:
                await c.poll()
            except Exception as exc:
                c.error = str(exc) or type(exc).__name__
                c.status = "WARNING"
                c.rate = 0
                c.measured = time.time()
                c.shot = c.jpeg = None
                print("Poll failed", i, c.error, flush=True)
            self.channels[i] = self.channels.pop(i)
            await asyncio.sleep(0)

    async def sync(self, ws):
        sent = {}
        heartbeat = 0
        while True:
            t = time.monotonic()
            metrics = []
            size = 0
            for i, c in self.channels.items():
                m = c.report()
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
        version="1.1-sequential",
        interfaces=[x[1] for x in socket.if_nameindex()],
    )


async def main():
    monitor = Monitor()
    if cache.exists():
        await monitor.apply(json.loads(cache.read_text()))
    print("Sequential polling: one stream at a time", flush=True)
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
