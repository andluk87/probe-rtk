import asyncio, fcntl, ipaddress, socket, struct, time


def payload(b, protocol):
    if protocol == "udp":
        return b
    if len(b) < 12 or b[0] >> 6 != 2:
        return b""
    i = 12 + (b[0] & 15) * 4
    if b[0] & 16:
        if len(b) < i + 4:
            return b""
        i += 4 + 4 * int.from_bytes(b[i + 2 : i + 4], "big")
    end = len(b) - (b[-1] if b[0] & 32 else 0)
    return b[i:end]


def listen(ip, port, iface, source):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setblocking(False)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024**2)
        multi = ipaddress.ip_address(ip).is_multicast
        if multi:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if iface:
            addr = fcntl.ioctl(s, 0x8915, struct.pack("256s", iface.encode()[:15]))[
                20:24
            ]
            if not multi:
                s.setsockopt(
                    socket.SOL_SOCKET, socket.SO_BINDTODEVICE, iface.encode() + b"\0"
                )
        else:
            addr = bytes(4)
        s.bind((ip, port))
        if multi:
            s.setsockopt(socket.IPPROTO_IP, 49, 0)  # Linux IP_MULTICAST_ALL
            group = socket.inet_aton(ip) + addr
            if source:
                s.setsockopt(
                    socket.IPPROTO_IP, 39, group + socket.inet_aton(source)
                )  # IP_ADD_SOURCE_MEMBERSHIP
            else:
                s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, group)
        return s
    except Exception:
        s.close()
        raise


class Receiver:
    def __init__(self, key):
        self.key = key
        self.channels = []
        self.error = ""
        self.task = asyncio.create_task(self.run())

    async def run(self):
        loop = asyncio.get_running_loop()
        while True:
            try:
                with listen(*self.key) as sock:
                    self.error = ""
                    while True:
                        for _ in range(64):
                            b, src = await loop.sock_recvfrom(sock, 65535)
                            if not b or (self.key[3] and src[0] != self.key[3]):
                                continue
                            now = time.monotonic()
                            for c in self.channels:
                                c.ingest(b, now)
                        await asyncio.sleep(0)
            except OSError as e:
                self.error = str(e)
                await asyncio.sleep(2)
