import os, json, time, sqlite3, ssl, threading, base64, hmac, uuid, ipaddress, math
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs

D = Path(os.getenv("DATA", "data"))
db = sqlite3.connect(D / "db", check_same_thread=False)
db.row_factory = sqlite3.Row
q = db.execute
lock = threading.Lock()
db.executescript("""
pragma journal_mode=WAL;
create table if not exists sites(id primary key,ip,last,rev,health);
create table if not exists streams(id primary key,site,config,rev);
create table if not exists metrics(id,t real,status,body,primary key(id,t));
create index if not exists age on metrics(t);
create table if not exists alarms(id integer primary key,stream,reason,start,end,ack default 0);
create table if not exists jobs(id primary key,site,stream,format,seconds,done default 0);
""")


def rows(sql, *args):
    return [dict(x) for x in q(sql, args)]


def configs(site=None):
    return [
        json.loads(r["config"])
        for r in (
            rows("select config from streams where site=?", site)
            if site
            else rows("select config from streams")
        )
    ]


def latest(i):
    a = q(
        "select body from metrics where id=? order by t desc limit 1", (i,)
    ).fetchone()
    return json.loads(a[0]) if a else {}


def event(i, reason, t):
    old = q("select reason from alarms where stream=? and end is null", (i,)).fetchone()
    if old and old[0] == reason:
        return
    if old:
        q("update alarms set end=? where stream=? and end is null", (t, i))
    if reason:
        q("insert into alarms(stream,reason,start) values(?,?,?)", (i, reason, t))


def sync(site, ip, b):
    now = time.time()
    q(
        "insert or replace into sites values(?,?,?,?,?)",
        (site, ip, now, b["rev"], json.dumps(b["health"])),
    )
    event("@" + site, "", now)
    cfg = configs(site)
    ids = {c["id"] for c in cfg}
    for m in b["metrics"]:
        if m["status"] not in ("Critical", "Warning", "Unknown", "Maintenance", "OK"):
            raise ValueError()
        i = m["id"]
        t = m["time"]
        if i not in ids:
            continue
        if (
            q(
                "insert or ignore into metrics values(?,?,?,?)",
                (i, t, m["status"], json.dumps(m)),
            ).rowcount
            and not q(
                "select 1 from metrics where id=? and t>? limit 1", (i, t)
            ).fetchone()
        ):
            event(
                i,
                ",".join(m["errors"]) if m["status"] in ("Critical", "Warning") else "",
                t,
            )
    return dict(
        config=cfg, jobs=rows("select * from jobs where site=? and done=0", site)
    )


def validate(b):
    if (
        not b["name"].strip()
        or b["protocol"] not in ("udp", "rtp")
        or not 1 <= int(b["port"]) <= 65535
    ):
        raise ValueError()
    b["port"] = int(b["port"])
    ipaddress.IPv4Address(b["ip"])
    if b.get("source"):
        ipaddress.IPv4Address(b["source"])
    for k in ("min", "max", "pcr", "psi", "timeout"):
        if k in b and (not math.isfinite(b[k]) or b[k] < 0):
            raise ValueError()
    if b.get("max", 100000) < b.get("min", 0):
        raise ValueError()
    if not q("select 1 from sites where id=?", (b["site"],)).fetchone():
        raise ValueError()


def api(method, path, b, params):
    p = path.split("/")
    kind = p[0]
    i = p[1] if len(p) > 1 else ""
    if method == "GET":
        if path == "health":
            return {"ok": True}
        if kind == "probes":
            sites = rows("select * from sites")
            for s in sites:
                s["online"] = time.time() - s["last"] < 30
                s["health"] = json.loads(s["health"])
            return sites if not i else next(s for s in sites if s["id"] == i)
        if path == "alarms":
            return rows("select * from alarms order by id desc limit 1000")
        if kind == "recordings":
            if not i:
                return rows("select * from jobs order by rowid desc limit 100")
            if q("select 1 from jobs where id=? and done=1", (i,)).fetchone():
                return (D / i).read_bytes()
        if kind == "streams":
            if not i:
                return [dict(c, latest=latest(c["id"])) for c in configs()]
            if p[-1] == "metrics":
                a = float(params.get("from", [0])[0])
                z = float(params.get("to", [time.time() + 60])[0])
                return [
                    json.loads(x[0])
                    for x in q(
                        "select body from metrics where id=? and t between ? and ? order by t desc limit 3600",
                        (i, a, z),
                    )
                ][::-1]
            if p[-1] in ("services", "pids"):
                return latest(i).get(p[-1], {})
    if method == "POST" and kind == "alarms" and p[-1] == "ack":
        q("update alarms set ack=1 where id=?", (i,))
        return {}
    if method == "POST" and path == "recordings":
        site = q("select site from streams where id=?", (b["stream"],)).fetchone()[0]
        if b["format"] not in ("ts", "pcap") or not 1 <= int(b["seconds"]) <= 60:
            raise ValueError()
        j = uuid.uuid4().hex
        q(
            "insert into jobs values(?,?,?,?,?,0)",
            (j, site, b["stream"], b["format"], int(b["seconds"])),
        )
        return dict(id=j)
    if kind == "streams":
        if method == "DELETE" and i:
            q("delete from streams where id=?", (i,))
            q("delete from jobs where stream=? and done=0", (i,))
            event(i, "", time.time())
            return {}
        if (method == "POST" and not i) or (
            method == "PUT"
            and i
            and q("select 1 from streams where id=?", (i,)).fetchone()
        ):
            validate(b)
            b.pop("latest", None)
            b.update(id=i or uuid.uuid4().hex, rev=time.time_ns() // 1000)
            q(
                "insert or replace into streams values(?,?,?,?)",
                (b["id"], b["site"], json.dumps(b), b["rev"]),
            )
            return b
    raise LookupError()


auth = b"Basic " + base64.b64encode(b"admin:" + (D / "password").read_bytes().strip())


class Handler(BaseHTTPRequestHandler):
    timeout = 15

    def reply(self, status, data, mime="application/json"):
        self.send_response(status)
        if status == 401:
            self.send_header("WWW-Authenticate", 'Basic realm="DIPMS"')
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_api(self):
        url = urlsplit(self.path)
        method = self.command
        if not self.server.agent:
            if not hmac.compare_digest(
                self.headers.get("Authorization", "").encode(), auth
            ):
                return self.reply(401, b"")
            if (
                method != "GET"
                and self.headers.get_content_type() != "application/json"
            ):
                return self.reply(415, b"")
            if url.path == "/":
                return self.reply(
                    200,
                    Path("frontend/index.html").read_bytes(),
                    "text/html; charset=utf-8",
                )
            if not url.path.startswith("/api/v1/"):
                return self.reply(404, b"")
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 <= length <= 32 * 1024**2:
                raise ValueError()
            raw = self.rfile.read(length)
            with lock, db:
                if self.server.agent:
                    site = dict(x[0] for x in self.connection.getpeercert()["subject"])[
                        "commonName"
                    ]
                    if method != "POST":
                        raise ValueError()
                    if url.path == "/sync":
                        result = sync(site, self.client_address[0], json.loads(raw))
                    elif url.path.startswith("/upload/"):
                        j = url.path.split("/")[-1]
                        if not q(
                            "select 1 from jobs where site=? and id=?", (site, j)
                        ).fetchone():
                            raise ValueError()
                        (D / j).write_bytes(raw)
                        q("update jobs set done=1 where id=?", (j,))
                        result = {}
                    else:
                        raise LookupError()
                else:
                    result = api(
                        method,
                        url.path[8:],
                        json.loads(raw or b"{}"),
                        parse_qs(url.query),
                    )
        except (
            TypeError,
            ValueError,
            KeyError,
            IndexError,
            StopIteration,
            AttributeError,
            OverflowError,
        ):
            return self.reply(400, b'{"error":"invalid input"}')
        except LookupError:
            return self.reply(404, b"{}")
        if isinstance(result, bytes):
            return self.reply(200, result, "application/octet-stream")
        self.reply(200, json.dumps(result).encode())

    do_GET = do_POST = do_PUT = do_DELETE = handle_api


def serve(port, agent):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(D / "cert.pem", D / "key.pem")
    if agent:
        ctx.load_verify_locations(D / "root.pem")
        ctx.verify_mode = ssl.CERT_REQUIRED
    s = ThreadingHTTPServer(("", port), Handler)
    s.agent = agent
    s.socket = ctx.wrap_socket(
        s.socket, server_side=True, do_handshake_on_connect=False
    )
    threading.Thread(target=s.serve_forever, daemon=True).start()


if __name__ == "__main__":
    serve(8443, False)
    serve(8444, True)
    k = 0
    while True:
        with lock, db:
            now = time.time()
            for s in rows("select id from sites where last<?", now - 30):
                event("@" + s["id"], "Probe Offline", now)
            if k % 60 == 0:
                q("delete from metrics where t<?", (now - 86400,))
        time.sleep(1)
        k += 1
