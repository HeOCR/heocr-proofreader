import json
import socket
import threading
import time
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
            self.wfile.write(body if isinstance(body, bytes) else json.dumps(body).encode())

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
    printed = "מילה מומצאת: billing per day, API key not valid."
    answer = f"```text\n{printed}\n```"
    server.answers.append((200, {"candidates": [{"content": {"parts": [{"text": answer}]}, "finishReason": "STOP"}],
                                 "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 10, "thoughtsTokenCount": 5}}))
    reading = reader.read(PageJob("p1", scan, instructions="הוראה מומצאת"), threading.Event())
    assert reading.status == "ok" and reading.text == printed
    assert reading.raw == answer
    assert reading.cost_usd == pytest.approx((100 * 4 + 15 * 20) / 1_000_000)
    path, headers, body = server.calls[0]
    if secret in path or headers["x-goog-api-key"] != secret:
        raise AssertionError("credential header or path is incorrect")
    if secret in repr(reading) or secret in caplog.text:
        raise AssertionError("credential was exposed")
    import base64
    import io
    image = Image.open(io.BytesIO(base64.b64decode(body["contents"][0]["parts"][1]["inline_data"]["data"])))
    assert image.format == "JPEG" and max(image.size) == 3072
    assert body["generationConfig"]["temperature"] == 0
    assert body["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "LOW"}
    assert "responseSchema" not in body["generationConfig"]
    assert "הוראה מומצאת" in body["contents"][0]["parts"][0]["text"]


@pytest.mark.parametrize(("reply", "status", "reason"), [
    ({"candidates": [{"finishReason": "SAFETY"}]}, "refused", "safety"),
    ({"candidates": [{"finishReason": "RECITATION"}]}, "refused", "recitation"),
    ({"candidates": [{"finishReason": "OTHER"}]}, "refused", "refused"),
    ({"promptFeedback": {"blockReason": "SAFETY"}}, "refused", "safety"),
])
def test_stops(server, tmp_path, reply, status, reason):
    store = Memory()
    store.set("gemini", "invented-secret-for-test")
    server.answers.append((200, reply))
    scan = tmp_path / "scan.jpg"
    Image.new("RGB", (20, 20)).save(scan)
    reader = CloudReader("gemini", store, ("127.0.0.1", server.server_port, False))
    reading = reader.read(PageJob("p1", scan), threading.Event())
    assert (reading.status, reading.reason) == (status, reason)


@pytest.mark.parametrize(("http_status", "body", "reason"), [
    (401, {}, "bad_key"), (403, {}, "bad_key"), (400, {"error": "API key not valid"}, "bad_key"),
    (400, {"error": "billing"}, "no_quota"),
    (400, {}, "bad_answer"),
])
def test_errors(server, tmp_path, http_status, body, reason):
    store = Memory()
    store.set("gemini", "invented-secret-for-test")
    server.answers.append((http_status, body))
    scan = tmp_path / "scan.jpg"
    Image.new("RGB", (20, 20)).save(scan)
    reading = CloudReader("gemini", store, ("127.0.0.1", server.server_port, False)).read(PageJob("p1", scan), threading.Event())
    assert (reading.status, reading.reason) == ("failed", reason)


def quota_reply(limit_name="RequestsPerMinute", limit="60", retry="5.25s"):
    return {"error": {"message": "Check your quota and billing details.",
                      "details": [
                          {"@type": "type.googleapis.com/google.rpc.QuotaFailure",
                           "violations": [{"quotaId": limit_name, "quotaValue": limit}]},
                          {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": retry},
                      ]}}


@pytest.mark.parametrize(("limit_name", "limit"), [("RequestsPerDay", "60"), ("RequestsPerMinute", 0)])
def test_gemini_quota_is_not_retried(server, tmp_path, limit_name, limit):
    store = Memory()
    store.set("gemini", "invented-secret-for-test")
    scan = tmp_path / "scan.jpg"
    Image.new("RGB", (20, 20)).save(scan)
    server.answers.append((429, quota_reply(limit_name, limit)))
    reader = CloudReader("gemini", store, ("127.0.0.1", server.server_port, False))
    reading = reader.read(PageJob("p1", scan), threading.Event())
    assert (reading.status, reading.reason) == ("failed", "no_quota")
    assert len(server.calls) == 1


def test_retries(server, tmp_path):
    store = Memory()
    store.set("gemini", "invented-secret-for-test")
    server.answers.extend([(503, {}), (429, quota_reply()),
                           (200, {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "א"}]}}]})])
    scan = tmp_path / "scan.jpg"
    Image.new("RGB", (20, 20)).save(scan)
    waits = []
    class Cancel:
        def is_set(self): return False
        def wait(self, delay): waits.append(delay); return False
    reading = CloudReader("gemini", store, ("127.0.0.1", server.server_port, False)).read(PageJob("p1", scan), Cancel())
    assert reading.status == "ok" and waits == [1, 5.25] and len(server.calls) == 3


def test_retry_delay_past_deadline_is_not_attempted(server, tmp_path):
    store = Memory()
    store.set("gemini", "invented-secret-for-test")
    scan = tmp_path / "scan.jpg"
    Image.new("RGB", (20, 20)).save(scan)
    server.answers.append((429, quota_reply(retry="241s")))
    reader = CloudReader("gemini", store, ("127.0.0.1", server.server_port, False))
    reading = reader.read(PageJob("p1", scan), threading.Event())
    assert (reading.status, reading.reason) == ("failed", "slow")
    assert len(server.calls) == 1


def test_gemini_estimate_reserves_one_picture_prompt_and_answer(tmp_path):
    from heocr_proofreader.services.readers import prompt

    job = PageJob("p1", tmp_path / "scan.jpg", instructions="הוראה מומצאת")
    estimate = CloudReader("gemini", Memory()).estimate(job)
    prompt_bytes = len(prompt(job).encode("utf-8"))
    assert estimate == pytest.approx(((1120 + prompt_bytes) * 4 + 16_384 * 20) / 1_000_000)


def test_cancel_and_timeout_during_response(monkeypatch):
    import time
    from heocr_proofreader.services import readers
    entered = threading.Event()
    release = threading.Event()
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            entered.set()
            release.wait(3)
        def log_message(self, *args): pass
    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    endpoint = ("127.0.0.1", http.server_port, False)
    try:
        cancel = threading.Event()
        result = []
        call = threading.Thread(target=lambda: result.append(readers.request("example.invalid", "/", "GET", {}, None, cancel, endpoint)))
        call.start()
        assert entered.wait(1)
        start = time.monotonic()
        cancel.set()
        call.join(1.5)
        assert not call.is_alive() and time.monotonic() - start < 2
        assert result == ["no_network"]
        monkeypatch.setattr(readers, "TIMEOUT", 0.2)
        assert readers.request("example.invalid", "/", "GET", {}, None, threading.Event(), endpoint) == "slow"
    finally:
        release.set()
        http.shutdown()
        http.server_close()
        thread.join()


def test_connection_closed_mid_answer():
    from heocr_proofreader.services.readers import request
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "100")
            self.end_headers()
            self.wfile.write(b"partial")
            self.close_connection = True
        def log_message(self, *args): pass
    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    try:
        assert request("example.invalid", "/", "GET", {}, None, threading.Event(), ("127.0.0.1", http.server_port, False)) == "no_network"
    finally:
        http.shutdown()
        http.server_close()
        thread.join()


@pytest.mark.parametrize("service", ["gemini", "claude"])
def test_check_key_lists_models(server, service):
    from heocr_proofreader.services.readers import check_service_key
    # Use the same fake server and assert no page or prompt is sent.
    store = Memory()
    store.set(service, "invented-secret-for-test")
    endpoint = ("127.0.0.1", server.server_port, False)
    server.answers.append((200, {"models": [{"displayName": "billing"}]}))
    # Provide a GET handler on the fixture's server for this request.
    def get(handler):
        handler.server.calls.append((handler.path, dict(handler.headers), None))
        status, body = handler.server.answers.pop(0)
        handler.send_response(status)
        handler.end_headers()
        handler.wfile.write(json.dumps(body).encode())
    server.RequestHandlerClass.do_GET = get
    assert check_service_key(service, store, endpoint) == ""
    path, headers, body = server.calls[0]
    assert path in ("/v1/models", "/v1beta/models") and body is None
    if "invented-secret-for-test" in path:
        raise AssertionError("credential appeared in the path")
    server.answers.append((401, {}))
    assert check_service_key(service, store, endpoint) == "bad_key"
    server.answers.append((429, quota_reply("RequestsPerDay") if service == "gemini" else {"error": "billing limit"}))
    assert check_service_key(service, store, endpoint) == "no_quota"


@pytest.mark.parametrize("service", ["gemini", "claude"])
def test_check_key_gives_up_soon_when_the_service_never_answers(service, monkeypatch):
    # The window waits for the check before any other action runs, so it must not take the reading timeout.
    from heocr_proofreader.services import readers

    hold = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            hold.wait(30)

        def log_message(self, *args):
            pass

    monkeypatch.setattr(readers, "KEY_CHECK_TIMEOUT", 0.5, raising=False)
    store = Memory()
    store.set(service, "invented-secret-for-test")
    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    result = []
    try:
        check = threading.Thread(target=lambda: result.append(
            readers.check_service_key(service, store, ("127.0.0.1", http.server_port, False))), daemon=True)
        check.start()
        check.join(5)
        assert result == ["no_network"]
    finally:
        hold.set()
        http.shutdown()
        http.server_close()
        thread.join()


def test_cancel_during_picture_preparation(tmp_path, monkeypatch):
    import time
    from heocr_proofreader.services import readers
    entered = threading.Event()
    release = threading.Event()
    def slow_picture(path):
        entered.set()
        release.wait(3)
        return ""
    monkeypatch.setattr(readers, "jpeg", slow_picture)
    store = Memory()
    store.set("gemini", "invented-secret-for-test")
    cancel = threading.Event()
    results = []
    reader = CloudReader("gemini", store)
    call = threading.Thread(target=lambda: results.append(reader.read(PageJob("p1", tmp_path / "page.jpg"), cancel)))
    call.start()
    assert entered.wait(1)
    start = time.monotonic()
    cancel.set()
    call.join(1.5)
    release.set()
    assert not call.is_alive() and time.monotonic() - start < 2
    assert results[0].status == "failed"


def test_echoed_credential_is_never_saved(server, tmp_path, caplog):
    secret = "invented-secret-for-test"
    store = Memory()
    store.set("gemini", secret)
    scan = tmp_path / "scan.jpg"
    Image.new("RGB", (10, 10)).save(scan)
    server.answers.append((200, {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": secret}]}}]}))
    reading = CloudReader("gemini", store, ("127.0.0.1", server.server_port, False)).read(PageJob("p1", scan), threading.Event())
    assert (reading.status, reading.reason) == ("failed", "bad_answer")
    if secret in repr(reading) or secret in caplog.text:
        raise AssertionError("credential was exposed")


def test_cached_input_is_billed_at_cached_price():
    reader = CloudReader("gemini", Memory())
    answer = {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "א"}]}}],
              "usageMetadata": {"promptTokenCount": 5000, "cachedContentTokenCount": 4500,
                                "candidatesTokenCount": 10, "thoughtsTokenCount": 5}}
    reading = reader._answer(answer, "invented-secret-for-test")
    assert reading.cost_usd == pytest.approx((500 * 4 + 4500 * 0.2 + 15 * 20) / 1_000_000)


def _completion(reason, text="", tokens=100):
    return 200, {"candidates": [{"finishReason": reason, "content": {"parts": [{"text": text}]}}],
                 "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": tokens}}


@pytest.mark.parametrize("joinable", [True, False])
def test_recitation_sends_four_overlapping_strips_once(server, tmp_path, joinable):
    import base64
    import io

    keys = Memory()
    keys.set("gemini", "invented-secret-for-test")
    reader = CloudReader("gemini", keys, ("127.0.0.1", server.server_port, False))
    scan = tmp_path / "page.jpg"
    Image.new("RGB", (100, 400), "white").save(scan)
    middle = "רַק נִצּוֹץ³ אֶחָד" if joinable else "שורה ללא התאמה"
    server.answers.extend([
        _completion("RECITATION", "תשובה חלקית"),
        _completion("STOP", "אור\nרק נצוץ אחד\n— ◡ —"),
        _completion("STOP", f"— ᴗ —\n{middle}\n— ᴗ —\nובא בוקר חדש"),
        _completion("STOP", "ובא בוקר חדש\nחלון פתוח לרוח"),
        _completion("STOP", "חלון פתוח לרוח\n\nסוף"),
    ])
    reservations = []
    def reserve(cost, amount):
        reservations.append((cost, amount))
        return True
    got = reader.read(PageJob("p1", scan, reserve_retry=reserve), threading.Event())
    assert len(reservations) == 1
    assert reservations[0][0] == pytest.approx(.0024)
    assert reservations[0][1] > 4 * reader.estimate(PageJob("p1", scan))
    assert got.cost_usd == pytest.approx((5 if joinable else 3) * .0024)
    sizes = []
    for _, _, body in server.calls:
        data = body["contents"][0]["parts"][1]["inline_data"]["data"]
        with Image.open(io.BytesIO(base64.b64decode(data))) as image:
            sizes.append(image.height)
    assert sizes == ([400, 116, 132, 132, 116] if joinable else [400, 116, 132])
    if joinable:
        assert got.status == "ok"
        assert got.text == "אור\nרק נצוץ אחד\n— ᴗ —\nובא בוקר חדש\nחלון פתוח לרוח\nסוף"
        assert [line.paragraph for line in got.lines] == [0, 0, 0, 0, 0, 1]
    else:
        assert (got.status, got.reason, got.text) == ("refused", "recitation", "")


def test_submitted_page_waits_past_short_request_timeout(tmp_path, monkeypatch):
    from heocr_proofreader.services import readers

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            time.sleep(.35)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(_completion("STOP", "מילה")[1]).encode())

        def log_message(self, *args):
            pass

    monkeypatch.setattr(readers, "TIMEOUT", .2)
    scan = tmp_path / "page.jpg"
    Image.new("RGB", (30, 30)).save(scan)
    keys = Memory()
    keys.set("gemini", "invented-secret-for-test")
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            reader = CloudReader("gemini", keys, ("127.0.0.1", http.server_port, False))
            result = reader.read(PageJob("p1", scan), threading.Event())
            assert result.status == "ok" and result.text == "מילה"
        finally:
            http.shutdown()
            thread.join()


def test_output_limit_reads_two_halves_once_and_keeps_total_cost(server, tmp_path):
    import base64
    import io

    store = Memory()
    store.set("gemini", "invented-secret-for-test")
    scan = tmp_path / "page.png"
    Image.new("RGB", (128, 180), "white").save(scan)
    server.answers.extend([_completion("MAX_TOKENS", "חלק שלא יישמר"),
                           _completion("STOP", "אור\n\nחוף"), _completion("STOP", "ים\n\nגלים")])
    reader = CloudReader("gemini", store, ("127.0.0.1", server.server_port, False))
    result = reader.read(PageJob("p1", scan, reserve_retry=lambda first, parts: True), threading.Event())
    assert (result.status, result.reason, result.text) == ("ok", "split_output_limit", "אור\nחוף\nים\nגלים")
    assert [line.paragraph for line in result.lines] == [0, 1, 1, 2]
    assert result.cost_usd == pytest.approx(3 * .0024)
    assert len(server.calls) == 3
    sizes = []
    for _, _, body in server.calls:
        data = body["contents"][0]["parts"][1]["inline_data"]["data"]
        with Image.open(io.BytesIO(base64.b64decode(data))) as image:
            sizes.append(image.size)
    assert sizes == [(128, 180), (128, 90), (128, 90)]


@pytest.mark.parametrize("half_reply", [_completion("MAX_TOKENS", "חלק"), (503, {})])
def test_output_limit_does_not_repeat_a_failed_half(server, tmp_path, half_reply):
    store = Memory()
    store.set("gemini", "invented-secret-for-test")
    scan = tmp_path / "page.png"
    Image.new("RGB", (128, 180), "white").save(scan)
    server.answers.extend([_completion("MAX_TOKENS", "תחילה"), half_reply])
    reader = CloudReader("gemini", store, ("127.0.0.1", server.server_port, False))
    result = reader.read(PageJob("p1", scan, reserve_retry=lambda first, parts: True), threading.Event())
    assert (result.status, result.reason, result.text, result.raw) == ("failed", "output_limit", "", "")
    assert result.cost_usd == pytest.approx(.0048 if half_reply[0] == 200 else .0024)
    assert len(server.calls) == 2


@pytest.mark.parametrize(("cap", "finish", "reason", "requests"), [
    (1.0, "STOP", "", 1),
    (0.99, "MAX_TOKENS", "output_limit", 1),
    (1.0, "MAX_TOKENS", "split_output_limit", 3),
])
def test_session_reserves_split_only_after_counting_the_first_answer(server, tmp_path, cap, finish, reason, requests):
    from dataclasses import replace
    from types import SimpleNamespace

    from heocr_proofreader import intake
    from heocr_proofreader.settings import Settings
    from heocr_proofreader.workflow import Session
    from support import parts, wait_for

    keys = Memory()
    keys.set("gemini", "invented-secret-for-test")
    reader = CloudReader("gemini", keys, ("127.0.0.1", server.server_port, False))
    scan = tmp_path / "page.png"
    Image.new("RGB", (128, 180), "white").save(scan)
    store = intake.create_book([scan], tmp_path / "library", "ספר לדוגמה")
    store.change_book(families=["gemini"], cap_usd=cap)
    page = store.book().pages[0]
    server.answers.append(_completion(finish, "טקסט", tokens=16_384))
    server.answers.extend([_completion("STOP", "אור"), _completion("STOP", "ים")])
    used = replace(parts(), reading=SimpleNamespace(local_readers=lambda: []),
                   services=SimpleNamespace(service_readers=lambda: [reader]))
    session = Session(store, Settings(), parts=used)
    try:
        session.read_all()
        wait_for(lambda: "gemini" in store.readings(page))
        assert store.readings(page)["gemini"].reason == reason
        assert store.spent() == pytest.approx(.32808 + (requests - 1) * .0024)
        assert store.spent() <= cap
        assert len(server.calls) == requests
    finally:
        session.close()


def test_a_connection_that_died_silently_gives_the_reader_back(tmp_path, monkeypatch):
    from heocr_proofreader.services import readers

    monkeypatch.setattr(readers, "ANSWER_TIMEOUT", .4)
    scan = tmp_path / "page.jpg"
    Image.new("RGB", (30, 30)).save(scan)
    keys = Memory()
    keys.set("gemini", "invented-secret-for-test")
    with socket.create_server(("127.0.0.1", 0)) as silent:  # takes the page and never answers
        reader = CloudReader("gemini", keys, ("127.0.0.1", silent.getsockname()[1], False))
        started = time.monotonic()
        result = reader.read(PageJob("p1", scan), threading.Event())
        assert (result.status, result.reason) == ("failed", "slow") and time.monotonic() - started < 5

