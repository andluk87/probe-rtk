"""Bounded administrator logs. Never record argv, environment or stdin."""

from contextlib import contextmanager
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
        with sqlite3.connect(DB) as db:
            db.execute(
                "delete from joblog where kind=? and subject=? and stamp<?",
                (kind, key, time.time() - 30 * 86400),
            )
        db.close()

    def __call__(self, line):
        text = line.rstrip("\r\n")
        if not text:
            return
        for secret in self.secrets:
            if secret:
                text = text.replace(secret, "[скрыто]")
        text = re.sub(r"(?i)(https?://)[^/\s]+@", r"\1[скрыто]@", text)
        text = re.sub(
            r"(?i)(password|authorization|token|пароль)\s*[:=].*", r"\1=[скрыто]", text
        )
        text = re.sub(r"[A-Za-z0-9_+=-]{40,}", "[скрыто]", text)
        try:
            db = sqlite3.connect(DB)
            with db:
                db.execute(
                    "insert into joblog(kind,subject,stamp,line) values(?,?,?,?)",
                    (self.kind, self.key, time.time(), text),
                )
            db.close()
        except sqlite3.Error:
            print("Ошибка записи журнала", flush=True)


@contextmanager
def diagnostic_pipe(log):
    """Stream diagnostics separately from binary or machine-readable stdout."""
    r, w = os.pipe()

    def read():
        with os.fdopen(r, "rb") as source:
            for raw in source:
                log(raw.decode(errors="replace"))

    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    try:
        yield w
    finally:
        os.close(w)
        thread.join()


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
                line = raw.decode(errors="replace").rstrip("\r\n")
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
            reader.join()
    log(f"Код завершения: {code}")
    return subprocess.CompletedProcess(cmd, code, "\n".join(lines))
