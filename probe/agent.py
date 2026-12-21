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
        self.completed = None
        self.jpeg = self.shot = self.measured = None
        self.status_time = self.rate_time = None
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
            status_time=self.status_time,
            rate_time=self.rate_time,
            error=self.error,
            completed=self.completed,
            next_poll=time.time() + max(0, self.due - time.monotonic()),
        )

    async def poll(self, mode="all"):
        duration = min(2.5, max(1.0, self.interval * 0.65))
        rate, buf = await sample(
            self.key, self.c["protocol"], self.s["timeout"], duration, mode
        )
        measured = time.time()
        jpeg = None
        if buf and mode in ("frame", "all"):
            jpeg = await decode(buf, self.c["service"], self.s)
        self.measured = measured
        self.error = ""
        if mode in ("status", "all"):
            self.status_time = measured
        if mode in ("rate", "all"):
            self.rate_time = measured
            self.rate = rate
        if mode == "status":
            self.status = "ONLINE" if buf is not None else "OFFLINE"
            return
        if mode == "rate":
            return
        if mode == "frame":
            if jpeg:
                self.jpeg, self.shot = jpeg, measured
            else:
                self.error = "Нет сигнала" if buf is None else "FFmpeg: no video frame"
            return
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
        self.wake = asyncio.Event()
        self.pending = {}
        self.active = None

    def request(self, requests):
        for i, token in requests.items():
            c = self.channels.get(i)
            if c and token != c.completed and self.pending.get(i) != token:
                self.pending[i] = token
                self.wake.set()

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
        # Spread the cycle over enabled inputs. Keep the existing results while waiting.
        now = time.monotonic()
        for index, i in enumerate(desired):
            c = self.channels[i]
            c.due = now + c.interval * index / len(desired)
        self.pending.clear()
        self.active = None
        tmp = cache.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg))
        tmp.replace(cache)
        self.cfg = cfg
        self.worker = asyncio.create_task(self.run())

    async def run(self):
        last_manual = False
        while self.channels:
            now = time.monotonic()
            first = min(self.channels, key=lambda k: self.channels[k].due)
            # Favor requests, but don't starve the schedule under repeated clicks.
            if self.pending and (not last_manual or self.channels[first].due > now):
                i = next(iter(self.pending))
            elif self.channels[first].due <= now:
                i = first
            else:
                self.wake.clear()
                try:
                    await asyncio.wait_for(
                        self.wake.wait(), self.channels[first].due - now
                    )
                except TimeoutError:
                    pass
                continue
            c = self.channels[i]
            token = self.pending.get(i)
            last_manual = token is not None
            mode = token.partition(":")[0] if token and ":" in token else "all"
            scheduled = c.due <= now
            if scheduled:
                mode = "all"
            self.active = i
            try:
                await c.poll(mode)
            except Exception as exc:
                c.error = str(exc) or type(exc).__name__
                c.measured = time.time()
                if mode in ("all", "status"):
                    c.status = "WARNING"
                    c.status_time = c.measured
                if mode in ("all", "rate"):
                    c.rate = 0
                    c.rate_time = c.measured
                if mode == "all":
                    c.shot = c.jpeg = None
                print("Poll failed", i, c.error, flush=True)
            self.active = None
            if token and self.pending.get(i) == token:
                c.completed = self.pending.pop(i)
            # An extra capture between slots must not shift the regular schedule.
            end = time.monotonic()
            if scheduled and c.due <= end:
                c.due += (int((end - c.due) / c.interval) + 1) * c.interval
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
                active=self.active,
                metrics=metrics,
                rev=self.cfg.get("rev", 0),
                probe=self.cfg.get("id"),
            )
            if t - heartbeat >= 5 or not heartbeat:
                b["heartbeat"] = stats()
                heartbeat = t
            await ws.send(json.dumps(b))
            r = json.loads(await asyncio.wait_for(ws.recv(), 10))
            self.request(r.get("requests", {}))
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
        version="1.3-daily",
        selective=True,
        on_demand=True,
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
