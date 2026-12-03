"""The guard, in a process of its own: it can't be taken off again."""

import subprocess
import sys

CODE = """
import socket, threading
from heocr_proofreader import net
real = socket.getaddrinfo
socket.getaddrinfo = lambda host, port, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.7", port))]
net.install()
def refused(work):
    try: work()
    except net.Refused: return True
    except OSError: return False
    return False
def dial(address):
    with socket.socket() as s:
        s.settimeout(0.05); s.connect(address)
look = lambda: socket.getaddrinfo("example.org", 443)
assert refused(look) and refused(lambda: dial(("192.0.2.7", 443)))
with net.allowed("example.org"):
    look()
    assert not refused(lambda: dial(("192.0.2.7", 443)))            # tried, and nobody answers there
    assert refused(lambda: dial(("192.0.2.7", 80))) and refused(lambda: dial(("192.0.2.8", 443)))
    assert refused(lambda: socket.getaddrinfo("example.com", 443))
    other = []
    t = threading.Thread(target=lambda: other.append(refused(look))); t.start(); t.join()
    assert other == [True]                                         # the permission is this thread's
assert refused(look) and refused(lambda: dial(("192.0.2.7", 443)))
print("ok")
"""


def test_nothing_is_reached_without_permission():
    assert subprocess.run([sys.executable, "-c", CODE], capture_output=True, text=True, timeout=60).stdout.strip() == "ok"
