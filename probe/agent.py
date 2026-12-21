import os, time, socket, struct, ipaddress, sqlite3, threading, ssl, json, shutil, urllib.request, fcntl
from pathlib import Path
from .analyzer import Analyzer

D = Path(os.getenv("DATA", "data"))


def database():
    db = sqlite3.connect(D / "queue", timeout=10)
    db.execute("pragma journal_mode=WAL")
    return db


def listen(c):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    ip = c["ip"]
    iface = c.get("interface")
    if ipaddress.IPv4Address(ip).is_multicast:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((ip, c["port"]))
        addr = (
            fcntl.ioctl(s, 0x8915, struct.pack("256s", iface.encode()[:15]))[20:24]
            if iface
            else bytes(4)
        )
        group = socket.inet_aton(ip) + addr
        if c.get("source"):
            s.setsockopt(socket.IPPROTO_IP, 39, group + socket.inet_aton(c["source"]))
        else:
            s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, group)
    else:
        s.bind((ip, c["port"]))
    s.settimeout(0.2)
    return s


def pcap(b, src, c):
    now = time.time()
    udp = struct.pack("!HHHH", src[1], c["port"], len(b) + 8, 0)
    ip = struct.pack(
        "!BBHHHBBH4s4s",
        69,
        0,
        28 + len(b),
        0,
        0,
        64,
        17,
        0,
        socket.inet_aton(src[0]),
        socket.inet_aton(c["ip"]),
    )
    x = sum(struct.unpack("!10H", ip))
    while x > 65535:
        x = (x & 65535) + (x >> 16)
    frame = ip[:10] + struct.pack("!H", 65535 - x) + ip[12:] + udp + b
    return (
        struct.pack("<IIII", int(now), int(now % 1 * 1e6), len(frame), len(frame))
        + frame
    )


def watch(c, stop):
    db = database()
    a = Analyzer(c)
    s = None
    active = {}
    while not stop.is_set():
        try:
            if not s:
                s = listen(c)
            b, src = s.recvfrom(65535)
            if not c.get("source") or c["source"] == src[0]:
                ts = a.packet(b, src[0], time.monotonic())
                for j, (end, f, fmt) in active.items():
                    if f.tell() < 30 * 1024**2:
                        f.write(ts if fmt == "ts" else pcap(b, src, c))
        except socket.timeout:
            pass
        except OSError as e:
            a.info["socket_error"] = str(e)
            s = None
            stop.wait(1)
        t = time.monotonic()
        if t - a.tick >= 1:
            with db:
                db.execute(
                    "insert into pending(body) values(?)", (json.dumps(a.report(t)),)
                )
            for j in list(active):
                end, f, fmt = active[j]
                if t >= end:
                    f.close()
                    (D / (j + ".part")).replace(D / (j + ".ready"))
                    del active[j]
            for job in jobs:
                j = job["id"]
                if (
                    job["stream"] == c["id"]
                    and j not in active
                    and not (D / (j + ".ready")).exists()
                ):
                    f = (D / (j + ".part")).open("wb")
                    if job["format"] == "pcap":
                        f.write(
                            struct.pack("<IHHIIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 101)
                        )
                    active[j] = (t + job["seconds"], f, job["format"])
    if s:
        s.close()
    for _, f, _ in active.values():
        f.close()
    db.close()


workers = {}
jobs = []


def apply(config):
    for i, (old, stop, th) in list(workers.items()):
        if old not in config or not th.is_alive():
            stop.set()
            th.join()
            del workers[i]
    for c in config:
        if c["id"] not in workers:
            stop = threading.Event()
            th = threading.Thread(target=watch, args=(c, stop), daemon=True)
            th.start()
            workers[c["id"]] = (c, stop, th)


def post(path, body):
    with urllib.request.urlopen(
        os.getenv("CENTRAL", "https://localhost:8444") + path,
        data=body,
        context=ctx,
        timeout=8,
    ) as response:
        return json.load(response)


if __name__ == "__main__":
    ctx = ssl.create_default_context(cafile=str(D / "root.pem"))
    ctx.load_cert_chain(D / "cert.pem", D / "key.pem")
    db = database()
    db.executescript(
        "create table if not exists pending(id integer primary key,body);create table if not exists settings(body);"
    )
    row = db.execute("select body from settings").fetchone()
    cfg = json.loads(row[0]) if row else []
    apply(cfg)
    while True:
        try:
            batch = db.execute("select * from pending order by id limit 500").fetchall()
            data = dict(
                rev=max((x["rev"] for x in cfg), default=0),
                health=dict(
                    interfaces=[n for _, n in socket.if_nameindex()],
                    load=os.getloadavg(),
                    free=shutil.disk_usage(D).free,
                    queue=db.execute("select count(*) from pending").fetchone()[0],
                ),
                metrics=[json.loads(b) for _, b in batch],
            )
            r = post("/sync", json.dumps(data).encode())
            with db:
                if batch:
                    db.execute("delete from pending where id<=?", (batch[-1][0],))
                if cfg != r["config"]:
                    db.execute("delete from settings")
                    db.execute(
                        "insert into settings values(?)", (json.dumps(r["config"]),)
                    )
            cfg = r["config"]
            jobs = r["jobs"]
            apply(cfg)
            for file in D.glob("*.ready"):
                if any(x["id"] == file.stem for x in jobs):
                    post("/upload/" + file.stem, file.read_bytes())
                file.unlink()
            if len(batch) == 500:
                continue
        except (OSError, ValueError) as e:
            print(e)
        time.sleep(1)
