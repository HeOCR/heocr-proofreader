"""The app connects to nothing, except where the code says to which host, for as long as it says so.

``install()`` refuses every connection of this process but loopback. A part that has a reason to connect does it inside
``allowed(host)``; the permission is for this thread, these hosts and port 443 only:

    with net.allowed("generativelanguage.googleapis.com"):
        ...

So a library that tries to phone home fails loudly, and ``grep "net.allowed"`` finds every place the app can send something from.
"""

from __future__ import annotations

import socket
import threading
from contextlib import contextmanager
from typing import Iterator

_here = threading.local()


class Refused(OSError):
    pass


def _loopback(host: object) -> bool:
    return isinstance(host, str) and (host in ("localhost", "::1") or host.startswith("127."))


@contextmanager
def allowed(*hosts: str) -> Iterator[None]:
    """Let this thread connect to these hosts, over HTTPS, until the block ends."""
    before = getattr(_here, "hosts", frozenset()), getattr(_here, "addresses", set())
    _here.hosts, _here.addresses = before[0] | set(hosts), set(before[1])
    try:
        yield
    finally:
        _here.hosts, _here.addresses = before


def install() -> None:
    if getattr(socket, "_heocr_proofreader_guard", False):
        return
    connect, connect_ex, getaddrinfo = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo

    def check(sock, address) -> None:
        if sock.family not in (socket.AF_INET, socket.AF_INET6) or _loopback(address[0]):
            return
        if address[1] == 443 and address[0] in getattr(_here, "addresses", ()):
            return
        raise Refused(f"HeOCR Proofreader refused a connection to {address[0]}")

    def guarded_connect(self, address):
        check(self, address)
        return connect(self, address)

    def guarded_connect_ex(self, address):
        check(self, address)
        return connect_ex(self, address)

    def guarded_getaddrinfo(host, *args, **kwargs):
        name = host.decode("ascii", "replace") if isinstance(host, bytes) else host
        if name is None or _loopback(name):
            return getaddrinfo(host, *args, **kwargs)
        if name not in getattr(_here, "hosts", ()):
            raise Refused(f"HeOCR Proofreader refused to look up {name!r}")
        found = getaddrinfo(host, *args, **kwargs)
        _here.addresses |= {entry[4][0] for entry in found}
        return found

    socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo = guarded_connect, guarded_connect_ex, guarded_getaddrinfo
    socket._heocr_proofreader_guard = True
