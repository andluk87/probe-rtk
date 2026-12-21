import time, struct
from collections import Counter


def crc(data):
    c = 0xFFFFFFFF
    for b in data:
        c ^= b << 24
        for _ in range(8):
            c = ((c << 1) ^ (0x04C11DB7 if c >> 31 else 0)) & 0xFFFFFFFF
    return c


def u(b):
    return int.from_bytes(b, "big")


class Analyzer:
    def __init__(self, c):
        self.c = c
        self.start = self.tick = time.monotonic()
        self.last = self.seq = None
        self.cc = {}
        self.psi = {}
        self.pat = {}
        self.services = {}
        self.tables = {}
        self.pcr = {}
        self.info = {}
        self.count = Counter()
        self.sizes = Counter()
        self.gaps = []

    def section(self, p, s, t):
        if len(s) < 8:
            return
        tid = s[0]
        name = {
            0: "PAT",
            1: "CAT",
            2: "PMT",
            64: "NIT",
            66: "SDT",
            74: "BAT",
            78: "EIT",
            112: "TDT",
            115: "TOT",
        }.get(tid)
        if not name:
            return
        if tid != 112 and crc(s):
            self.count["CRC_error"] += 1
            return
        sid = u(s[3:5])
        key = f"PMT:{p}" if tid == 2 else name
        v = (s[5] >> 1) & 31
        if tid not in (112, 115) and key in self.tables and self.tables[key][0] != v:
            self.count["version_changes"] += 1
        self.tables[key] = (v, t)
        if tid == 0 and p == 0:
            self.info["ts_id"] = sid
            if s[6] == 0:
                self.pat = {}
            for i in range(8, len(s) - 7, 4):
                if u(s[i : i + 2]):
                    self.pat[u(s[i + 2 : i + 4]) & 8191] = u(s[i : i + 2])
            if s[6] == s[7]:
                self.services = {
                    k: x for k, x in self.services.items() if k in self.pat.values()
                }
        if tid == 64:
            self.info["network_id"] = sid
        if tid == 66:
            self.info["original_network_id"] = u(s[8:10])
        if tid == 2 and len(s) >= 16:
            i = 12 + (u(s[10:12]) & 4095)
            es = {}
            while i + 5 <= len(s) - 4:
                es[u(s[i + 1 : i + 3]) & 8191] = s[i]
                i += 5 + (u(s[i + 3 : i + 5]) & 4095)
            self.services[sid] = dict(pcr_pid=u(s[8:10]) & 8191, types=es)

    def packet(self, b, src, t):
        n = self.count
        n["ip_bytes"] += len(b) + 28
        n["datagrams"] += 1
        if self.last != None:
            self.gaps.append((t - self.last) * 1000)
        self.last = t
        self.info.update(source=src, size=len(b))
        if self.c["protocol"] == "rtp":
            if len(b) < 12 or b[0] >> 6 != 2:
                n["bad_rtp"] += 1
                return b""
            seq, stamp, ssrc = struct.unpack_from("!HII", b, 2)
            i = 12 + 4 * (b[0] & 15)
            if b[0] & 16:
                i += 4 + 4 * u(b[i + 2 : i + 4])
            end = len(b) - (b[-1] if b[0] & 32 else 0)
            if i >= end:
                n["bad_rtp"] += 1
                return b""
            if self.info.get("ssrc") != ssrc:
                self.seq = None
            d = 1 if self.seq == None else (seq - self.seq) & 65535
            if d == 0:
                n["duplicate"] += 1
            elif d >= 32768:
                n["reordered"] += 1
            else:
                n["loss"] += d - 1
                self.seq = seq
            self.info.update(sequence=seq, timestamp=stamp, ssrc=ssrc)
            b = b[i:end]
        size = 204 if len(b) % 204 == 0 and len(b) % 188 else 188
        if not b or len(b) % size:
            n["TS_sync_loss"] += 1
        for j in range(0, len(b) - size + 1, size):
            a = b[j : j + 188]
            if a[0] != 71:
                n["Sync_byte_error"] += 1
                continue
            p = u(a[1:3]) & 8191
            n["packets"] += 1
            self.sizes[p] += size
            if a[1] & 128:
                n["Transport_error"] += 1
                continue
            if a[3] & 192:
                n["scrambled"] += 1
            i = 4
            if a[3] & 32:
                i = 5 + a[4]
                if a[4] and a[5] & 128:
                    self.cc.pop(p, None)
                    self.pcr.pop(p, None)
                if a[4] >= 7 and a[5] & 16:
                    x = (u(a[6:11]) >> 7) * 300 + (u(a[10:12]) & 511)
                    if p in self.pcr:
                        ms = (x - self.pcr[p]) % ((1 << 33) * 300) / 27000
                        self.info["pcr_ms"] = round(ms, 4)
                        if ms > self.c.get("pcr", 40):
                            n["PCR_repetition_error"] += 1
                    self.pcr[p] = x
            if not a[3] & 16 or p == 8191:
                continue
            cc = a[3] & 15
            if p in self.cc and cc != (self.cc[p] + 1) % 16:
                n["cc"] += 1
                self.psi.pop(p, None)
            self.cc[p] = cc
            if i >= 188 or (p not in (0, 1, 16, 17, 18, 20) and p not in self.pat):
                continue
            data = a[i:]
            if a[1] & 64:
                k = data[0] + 1
                if p in self.psi and k > 1:
                    self.section(p, self.psi[p] + data[1:k], t)
                self.psi[p] = data[k:]
            elif p in self.psi:
                self.psi[p] += data
            while len(self.psi.get(p, b"")) >= 3:
                s = self.psi[p]
                if s[0] == 255:
                    self.psi.pop(p)
                    break
                length = 3 + (u(s[1:3]) & 4095)
                if len(s) < length:
                    break
                self.section(p, s[:length], t)
                self.psi[p] = s[length:]
        return b

    def report(self, t):
        c = self.c
        n = self.count
        n.setdefault("cc", 0)
        dt = max(0.001, t - self.tick)
        rates = {k: round(v * 8 / dt / 1e6, 5) for k, v in self.sizes.items()}
        mb = round(sum(rates.values()), 4)
        age = t - (self.last if self.last != None else self.start)
        flags = []
        if age >= c.get("timeout", 3):
            flags.append("No Signal")
        if n["packets"]:
            for key in ["PAT"] + ["PMT:" + str(p) for p in self.pat]:
                if t - self.tables.get(key, (0, self.start))[1] > c.get("psi", 0.5):
                    flags.append(key + "_timeout")
        flags.extend(
            k
            for k in ("cc", "loss", "Sync_byte_error", "TS_sync_loss", "bad_rtp")
            if n[k]
        )
        status = "Critical" if flags else "OK" if n["packets"] else "Unknown"
        if mb and (mb < c.get("min", 0) or mb > c.get("max", 100000)):
            flags.append("Bitrate")
        flags.extend(
            k
            for k in (
                "Transport_error",
                "CRC_error",
                "PCR_repetition_error",
                "version_changes",
            )
            if n[k]
        )
        if flags and status != "Critical":
            status = "Warning"
        g = self.gaps
        r = dict(
            id=c["id"],
            time=time.time(),
            status="Maintenance" if c.get("maintenance") else status,
            errors=flags,
            mbps=mb,
            ip_mbps=round(n["ip_bytes"] * 8 / dt / 1e6, 4),
            pps=round(n["datagrams"] / dt),
            silence=round(age, 3),
            iat_ms=[min(g), sum(g) / len(g), max(g)] if g else [],
            jitter_ms=sum(abs(x - y) for x, y in zip(g, g[1:])) / max(1, len(g) - 1),
            pids=rates,
            null_mbps=rates.get(8191, 0),
            services={
                k: dict(v, mbps=sum(rates.get(p, 0) for p in v["types"]))
                for k, v in self.services.items()
            },
            tables={k: v[0] for k, v in self.tables.items()},
            **self.info,
            **n,
        )
        self.tick = t
        self.count = Counter()
        self.sizes.clear()
        self.gaps = []
        return r
