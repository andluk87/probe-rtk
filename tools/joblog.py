"""Bounded administrator logs. Never record argv, environment or stdin."""

import os
import re
import sqlite3
import subprocess
import threading
import time
from pathlib import Path

DB = Path(__file__).resolve().parents[1] / "server/data/monitor.db"


class Journal:
    def __init__(self, kind, key, *secrets):
        self.kind = kind
        self.key = key
        self.secrets = list(secrets)

    def __call__(self, line):
        text = line.strip()
        if not text:
            return
        for secret in self.secrets:
            if secret:
                text = text.replace(secret, "[скрыто]")
        text = re.sub(r"(?i)(https?://)[^/\s]+@", r"\1[скрыто]@", text)
        text = re.sub(
            r"(?i)(password|authorization|token|пароль)\s*[:=].*", r"\1=[скрыто]", text
        )
        text = re.sub(r"[A-Za-z0-9_+/=-]{40,}", "[скрыто]", text)
        try:
            db = sqlite3.connect(DB)
            with db:
                db.execute(
                    "insert into joblog(kind,subject,stamp,line) values(?,?,?,?)",
                    (self.kind, self.key, time.time(), text[:1000]),
                )
                db.execute(
                    "delete from joblog where kind=? and subject=? and seq <= (select seq from joblog where kind=? and subject=? order by seq desc limit 1 offset 500)",
                    (self.kind, self.key) * 2,
                )
            db.close()
        except sqlite3.Error:
            print("Ошибка записи журнала", flush=True)


def stream(cmd, log, *, data=None, timeout=120, env=None):
    """Read output concurrently with the timeout and optional stdin transfer."""
    lines = []
    with subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
        start_new_session=True,
    ) as process:

        def read():
            for raw in iter(process.stdout.readline, b""):
                line = raw.decode(errors="replace").strip()
                log(line)
                lines.append(line)
                if len(lines) > 200:
                    del lines[0]

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        try:
            if data is not None:
                try:
                    process.stdin.write(data)
                    process.stdin.close()
                except BrokenPipeError:
                    pass
            code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, 9)
            raise
        finally:
            reader.join(5)
    return subprocess.CompletedProcess(cmd, code, "\n".join(lines))
