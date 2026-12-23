"""One interactive provisioning job at a time, with no persistent passwords."""

import hashlib
from joblog import Journal, stream
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import subprocess as sp
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "server/data"
STATE = ROOT / "state"
IMAGE = "iptv-monitor-probe:latest"
NAME = "iptv-monitor-probe"
DIR = "/opt/iptv-monitor/probe"


def run(*cmd, data=None, timeout=120):
    return (
        sp.run(
            cmd,
            input=data or b"",
            stdout=sp.PIPE,
            stderr=sp.DEVNULL,
            check=True,
            timeout=timeout,
        )
        .stdout.decode()
        .strip()
    )


def send_image(ssh, progress):
    with tempfile.TemporaryFile() as archive:
        with sp.Popen(["docker", "save", IMAGE], stdout=sp.PIPE) as source:
            sp.run(["gzip", "-1"], stdin=source.stdout, stdout=archive, check=True)
            if source.wait():
                raise RuntimeError("Не удалось сохранить образ")
        size = archive.tell()
        archive.seek(0)
        with sp.Popen(
            [*ssh, "set -e; gzip -dc | docker load"],
            stdin=sp.PIPE,
            stdout=sp.DEVNULL,
            stderr=sp.DEVNULL,
        ) as target:
            last = -1
            while True:
                block = archive.read(256 * 1024)
                if not block:
                    break
                target.stdin.write(block)
                pct = archive.tell() * 100 // size
                if pct != last:
                    progress(50 + pct * 30 // 100, f"Передача образа · {pct}%")
                    last = pct
            target.stdin.close()
            if target.wait():
                raise RuntimeError("Не удалось загрузить образ в Docker")


def provision(db, ip, password, progress, log, previous):
    def execute(*args, data=None, timeout=120):
        stream(args, log, data=data, timeout=timeout).check_returncode()

    host = "root@" + ip
    target = host + " " + NAME
    center = os.environ.get("SERVER_HOST", "")
    port = os.environ.get("PORT", "8080")
    if (
        not re.fullmatch(r"[a-zA-Z0-9.-]+", center)
        or center in ("localhost", "127.0.0.1", "0.0.0.0")
        or not re.fullmatch("[0-9]{1,5}", port)
    ):
        raise RuntimeError(
            "Проверьте SERVER_HOST и PORT в server/.env и перезапустите службу"
        )
    url = f"https://{center}:{port}"
    cert = (DATA / "cert.pem").read_bytes()
    keys = STATE / "ssh"
    keys.mkdir(mode=0o700, parents=True, exist_ok=True)
    key = keys / ip
    if not key.exists():
        run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key))
    pub = run("ssh-keygen", "-y", "-f", str(key)).split()
    if pub[0] != "ssh-ed25519" or not re.fullmatch("[A-Za-z0-9+/=]+", pub[1]):
        raise RuntimeError("Ошибка ключа SSH")
    pub = "restrict ssh-ed25519 " + pub[1] + " iptv-monitor"
    known = f"-oUserKnownHostsFile={keys}/known_hosts ~/.ssh/known_hosts"
    opts = [
        "ssh",
        "-T",
        "-oConnectTimeout=12",
        "-oServerAliveInterval=20",
        "-oServerAliveCountMax=3",
        known,
    ]
    progress(5, "Подключение SSH и проверка пароля")
    # Use stdin exclusively for sshpass. Only the public key goes into the remote command.
    auth = [
        "sshpass",
        "-d",
        "0",
        *opts,
        "-n",
        "-oStrictHostKeyChecking=accept-new",
        "-oPreferredAuthentications=password,keyboard-interactive",
        "-oNumberOfPasswordPrompts=1",
        host,
    ]
    check = """set -eu
test "$(id -u)" = 0
test ! -e /opt/iptv-monitor/server
test ! -e /opt/iptv-monitor/probe/data/token.txt
. /etc/os-release
test "$ID" = debian
test "${VERSION_ID%%.*}" -ge 10
umask 077
mkdir -p "$HOME/.ssh"
touch "$HOME/.ssh/authorized_keys"
grep -Fqx 'KEY' "$HOME/.ssh/authorized_keys" || printf '%s\\n' 'KEY' >> "$HOME/.ssh/authorized_keys"
""".replace("KEY", pub)
    if previous:
        check = check.replace("test ! -e /opt/iptv-monitor/probe/data/token.txt", "")
    try:
        # Never capture output during password authentication.
        run(*auth, check, data=(password + "\n").encode())
    except sp.CalledProcessError as e:
        if e.returncode == 5:
            raise RuntimeError("SSH отклонил пароль root")
        if e.returncode in (6, 7):
            raise RuntimeError("Проверьте ключ хоста SSH")
        if e.returncode == 1:
            raise RuntimeError(
                "Проверьте Debian 10+ и отсутствие существующей установки"
            )
        raise RuntimeError("Проверьте IP, пароль root, доступ SSH и ключ хоста")
    del password
    ssh = [
        *opts,
        "-oBatchMode=yes",
        "-oStrictHostKeyChecking=yes",
        "-oIdentitiesOnly=yes",
        "-i",
        str(key),
        host,
    ]
    progress(12, "Проверка входа по ключу и архитектуры")
    machine = run(*ssh, "uname -m")
    if machine not in ("x86_64", "aarch64") or machine != os.uname().machine:
        raise RuntimeError("Архитектуры центра и пробника различаются")
    reuse = False
    exists = False
    if previous:
        progress(20, "Проверка предыдущей установки и принадлежности контейнера")
        uid, expected = previous
        if not expected:
            raise RuntimeError("Токен отозван. Проверьте запись пробника")
        state = run(
            *ssh,
            f"""set -eu
cd {DIR}
docker info >/dev/null
if test -f data/token.txt; then
  tr -d '\\r\\n' < data/token.txt | sha256sum | cut -d' ' -f1
else
  echo absent
fi
if docker container inspect {NAME} >/dev/null 2>&1; then
  docker inspect -f 'mount={{{{range .Mounts}}}}{{{{if eq .Destination "/app/data"}}}}{{{{.Source}}}}{{{{end}}}}{{{{end}}}}' {NAME}
fi""",
        ).splitlines()
        if (
            not state
            or state[0] not in ("absent", expected)
            or (len(state) > 1 and state != [expected, "mount=" + DIR + "/data"])
        ):
            raise RuntimeError(
                "Токен или каталог контейнера не совпадает. Установка остановлена"
            )
        reuse = state[0] == expected
        exists = len(state) > 1
        log("Повторная установка с сохранением записи пробника")
    else:
        progress(20, "Подготовка Debian и установка пакетов")
        execute(
            *ssh,
            "sh -s -- " + machine,
            data=(ROOT / "tools/prepare-probe.sh").read_bytes(),
            timeout=1800,
        )
    progress(32, "Проверка сертификата и связи с центром")
    execute(
        *ssh,
        f"umask 077; cat > {DIR}/data/cert.pem && curl -fsS --max-time 20 --cacert {DIR}/data/cert.pem -o /dev/null {url}/",
        data=cert,
    )
    if not exists:
        progress(40, "Сборка образа на центре")
        execute("docker", "build", "-t", IMAGE, str(ROOT / "probe"), timeout=1800)
        image = run("docker", "image", "inspect", "-f", "{{.Id}}", IMAGE)
        if not re.fullmatch("sha256:[a-f0-9]{64}", image):
            raise RuntimeError("Не удалось определить ID образа")
        progress(50, "Проверка наличия образа на площадке")
        if run(*ssh, f"docker image inspect {image} >/dev/null 2>&1 || echo missing"):
            progress(50, "Сжатие образа на центре")
            send_image(ssh, progress)
        progress(82, "Проверка запуска контейнера")
        execute(
            *ssh,
            f"""docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges:true {image} python -c 'import agent, threading; threading.Thread().start()'""",
        )
    progress(88, "Регистрация и настройка токена")
    token = None if reuse else secrets.token_urlsafe(32)
    if token:
        log.secrets.append(token)
    if not previous:
        uid = secrets.token_hex(12)
    with db:
        if not previous:
            db.execute(
                "insert into probes values(?,?,?,?,?,1,0)",
                (
                    uid,
                    "Пробник " + ip,
                    ip,
                    "",
                    hashlib.sha256(token.encode()).hexdigest(),
                ),
            )
            db.execute(
                "insert into deployments values(?,?,'running','Установка',?,'')",
                (uid, target, time.time()),
            )
            db.execute("insert or replace into install_links values(?,?)", (ip, uid))
        elif token:
            db.execute(
                "update probes set token=? where id=?",
                (hashlib.sha256(token.encode()).hexdigest(), uid),
            )
    try:
        progress(93, "Запуск и подтверждение связи с центром")
        if exists:
            start = f"docker restart {NAME}"
        else:
            start = f"docker run -d --name {NAME} --restart unless-stopped --network host --cap-drop ALL --security-opt no-new-privileges:true -v {DIR}/data:/app/data -e PROBE_TOKEN_FILE=/app/data/token.txt -e SERVER_URL={url} {image}"
        write = "set -C; cat > data/token.txt; set +C" if token else ""
        execute(
            *ssh,
            f"""set -eu
cd {DIR}
umask 077
{write}
{start}
since=$(docker inspect -f '{{{{.State.StartedAt}}}}' {NAME})
for i in $(seq 1 40); do
  if docker logs --since "$since" {NAME} 2>&1 | grep -q '^Connected$'; then echo Connected; exit 0; fi
  sleep 1
done
docker logs --since "$since" --tail 12 {NAME} 2>&1
exit 1""",
            data=(token + "\n").encode() if token else None,
        )
        progress(98, "Добавление в список обновлений")
        run(sys.executable, str(ROOT / "tools/update-probe.py"), "--add", host)
    except Exception:
        with db:
            db.execute(
                "update deployments set phase='error', message='Проверьте контейнер и связь с центром' where probe=?",
                (uid,),
            )
        raise
    with db:
        db.execute(
            "update deployments set phase='done',message='Установлен',updated=? where probe=?",
            (time.time(), uid),
        )
    progress(100, "Пробник подключён")


def handle(client, lock):
    with client, sqlite3.connect(DATA / "monitor.db") as db:
        client.settimeout(5)
        request = json.loads(client.makefile("rb").readline(8192))
        if request == {"ping": True}:
            client.sendall(b"ready")
            return
        ip = str(ipaddress.IPv4Address(request["ip"]))
        password = request.pop("password")
        if not password or any(c in password for c in "\n\r\0"):
            client.sendall(b"invalid")
            return
        if not lock.acquire(False):
            client.sendall(b"busy")
            return
        try:
            log = Journal("install", ip, password)
            target = "root@" + ip + " " + NAME
            prev = db.execute(
                "select probe,token,d.phase,d.message,d.batch from deployments d join probes on id=probe where target=?",
                (target,),
            ).fetchone()
            retry = request.get("retry") is True
            if prev:
                linked = db.execute(
                    "select 1 from install_links where ip=? and probe=?", (ip, prev[0])
                ).fetchone()
                failed = db.execute(
                    "select 1 from installations where ip=? and phase='error'", (ip,)
                ).fetchone()
                legacy = not prev[4] and prev[3] in (
                    "Проверьте контейнер и связь с центром",
                    "Служба была остановлена",
                )
                if not (retry and failed and prev[2] == "error" and (linked or legacy)):
                    client.sendall(b"exists")
                    return
                with db:
                    db.execute(
                        "insert or replace into install_links values(?,?)",
                        (ip, prev[0]),
                    )
                    db.execute(
                        "update deployments set phase='running',message='Установка' where probe=?",
                        (prev[0],),
                    )
                prev = prev[:2]

            def progress(percent, message, phase="running"):
                log(f"{percent}% · {message}")
                with db:
                    db.execute(
                        "insert or replace into installations values(?,?,?,?,?)",
                        (
                            ip,
                            percent,
                            message,
                            "done" if percent == 100 else phase,
                            time.time(),
                        ),
                    )

            progress(1, "Повтор установки" if retry else "Подготовка SSH")
            try:
                client.sendall(b"ok")
                provision(db, ip, password, progress, log, prev)
            except Exception as exc:
                row = db.execute(
                    "select percent,message from installations where ip=?", (ip,)
                ).fetchone()
                message = (
                    str(exc)
                    if isinstance(exc, RuntimeError)
                    else "Ошибка на этапе «" + row[1] + "»"
                )
                if isinstance(exc, FileNotFoundError) and exc.filename == "sshpass":
                    message = "Установите sshpass на центральном сервере"
                if prev:
                    with db:
                        db.execute(
                            "update deployments set phase='error',message=?,updated=? where probe=?",
                            (message, time.time(), prev[0]),
                        )
                progress(row[0], message, "error")
        finally:
            lock.release()


def serve():
    path = DATA / "install.sock"
    if path.exists():
        if not path.is_socket():
            raise RuntimeError("Проверьте install.sock")
        path.unlink()
    lock = threading.Lock()
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(path))
        listener.listen(4)
        while True:
            client, _ = listener.accept()
            threading.Thread(target=handle, args=(client, lock), daemon=True).start()
