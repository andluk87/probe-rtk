"""Bounded HTTP downloads for administrator-supplied IPTV playlist links."""

import http.client
import ipaddress
import socket
import ssl
import time
from urllib.parse import urljoin, urlsplit, quote
from fastapi import HTTPException

LIMIT = 4_000_000
LAN = tuple(
    map(
        ipaddress.ip_network,
        ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"),
    )
)


def address(host, port):
    # IPTV servers frequently live on private networks. Pin the approved address
    # for the connection while retaining the original hostname for TLS and Host.
    for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
        ip = ipaddress.ip_address(info[4][0])
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if not ip.is_multicast and (ip.is_global or any(ip in net for net in LAN)):
            return str(ip)
    raise HTTPException(422, "Недопустимый адрес сервера плейлиста")


def fetch(url):
    deadline = time.monotonic() + 25
    try:
        for hop in range(5):
            u = urlsplit(url)
            if (
                u.scheme not in ("http", "https")
                or not u.hostname
                or u.username is not None
                or "%" in u.hostname
                or "\\" in u.netloc
            ):
                raise HTTPException(
                    422, "Укажите прямую ссылку HTTP или HTTPS без логина и пароля"
                )
            secure = u.scheme == "https"
            port = u.port if u.port is not None else (443 if secure else 80)
            if not port:
                raise ValueError()
            ip = address(u.hostname, port)
            if time.monotonic() >= deadline:
                raise TimeoutError()
            cls = http.client.HTTPSConnection if secure else http.client.HTTPConnection
            conn = cls(u.hostname, port, timeout=8)
            conn._create_connection = (
                lambda addr, timeout, source: socket.create_connection(
                    (ip, port), timeout, source
                )
            )
            try:
                path = quote(u.path or "/", safe="/%:@!$&'()*+,;=-._~")
                if u.query:
                    path += "?" + quote(u.query, safe="/?%:@!$&'()*+,;=-._~")
                conn.request("GET", path, headers={"User-Agent": "IPTV-Monitor/1.0"})
                with conn.getresponse() as r:
                    if r.status in (301, 302, 303, 307, 308) and r.getheader(
                        "Location"
                    ):
                        url = urljoin(url, r.getheader("Location"))
                        if secure and urlsplit(url).scheme != "https":
                            raise HTTPException(
                                422, "Перенаправление с HTTPS на HTTP запрещено"
                            )
                        continue
                    if r.status != 200:
                        raise HTTPException(
                            422, f"Сервер плейлиста вернул HTTP {r.status}"
                        )
                    body = bytearray()
                    while True:
                        if time.monotonic() > deadline:
                            raise TimeoutError()
                        block = r.read1(65536)
                        if not block:
                            break
                        body.extend(block)
                        if len(body) > LIMIT:
                            raise HTTPException(413, "Размер плейлиста превышает 4 МБ")
                    if r.length:
                        raise HTTPException(422, "Плейлист получен не полностью")
                    try:
                        return body.decode("utf-8-sig")
                    except UnicodeDecodeError:
                        return body.decode("cp1251")
            finally:
                conn.close()
        raise HTTPException(422, "Слишком много перенаправлений")
    except ssl.SSLError:
        raise HTTPException(422, "Не удалось проверить TLS сервера плейлиста")
    except TimeoutError:
        raise HTTPException(504, "Истекло время загрузки плейлиста")
    except (OSError, http.client.HTTPException, ValueError, UnicodeError):
        raise HTTPException(
            422, "Проверьте ссылку и доступ к ней с центрального сервера"
        )
