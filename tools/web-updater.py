"""Host-side updater. SSH destinations come exclusively from the local inventory."""

import fcntl
import json
import os
from pathlib import Path
import runpy
import sqlite3
import subprocess
import sys
import tempfile
import time
import threading
import web_install
from joblog import Journal, stream

ROOT = Path(__file__).resolve().parents[1]
cli = runpy.run_path(str(ROOT / "tools/update-probe.py"))


def inventory():
    try:
        hosts = cli["targets"]()
        for pair in hosts:
            cli["validate"](*pair)
        return {" ".join(pair): pair for pair in hosts}
    except (OSError, ValueError, SystemExit) as exc:
        print("Ошибка списка SSH:", exc, flush=True)
        return {}


def prepare(log):
    def git(*args):
        return subprocess.check_output(
            ["git", *args],
            cwd=ROOT,
            timeout=90,
            env=dict(os.environ, GIT_TERMINAL_PROMPT="0"),
        )

    stream(
        [
            "git",
            "-C",
            str(ROOT),
            "fetch",
            "origin",
            "refs/heads/main:refs/remotes/origin/main",
        ],
        log,
        timeout=90,
        env=dict(os.environ, GIT_TERMINAL_PROMPT="0"),
    ).check_returncode()
    ref = git("rev-parse", "origin/main").decode().strip()
    names = {p.name for p in (ROOT / "probe").glob("*.py")}
    incoming = {
        n
        for n in git("ls-tree", "--name-only", ref + ":probe").decode().splitlines()
        if n.endswith(".py")
    }
    if (
        not names
        or names != incoming
        or git(
            "diff", "--name-only", "HEAD", ref, "--", "probe/Dockerfile", "probe/wheels"
        )
    ):
        raise ValueError("Изменились зависимости или модули. Пересоберите образ")
    return ref[:9], {n: git("show", ref + ":probe/" + n) for n in names}


def deploy(pair, token, files, log):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "probe").mkdir()
        (base / "tools").mkdir()
        for name, content in files.items():
            (base / "probe" / name).write_bytes(content)
        for name in ("update-probe.py", "probe_remote.py"):
            (base / "tools" / name).write_bytes((ROOT / "tools" / name).read_bytes())
        proc = stream(
            [
                sys.executable,
                str(base / "tools/update-probe.py"),
                pair[0],
                "--container",
                pair[1],
            ],
            log,
            env=dict(
                os.environ,
                IPTV_EXPECTED_TOKEN_HASH=token,
                IPTV_SSH_DIR=str(ROOT / "state/ssh"),
            ),
            timeout=180,
        )
        out = proc.stdout
        if proc.returncode:
            for marker, msg in [
                ("Токен пробника", "Проверьте привязку SSH и токен"),
                ("Permission denied", "Нет доступа по SSH или к Docker"),
                ("Host key verification", "Проверьте ключ хоста SSH"),
                ("восстановления: True", "Выполнен откат"),
                ("Возвращаю", "Проверьте результат отката"),
            ]:
                if marker in out:
                    return "error", msg
            return "error", "Проверьте SSH, Docker и журнал службы"
        return (
            ("done", "Обновлён")
            if "Изменены файлы:" in out
            else ("same", "Без изменений")
        )


def heartbeat():
    db = sqlite3.connect(ROOT / "server/data/monitor.db", isolation_level=None)
    while True:
        try:
            db.execute(
                "insert or replace into updater values(1,?,?)",
                (time.time(), json.dumps(list(inventory()))),
            )
        except sqlite3.Error as exc:
            print(exc, flush=True)
        time.sleep(4)


def main():
    os.umask(0o077)
    lock = open(ROOT / "server/data/updater.lock", "a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    db = sqlite3.connect(ROOT / "server/data/monitor.db", isolation_level=None)
    q = db.execute
    q(
        "update deployments set phase='error', message='Служба была остановлена' where phase='running'"
    )
    q(
        "update installations set phase='error', message='Установка прервана перезапуском службы' where phase='running'"
    )
    threading.Thread(target=web_install.serve, daemon=True).start()
    threading.Thread(target=heartbeat, daemon=True).start()
    batch = None
    while True:
        targets = inventory()
        row = q(
            "select probe,target,batch,token from deployments join probes on id=probe where phase='queued' order by updated limit 1"
        ).fetchone()
        if not row:
            batch = None
            time.sleep(3)
            continue
        key, target, group, token = row
        if not q(
            "update deployments set phase='running',message='Проверка версии',updated=? where probe=? and phase='queued'",
            (time.time(), key),
        ).rowcount:
            continue
        log = Journal("update", key, token)
        log("Начало обновления · " + target)
        try:
            if not token or target not in targets:
                raise ValueError("Проверьте токен и список SSH")
            if group != batch:
                log("Получение версии из GitHub main")
                version, files = prepare(log)
                batch = group
            q(
                "update deployments set message=? where probe=?",
                ("Проверка и установка " + version, key),
            )
            log("Версия " + version + " · сравнение модулей по SSH")
            phase, message = deploy(targets[target], token, files, log)
            message += " · " + version
        except ValueError as exc:
            phase, message = "error", str(exc)[:120]
        except (OSError, subprocess.SubprocessError) as exc:
            print(exc, flush=True)
            phase, message = "error", "Ошибка Git или превышено время ожидания"
            if group != batch:
                for (other,) in q(
                    "select probe from deployments where batch=? and phase='queued'",
                    (group,),
                ).fetchall():
                    Journal("update", other)(message)
                q(
                    "update deployments set phase='error',message=?,updated=? where batch=? and phase='queued'",
                    (message, time.time(), group),
                )
        log(message)
        q(
            "update deployments set phase=?,message=?,updated=? where probe=?",
            (phase, message, time.time(), key),
        )


if __name__ == "__main__":
    main()
