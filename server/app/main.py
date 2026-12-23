import asyncio, base64, hashlib, hmac, ipaddress, json, os, re, secrets, sqlite3, subprocess, sys, time
from pathlib import Path
from typing import Literal
import math
from fastapi import (
    FastAPI,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
    Response,
    Depends,
)
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
import uvicorn

os.umask(0o077)
data = Path("data")
data.mkdir(exist_ok=True)
db = sqlite3.connect(data / "monitor.db")
db.row_factory = sqlite3.Row
q = db.execute
db.executescript("""
pragma journal_mode=WAL;
create table if not exists users(name text primary key,salt,hash,role,prefs default '{}');
create table if not exists probes(id text primary key,name,site,iface,token unique,revision integer,restart integer);
create table if not exists channels(id text primary key,probe,body);
create index if not exists by_probe on channels(probe);
create table if not exists channel_links(channel text primary key, slug text not null unique);
create trigger if not exists remove_channel_link after delete on channels
begin
    delete from channel_links where channel=old.id;
end;
create table if not exists joblog(seq integer primary key autoincrement,kind text,subject text,stamp real,line text);
create index if not exists joblog_by_subject on joblog(kind,subject,seq);
create table if not exists install_links(ip text primary key,probe text unique);
create table if not exists installations(ip text primary key,percent integer,message text,phase text,updated real);
create table if not exists updater(id integer primary key,beat real,targets text);
create table if not exists deployments(probe text primary key,target text unique,phase text,message text,updated real,batch text);
create table if not exists settings(id integer primary key,body);
""")
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
sessions = {}
health = {}
live = {}
images = {}
connections = {}
signals = {}


def signal(site=None):
    if site is None:
        for event in signals.values():
            event.set()
    elif site in signals:
        signals[site].set()


def fresh(h):
    return time.time() - h.get("last", 0) < (75 if h.get("delta") else 15)


pending = {}


def uid():
    return secrets.token_hex(12)


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def password(p, salt):
    return hashlib.scrypt(p.encode(), salt=salt, n=16384, r=8, p=1)


def user(name, p, role):
    salt = os.urandom(16)
    with db:
        q(
            "insert or replace into users(name,salt,hash,role) values(?,?,?,?)",
            (name, salt, password(p, salt), role),
        )
    for key in list(sessions):
        if sessions[key][0] == name:
            del sessions[key]


def identity(obj):
    name, role, expiry = sessions.get(obj.cookies.get("session"), ("", "", 0))
    if time.time() > expiry:
        raise HTTPException(401)
    return name, role


async def auth(r: Request):
    return identity(r)


async def admin(r: Request):
    if identity(r)[1] != "Administrator":
        raise HTTPException(403)
    if r.headers.get("x-monitor") != "1":
        raise HTTPException(403)


class Login(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


@app.post("/login")
async def login(b: Login, r: Response):
    row = q("select * from users where name=?", (b.name,)).fetchone()
    if not row or not hmac.compare_digest(
        row["hash"], await asyncio.to_thread(password, b.password, row["salt"])
    ):
        raise HTTPException(401)
    now = time.time()
    for key in list(sessions):
        if sessions[key][2] < now:
            del sessions[key]
    if len(sessions) >= 2048:
        raise HTTPException(429)
    key = secrets.token_urlsafe(32)
    sessions[key] = (b.name, row["role"], now + 86400)
    r.set_cookie(
        "session", key, httponly=True, secure=True, samesite="strict", max_age=86400
    )
    return {"role": row["role"]}


@app.post("/logout")
async def logout(r: Request, res: Response):
    sessions.pop(r.cookies.get("session"), None)
    res.delete_cookie("session")


@app.post("/api/viewer", dependencies=[Depends(admin)])
async def viewer(b: Login):
    if b.name.casefold() == "admin":
        raise HTTPException(400)
    user(b.name, b.password, "Viewer")


DEFAULT_INTERVAL = 86400


class Settings(BaseModel):
    width: int = Field(320, ge=80, le=1280, multiple_of=2)
    height: int = Field(180, ge=46, le=720, multiple_of=2)
    quality: int = Field(75, ge=1, le=100)
    interval: int = Field(DEFAULT_INTERVAL, ge=1, le=DEFAULT_INTERVAL)
    timeout: int = Field(3, ge=1, le=120)
    warning: int = Field(30, ge=2, le=7200)


def settings():
    row = q("select body from settings").fetchone()
    return json.loads(row[0]) if row else Settings().model_dump()


def migrate_schedule():
    # Apply the new default to installed channels once, preserving subsequent edits.
    if q("pragma user_version").fetchone()[0] >= 3:
        return
    with db:
        cfg = settings()
        cfg["interval"] = DEFAULT_INTERVAL
        q("insert or replace into settings values(1,?)", (json.dumps(cfg),))
        for row in q("select id,body from channels").fetchall():
            c = json.loads(row["body"])
            if c.get("interval") is not None:
                c["interval"] = None
                q("update channels set body=? where id=?", (json.dumps(c), row["id"]))
        q("update probes set revision=revision+1")
        q("pragma user_version=3")


migrate_schedule()


def invalidate(ids):
    for i in ids:
        pending.pop(i, None)
        live.pop(i, None)
        images.pop(i, None)


@app.put("/api/settings", dependencies=[Depends(admin)])
async def update(b: Settings):
    with db:
        q("insert or replace into settings values(1,?)", (b.model_dump_json(),))
        q("update probes set revision=revision+1")
    pending.clear()
    invalidate(list(live))
    images.clear()
    signal()


@app.put("/api/prefs")
async def prefs(b: dict, r: Request):
    name, _ = identity(r)
    if r.headers.get("x-monitor") != "1" or len(json.dumps(b)) > 4096:
        raise HTTPException(400)
    with db:
        q("update users set prefs=? where name=?", (json.dumps(b), name))


@app.get("/api/me")
async def me(a=Depends(auth)):
    return dict(
        name=a[0],
        role=a[1],
        prefs=json.loads(
            q("select prefs from users where name=?", (a[0],)).fetchone()[0]
        ),
    )


class Probe(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    site: str = Field(min_length=1, max_length=100)
    iface: str = Field("", max_length=15)


def getprobe(i):
    row = q("select * from probes where id=?", (i,)).fetchone()
    if not row:
        raise HTTPException(404)
    return row


def channels(i=None):
    return [
        json.loads(r[0])
        for r in (
            q("select body from channels where probe=?", (i,))
            if i
            else q("select body from channels")
        )
    ]


TRANSLITERATION = str.maketrans(
    dict(
        zip(
            "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
            "a b v g d e yo zh z i y k l m n o p r s t u f kh ts ch sh shch _ y _ e yu ya".split(),
            strict=True,
        )
    )
)


def slug_part(value, fallback):
    text = value.lower().translate(TRANSLITERATION).replace("+", " plus ")
    return re.sub("[^a-z0-9]+", "-", text).strip("-") or fallback


def assign_link(channel_id, site, name):
    # Allocate once so renamed channels and duplicate names keep stable bookmarks.
    base = slug_part(site, "site") + "/" + slug_part(name, "channel")
    slug = base
    n = 1
    while not q(
        "insert into channel_links values(?,?) on conflict(slug) do nothing",
        (channel_id, slug),
    ).rowcount:
        n += 1
        slug = f"{base}-{n}"


def backfill_links():
    with db:
        rows = q("""select c.id, p.site, c.body from channels c
                  join probes p on p.id=c.probe
                  left join channel_links l on l.channel=c.id
                  where l.channel is null order by c.rowid""").fetchall()
        for row in rows:
            assign_link(row["id"], row["site"], json.loads(row["body"])["name"])


backfill_links()


def update_state():
    row = q("select * from updater where id=1").fetchone()
    return dict(
        ready=bool(row and time.time() - row["beat"] < 15),
        installs=[
            dict(x)
            for x in q(
                "select * from installations where phase!='done' or ip in (select ip from installations order by updated desc limit 5) order by updated desc"
            )
        ],
        targets=json.loads(row["targets"]) if row else [],
        jobs={r["probe"]: dict(r) for r in q("select * from deployments")},
    )


@app.get("/api/joblog/{kind}/{subject}", dependencies=[Depends(admin)])
async def joblog(kind: Literal["install", "update"], subject: str, after: int = 0):
    return [
        dict(row)
        for row in q(
            "select seq,stamp,line from joblog where kind=? and subject=? and seq>? order by seq limit 500",
            (kind, subject, after),
        )
    ]


@app.post("/api/install", dependencies=[Depends(admin)])
async def install_probe(r: Request):
    # Avoid validation errors that echo credential fields in response bodies.
    try:
        body = await r.json()
        address = ipaddress.IPv4Address(str(body["ip"]))
        password = body["password"]
        if (
            address.is_loopback
            or address.is_multicast
            or address.is_unspecified
            or address.is_reserved
            or address.is_link_local
        ):
            raise ValueError()
        if (
            not isinstance(password, str)
            or not 1 <= len(password) <= 512
            or any(c in password for c in "\n\r\0")
        ):
            raise ValueError()
    except (ValueError, TypeError, KeyError):
        raise HTTPException(400, "Проверьте IPv4 и пароль root")
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_unix_connection(str(data / "install.sock")), 3
        )
        try:
            writer.write(
                json.dumps(
                    dict(
                        ip=str(address),
                        password=password,
                        retry=body.get("retry") is True,
                    ),
                    ensure_ascii=False,
                ).encode()
                + b"\n"
            )
            await writer.drain()
            result = await asyncio.wait_for(reader.read(64), 6)
        finally:
            writer.close()
    except (OSError, TimeoutError):
        raise HTTPException(503, "Проверьте службу iptv-updater на центре")
    if result != b"ok":
        raise HTTPException(
            409,
            {
                b"busy": "Дождитесь окончания установки",
                b"exists": "Адрес уже привязан к пробнику",
            }.get(result, "Не удалось начать установку"),
        )
    return {"started": True}


class Binding(BaseModel):
    target: str = Field(max_length=512)


@app.put("/api/updates/{i}", dependencies=[Depends(admin)])
async def bind_update(i: str, b: Binding):
    getprobe(i)
    state = update_state()
    if state["jobs"].get(i, {}).get("phase") in ("queued", "running"):
        raise HTTPException(409, "Дождитесь завершения обновления")
    if b.target and b.target not in state["targets"]:
        raise HTTPException(400, "Адрес отсутствует в списке SSH")
    if b.target and any(
        r["target"] == b.target and k != i for k, r in state["jobs"].items()
    ):
        raise HTTPException(409, "Этот адрес уже назначен другому пробнику")
    with db:
        q("delete from deployments where probe=?", (i,))
        if b.target:
            q("insert into deployments values(?,?,'idle','Готов',0,'')", (i, b.target))


@app.post("/api/updates/{i}", dependencies=[Depends(admin)])
async def enqueue_update(i: str):
    if i != "all":
        getprobe(i)
    state = update_state()
    if not state["ready"]:
        raise HTTPException(503, "Служба обновлений недоступна")
    batch = uid()
    count = 0
    with db:
        for r in q("select id from probes where token is not null").fetchall():
            key = r["id"]
            job = state["jobs"].get(key)
            if (
                i not in ("all", key)
                or not job
                or job["target"] not in state["targets"]
                or job["phase"] in ("queued", "running")
            ):
                continue
            count += q(
                "update deployments set phase='queued',message='В очереди',updated=?,batch=? where probe=? and phase not in ('running','queued')",
                (time.time(), batch, key),
            ).rowcount
    if not count:
        raise HTTPException(409, "Нет доступных пробников с привязкой SSH")
    return {"count": count}


@app.post("/api/probes", dependencies=[Depends(admin)])
async def addprobe(b: Probe):
    token = secrets.token_urlsafe(32)
    i = uid()
    with db:
        q(
            "insert into probes values(?,?,?,?,?,1,0)",
            (i, b.name, b.site, b.iface, digest(token)),
        )
    return dict(id=i, token=token)


@app.put("/api/probes/{i}", dependencies=[Depends(admin)])
async def editprobe(i: str, b: Probe):
    getprobe(i)
    with db:
        q(
            "update probes set name=?,site=?,iface=?,revision=revision+1 where id=?",
            (b.name, b.site, b.iface, i),
        )
    signal(i)


@app.post("/api/probes/{i}/{action}", dependencies=[Depends(admin)])
async def action(i: str, action: Literal["restart", "rotate", "revoke", "delete"]):
    getprobe(i)
    token = secrets.token_urlsafe(32) if action == "rotate" else None
    invalidate([x["id"] for x in channels(i)])
    with db:
        if action == "restart":
            q(
                "update probes set revision=revision+1,restart=restart+1 where id=?",
                (i,),
            )
        elif action == "delete":
            q("delete from channels where probe=?", (i,))
            q("delete from deployments where probe=?", (i,))
            q("delete from install_links where probe=?", (i,))
            q("delete from probes where id=?", (i,))
        else:
            q(
                "update probes set token=? where id=?",
                (digest(token) if token else None, i),
            )
    signal(i)
    if action != "restart":
        health.pop(i, None)
        if i in connections:
            await connections.pop(i).close(4001)
    return dict(token=token)


class Channel(BaseModel):
    id: str = ""
    name: str = Field(min_length=1, max_length=150)
    probe: str
    protocol: Literal["udp", "rtp"]
    ip: ipaddress.IPv4Address
    port: int = Field(ge=1, le=65535)
    source: ipaddress.IPv4Address | None = None
    iface: str = Field("", max_length=15)
    service: int | None = Field(None, ge=1, le=65535)
    interval: int | None = Field(None, ge=1, le=DEFAULT_INTERVAL)
    enabled: bool = True


@app.post("/api/channels", dependencies=[Depends(admin)])
async def save(items: list[Channel]):
    return store_channels(items)


def erase_playlist(i, revision):
    if getprobe(i)["revision"] != revision:
        raise HTTPException(
            409, "Список каналов изменился. Проверьте его и повторите действие"
        )
    removed = [r[0] for r in q("select id from channels where probe=?", (i,))]
    q("delete from channels where probe=?", (i,))
    return removed


def store_channels(items, replace=None, revision=None):
    changed = set()
    ids = []
    with db:
        removed = erase_playlist(replace, revision) if replace else []
        if replace:
            changed.add(replace)
        for c in items:
            probe = getprobe(c.probe)
            changed.add(c.probe)
            if c.id:
                old = q("select probe from channels where id=?", (c.id,)).fetchone()
                if not old:
                    raise HTTPException(404)
                changed.add(old[0])
            else:
                c.id = uid()
                assign_link(c.id, probe["site"], c.name)
            ids.append(c.id)
            q(
                "insert into channels values(?,?,?) on conflict(id) do update set probe=excluded.probe, body=excluded.body",
                (c.id, c.probe, c.model_dump_json()),
            )
        for i in changed:
            q("update probes set revision=revision+1 where id=?", (i,))
    invalidate(removed + ids)
    for i in changed:
        signal(i)
    return ids


@app.delete("/api/channels/{i}", dependencies=[Depends(admin)])
async def remove(i: str):
    with db:
        q(
            "update probes set revision=revision+1 where id=(select probe from channels where id=?)",
            (i,),
        )
        q("delete from channels where id=?", (i,))
    invalidate([i])
    signal()


@app.get("/")
async def index():
    return FileResponse("web/index.html")


RefreshMode = Literal["all", "status", "rate", "frame"]


def queue_refresh(c, mode):
    if not c["enabled"]:
        return "Мониторинг отключён"
    site = c["probe"]
    h = health.get(site, {})
    if site not in connections or not fresh(h):
        return "Пробник не подключён"
    stats = h.get("stats", {})
    if not stats.get("on_demand") or (mode != "all" and not stats.get("selective")):
        return "Обновите пробник до версии 1.3"
    if c["id"] in pending:
        return "Канал уже в очереди"
    pending[c["id"]] = mode + ":" + uid()
    signal(site)


@app.post("/api/channels/{i}/refresh", dependencies=[Depends(admin)])
async def refresh_channel(i: str, mode: RefreshMode = "all"):
    if i == "all":
        count = 0
        skipped = {}
        for c in channels():
            reason = queue_refresh(c, mode)
            if reason:
                skipped[reason] = skipped.get(reason, 0) + 1
            else:
                count += 1
        return dict(count=count, skipped=skipped)
    row = q("select body from channels where id=?", (i,)).fetchone()
    if not row:
        raise HTTPException(404, "Канал удалён")
    reason = queue_refresh(json.loads(row["body"]), mode)
    if reason:
        raise HTTPException(409, reason)
    return {"request": pending[i]}


@app.get("/api/frame/{i}")
async def frame(i: str, a=Depends(auth)):
    if i not in images or live.get(i, {}).get("shot") != images[i][0]:
        raise HTTPException(404)
    return Response(
        images[i][1],
        media_type="image/jpeg",
        headers={"Cache-Control": "private, no-store"},
    )


@app.get("/api/ready")
async def ready(r: Request):
    token = digest(r.headers.get("authorization", "").removeprefix("Bearer "))
    row = q("select id,revision from probes where token=?", (token,)).fetchone()
    if not row:
        raise HTTPException(401)
    h = health.get(row["id"], {})
    return dict(
        ready=row["id"] in connections and fresh(h) and h.get("ack") == row["revision"],
        rev=row["revision"],
    )


@app.websocket("/agent")
async def agent(ws: WebSocket):
    token = digest(ws.headers.get("authorization", "").removeprefix("Bearer "))
    row = q("select id from probes where token=?", (token,)).fetchone()
    if not row:
        return await ws.close()
    i = row[0]
    await ws.accept()
    if i in connections:
        await connections[i].close(4002)
    connections[i] = ws
    event = signals[i] = asyncio.Event()
    incoming = None
    delivered = {}
    revision = None
    first = True
    delta = False
    h = health.setdefault(i, {})
    try:
        # Keep a single receive outstanding. Local edits and manual requests
        # can wake this loop independently of inbound traffic.
        while connections.get(i) is ws:
            if incoming is None:
                incoming = asyncio.create_task(
                    asyncio.wait_for(ws.receive_json(), 75 if delta else 12)
                )
                incoming.add_done_callback(lambda _: event.set())
            await event.wait()
            event.clear()
            if connections.get(i) is not ws:
                break
            b = None
            if incoming.done():
                b = incoming.result()
                incoming = None
                if first:
                    delta = b.get("delta") == 1
                    h["delta"] = delta
                if "heartbeat" in b:
                    h.update(last=time.time(), ip=ws.client.host, stats=b["heartbeat"])
                h["ack"] = b.get("rev", 0)
            elif first or not delta:
                continue
            p = getprobe(i)
            if p["token"] != token:
                break
            current = p["revision"]
            changed = revision != current
            if changed:
                revision = current
                allowed = {
                    x[0] for x in q("select id from channels where probe=?", (i,))
                }
                delivered.clear()
            matches = b is not None and b.get("probe") == i and h.get("ack") == current
            reply = {}
            if delta and (first or changed):
                reply["delta"] = 1
                reply["known"] = {k: images[k][0] for k in allowed if k in images}
            if not matches and (changed or not delta):
                reply.update(
                    rev=current,
                    id=i,
                    restart=p["restart"],
                    iface=p["iface"],
                    settings=settings(),
                    channels=channels(i),
                )
            first = False
            if matches:
                if "active" in b or not delta:
                    h["active"] = (
                        b.get("active") if b.get("active") in allowed else None
                    )
                for m in b.get("metrics", []):
                    k = m["id"]
                    if k not in allowed:
                        continue
                    if delta and k in live:
                        m = {**live[k], **m}
                    if "jpeg" in m:
                        raw = base64.b64decode(m.pop("jpeg"), validate=True)
                        if raw.startswith(b"\xff\xd8") and len(raw) <= 1500000:
                            images[k] = (m["shot"], raw)
                    if m.get("status") not in {
                        "UNKNOWN",
                        "ONLINE",
                        "OFFLINE",
                        "WARNING",
                    }:
                        raise ValueError()
                    if not isinstance(m.get("rate"), (int, float)) or not math.isfinite(
                        m["rate"]
                    ):
                        raise ValueError()
                    if m.get("shot") is not None and not isinstance(
                        m["shot"], (int, float)
                    ):
                        raise ValueError()
                    if k in pending and m.get("completed") == pending[k]:
                        del pending[k]
                        delivered.pop(k, None)
                    live[k] = dict(
                        next_poll=m.get("next_poll"),
                        status=m["status"],
                        rate=m["rate"],
                        shot=m.get("shot"),
                        time=m.get("time"),
                        status_time=m.get("status_time", m.get("time")),
                        rate_time=m.get("rate_time", m.get("time")),
                        error=str(m.get("error", ""))[:300],
                    )
            if delta or matches:
                requests = {
                    k: v
                    for k, v in pending.items()
                    if k in allowed and delivered.get(k) != v
                }
                if not delta:
                    reply.update(ok=True, requests=requests)
                elif requests:
                    reply["requests"] = requests
                    delivered.update(requests)
            if reply:
                await ws.send_json(reply)
    except (WebSocketDisconnect, TimeoutError, ValueError, KeyError, RuntimeError):
        pass
    finally:
        if incoming:
            incoming.cancel()
            await asyncio.gather(incoming, return_exceptions=True)
        if signals.get(i) is event:
            signals.pop(i, None)
        if connections.get(i) is ws:
            connections.pop(i)
            h["last"] = 0
            h["active"] = None
            try:
                await ws.close()
            except (RuntimeError, WebSocketDisconnect):
                pass


def snapshot():
    now = time.time()
    probes = {}
    for row in q(
        "select id,name,site,iface,revision,token is null revoked from probes"
    ):
        i = row["id"]
        h = health.get(i, {})
        probes[i] = dict(**row, **h, online=fresh(h))
    links = dict(q("select channel,slug from channel_links"))
    out = []
    for c in channels():
        p = probes[c["probe"]]
        k = c["id"]
        m = live.get(k, {})
        status = m.get("status", "UNKNOWN")
        reporting = c["enabled"] and p["online"] and p.get("ack") == p["revision"]
        if not c["enabled"]:
            status = "DISABLED"
        elif not reporting:
            status = "UNKNOWN"
        shot = m.get("shot")
        if not reporting or images.get(k, (None,))[0] != shot:
            shot = None
        c.update(
            slug=links.get(k, k),
            status=status,
            last_frame=images.get(k, (None,))[0],
            measured=m.get("time"),
            status_time=m.get("status_time"),
            rate_time=m.get("rate_time"),
            next_poll=m.get("next_poll") if reporting else None,
            queued=k in pending,
            active=reporting and p.get("active") == k,
            shot=shot,
            rate=m.get("rate", 0) if reporting else 0,
            error=m.get("error", ""),
        )
        out.append(c)
    return dict(
        now=now, probes=list(probes.values()), channels=out, settings=settings()
    )


@app.websocket("/wall")
async def wall(ws: WebSocket):
    if ws.headers.get("origin") != "https://" + ws.headers.get("host"):
        return await ws.close()
    await ws.accept()
    try:
        while True:
            _, role = identity(ws)
            payload = snapshot()
            if role == "Administrator":
                payload["updates"] = update_state()
            await ws.send_json(payload)
            await asyncio.sleep(1)
    except HTTPException:
        await ws.close(4003)
    except (WebSocketDisconnect, RuntimeError, OSError):
        pass


@app.get("/ui.js")
async def javascript():
    return FileResponse("web/ui.js", media_type="text/javascript")


@app.get("/api/export")
async def export(a=Depends(auth)):
    import csv, io

    stream = io.StringIO()
    fields = list(Channel.model_fields)[1:]
    writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    for c in channels():
        for k in ("name", "iface"):
            if c[k].startswith(("=", "+", "-", "@", "\t", "\r", "\n")):
                c[k] = "'" + c[k]
        writer.writerow(c)
    return Response(
        "\ufeff" + stream.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=channels.csv"},
    )


class Import(BaseModel):
    probe: str
    text: str = Field(max_length=4000000)


def xspf_tracks(text):
    import xml.etree.ElementTree as ET

    # No DTDs or entity declarations are needed for a playlist.
    if "<!DOCTYPE" in text or "\x00" in text:
        raise HTTPException(422, "Недопустимый XML или DTD в плейлисте")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise HTTPException(422, f"Ошибка XML в строке {exc.position[0]}") from exc
    if root.tag not in ("playlist", "{http://xspf.org/ns/0/}playlist"):
        raise HTTPException(422, "Ожидается плейлист XSPF")
    tracks = root.findall("./{*}trackList/{*}track")
    if not tracks:
        raise HTTPException(422, "В XSPF нет каналов")
    for track in tracks:
        title = track.findtext("{*}title", "").strip()
        locations = (
            node.text.strip() for node in track.findall("{*}location") if node.text
        )
        location = next(
            (url for url in locations if url.lower().startswith(("udp://", "rtp://"))),
            None,
        )
        if not location:
            raise ValueError()
        yield title, location


def m3u_tracks(text):
    name = ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXTINF"):
            name = line.partition(",")[2].strip()
        if not line or line.startswith("#"):
            continue
        yield name, line
        name = ""


@app.post("/api/import", dependencies=[Depends(admin)])
async def bulk(b: Import):
    return await save(parse_import(b))


def parse_import(b: Import):
    import csv, io
    from urllib.parse import urlsplit

    text = b.text.lstrip("\ufeff").strip()
    entries = []
    try:
        if text.startswith(("<", "#", "udp://", "rtp://")):
            if not b.probe:
                raise HTTPException(422, "Выберите пробник для импорта плейлиста")
            tracks = xspf_tracks(text) if text.startswith("<") else m3u_tracks(text)
            for name, line in tracks:
                u = urlsplit(line)
                entries.append(
                    Channel(
                        name=name or line,
                        probe=b.probe,
                        ip=u.hostname,
                        port=u.port,
                        protocol=u.scheme,
                        source=u.username or None,
                    )
                )
        else:
            delimiter = ";" if ";" in text.splitlines()[0] else ","
            for row in csv.DictReader(io.StringIO(text), delimiter=delimiter):
                values = {k.strip().lower(): v.strip() for k, v in row.items() if v}
                values.pop("id", None)
                if b.probe:
                    values["probe"] = b.probe
                entries.append(Channel(**values))
        if not entries:
            raise ValueError()
    except (AttributeError, IndexError, ValueError, TypeError, csv.Error):
        raise HTTPException(
            422, "Проверьте запись №" + str(len(entries) + 1) + " и выбор пробника"
        )
    return entries


class PlaylistLink(BaseModel):
    url: str = Field(min_length=1, max_length=8192)


@app.post("/api/playlists/{i}/preview", dependencies=[Depends(admin)])
async def preview_playlist(i: str, b: PlaylistLink):
    from .playlist_url import fetch

    getprobe(i)
    try:
        text = await asyncio.wait_for(asyncio.to_thread(fetch, b.url.strip()), 30)
    except TimeoutError:
        raise HTTPException(504, "Истекло время загрузки плейлиста")
    return parse_import(Import(probe=i, text=text))


class PlaylistApply(BaseModel):
    entries: list[Channel] = Field(min_length=1)
    replace_revision: int | None = None


@app.post("/api/playlists/{i}", dependencies=[Depends(admin)])
async def apply_playlist(i: str, b: PlaylistApply):
    getprobe(i)
    for channel in b.entries:
        channel.id = ""
        channel.probe = i
    return store_channels(
        b.entries, i if b.replace_revision is not None else None, b.replace_revision
    )


@app.delete("/api/playlists/{i}", dependencies=[Depends(admin)])
async def clear_playlist(i: str, revision: int):
    with db:
        removed = erase_playlist(i, revision)
        q("update probes set revision=revision+1 where id=?", (i,))
    invalidate(removed)
    signal(i)
    return {"deleted": len(removed)}


if __name__ == "__main__":
    if sys.argv[1:] == ["local"]:
        result = asyncio.run(addprobe(Probe(name="PROBE-01", site="Lab")))
        print(result["token"])
        sys.exit()
    if sys.argv[1:] == ["admin"]:
        import getpass

        p = (
            getpass.getpass("New admin password (1-256): ")
            if sys.stdin.isatty()
            else sys.stdin.readline().strip()
        )
        if not 1 <= len(p) <= 256:
            sys.exit("1–256 characters")
        user("admin", p, "Administrator")
        sys.exit()
    if not (data / "cert.pem").exists():
        host = os.environ.get("SERVER_HOST", "localhost")
        if not re.fullmatch("[a-zA-Z0-9.-]+", host):
            sys.exit("Invalid SERVER_HOST")
        alt = ("IP:" if re.fullmatch("[0-9.]+", host) else "DNS:") + host
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-nodes",
                "-newkey",
                "ec",
                "-pkeyopt",
                "ec_paramgen_curve:P-256",
                "-days",
                "365",
                "-subj",
                "/CN=" + host,
                "-addext",
                "subjectAltName=DNS:localhost,IP:127.0.0.1," + alt,
                "-out",
                "data/cert.pem",
                "-keyout",
                "data/key.pem",
            ],
            check=True,
        )
        (data / "cert.pem").chmod(0o644)
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8080,
        ssl_keyfile="data/key.pem",
        ssl_certfile="data/cert.pem",
        ws_max_size=32 * 1024**2,
        access_log=False,
    )
