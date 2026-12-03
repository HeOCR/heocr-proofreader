import threading

import pytest
from PIL import Image

from heocr_proofreader.parts import PageJob
from heocr_proofreader.services.keys import Memory
from heocr_proofreader.services.readers import CloudReader
from .test_gemini import server


def test_claude_page(server, tmp_path, caplog):
    key = "invented-secret-for-test"
    store = Memory()
    store.set("claude", key)
    scan = tmp_path / "page.jpg"
    Image.new("RGB", (30, 30)).save(scan)
    server.answers.append((200, {"content": [{"type": "text", "text": "מילה מומצאת"}], "stop_reason": "end_turn",
                                 "usage": {"input_tokens": 100, "output_tokens": 10}}))
    reader = CloudReader("claude", store, ("127.0.0.1", server.server_port, False))
    reading = reader.read(PageJob("p1", scan), threading.Event())
    assert reading.text == "מילה מומצאת" and reading.cost_usd == pytest.approx(0.0012)
    path, headers, body = server.calls[0]
    assert path == "/v1/messages" and headers["x-api-key"] == key
    assert body["messages"][0]["content"][0]["source"]["media_type"] == "image/jpeg"
    assert key not in repr(reading) and key not in caplog.text and key not in path


@pytest.mark.parametrize(("stop", "status", "reason"), [("refusal", "refused", "refused"), ("max_tokens", "failed", "bad_answer"),
                                                          ("model_context_window_exceeded", "failed", "bad_answer")])
def test_claude_stops(server, tmp_path, stop, status, reason):
    store = Memory()
    store.set("claude", "invented-secret-for-test")
    scan = tmp_path / "page.jpg"
    Image.new("RGB", (20, 20)).save(scan)
    server.answers.append((200, {"content": [{"type": "text", "text": "א"}], "stop_reason": stop}))
    reading = CloudReader("claude", store, ("127.0.0.1", server.server_port, False)).read(PageJob("p1", scan), threading.Event())
    assert (reading.status, reading.reason) == (status, reason)
