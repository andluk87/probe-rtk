import asyncio, fcntl, ipaddress, socket, struct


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


async def sample(key, protocol, timeout, duration, mode="all"):
    """Wait for a source, then measure one bounded sample before leaving the group."""
    loop = asyncio.get_running_loop()
    with listen(*key) as sock:
        buf = bytearray()
        count = 0
        start = None
        deadline = loop.time() + timeout
        try:
            async with asyncio.timeout_at(deadline) as timer:
                while True:
                    b, src = await loop.sock_recvfrom(sock, 65535)
                    now = loop.time()
                    if now >= deadline:
                        break
                    if not b or (key[3] and src[0] != key[3]):
                        await asyncio.sleep(0)
                        continue
                    if mode == "status":
                        return 0, b""
                    if start is None:
                        start = now
                        deadline = start + duration
                        timer.reschedule(deadline)
                    count += len(b)
                    if mode != "rate" and len(buf) < 6 * 1024**2:
                        buf.extend(payload(b, protocol))
                    # A busy socket can stay readable without yielding.
                    await asyncio.sleep(0)
        except TimeoutError:
            pass
        if start is None:
            return 0, None
        return round(count * 8 / (loop.time() - start) / 1e6, 2), buf
