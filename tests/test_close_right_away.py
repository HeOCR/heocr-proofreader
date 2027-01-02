"""A book closed right after it was opened closes at once: no thread goes to sleep after the call to wake up."""

import threading

import pytest

from support import open_madeup


class JustMissed(threading.Event):
    """The book is closed just after a thread saw that it is open, and before the thread takes the lock."""

    def __init__(self):
        super().__init__()
        self.set()
        self.seen = False

    def is_set(self):
        if not self.seen:
            self.seen = True
            return False
        return super().is_set()


@pytest.mark.parametrize("work", ["_work", "_prepare_next_scan", "_donate"])
def test_a_thread_that_missed_the_call_to_close_ends(tmp_path, work):
    session = open_madeup(tmp_path, services=False)
    session.close()
    session._closing = JustMissed()
    thread = threading.Thread(target=getattr(session, work), args=([],) if work == "_work" else (), daemon=True)
    thread.start()
    thread.join(5)
    try:
        assert session._closing.seen and not thread.is_alive()
    finally:
        with session._wake:
            session._wake.notify_all()
