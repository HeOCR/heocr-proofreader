import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PIL import Image

from heocr_proofreader.parts import PageJob
from heocr_proofreader.services.keys import Memory
from heocr_proofreader.services.readers import CloudReader


@pytest.fixture
def server():
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.server.calls.append((self.path, dict(self.headers), json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            status, body = self.server.answers.pop(0)
            self.send_response(status)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *args):
            pass

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    http.calls, http.answers = [], []
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    yield http
    http.shutdown()
    http.server_close()
    thread.join()


def test_read_page(server, tmp_path, caplog):
    store = Memory()
    secret = "invented-secret-for-test"
    store.set("gemini", secret)
    reader = CloudReader("gemini", store, ("127.0.0.1", server.server_port, False))
    scan = tmp_path / "scan.jpg"
    Image.new("RGB", (3200, 100), "white").save(scan)
    answer = "```text\nמילה מומצאת\n```"
    server.answers.append((200, {"candidates": [{"content": {"parts": [{"text": answer}]}, "finishReason": "STOP"}],
                                 "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 10, "thoughtsTokenCount": 5}}))
    reading = reader.read(PageJob("p1", scan, instructions="הוראה מומצאת"), threading.Event())
    assert reading.status == "ok" and reading.text == "מילה מומצאת"
    assert reading.raw == answer
    assert reading.cost_usd == pytest.approx((100 * 4 + 15 * 20) / 1_000_000)
    path, headers, body = server.calls[0]
    assert secret not in path and headers["x-goog-api-key"] == secret
    assert secret not in repr(reading) and secret not in caplog.text
    assert body["generationConfig"]["temperature"] == 0
    assert "הוראה מומצאת" in body["contents"][0]["parts"][0]["text"]
