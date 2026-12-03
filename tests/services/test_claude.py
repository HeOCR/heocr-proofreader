import json
import threading

import pytest
from PIL import Image

from heocr_proofreader.parts import PageJob
from heocr_proofreader.services.keys import Memory
from heocr_proofreader.services.readers import CloudReader, prompt
from .test_gemini import server


def test_claude_page(server, tmp_path, caplog):
    key = "invented-secret-for-test"
    store = Memory()
    store.set("claude", key)
    scan = tmp_path / "page.jpg"
    Image.new("RGB", (30, 30)).save(scan)
    events = [
        {"type": "message_start", "message": {"usage": {"input_tokens": 100, "output_tokens": 1}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "חושב"}},
        {"type": "ping"},
        {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "מילה "}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "מומצאת"}},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 10}},
        {"type": "message_stop"},
    ]
    server.answers.append((200, "".join(f"data: {json.dumps(event)}\n\n" for event in events).encode()))
    reader = CloudReader("claude", store, ("127.0.0.1", server.server_port, False))
    reading = reader.read(PageJob("p1", scan), threading.Event())
    assert reading.text == "מילה מומצאת" and reading.cost_usd == pytest.approx(0.0006)
    assert reading.version == "claude-opus-5-5"
    path, headers, body = server.calls[0]
    assert path == "/v1/messages"
    assert body["model"] == "claude-opus-5-5"
    assert body["max_tokens"] == 32_000
    assert body["stream"] is True
    assert body["output_config"] == {"effort": "low"}
    if headers["x-api-key"] != key:
        raise AssertionError("credential header is incorrect")
    assert body["messages"][0]["content"][0]["source"]["media_type"] == "image/jpeg"
    if key in repr(reading) or key in caplog.text or key in path:
        raise AssertionError("credential was exposed")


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


def test_refusal_still_records_cost():
    store = Memory()
    reader = CloudReader("claude", store)
    reading = reader._answer({"stop_reason": "refusal", "usage": {"input_tokens": 100, "output_tokens": 10}}, "invented-secret-for-test")
    assert reading.status == "refused" and reading.cost_usd == pytest.approx(0.0006)


def test_claude_estimate_uses_the_same_output_cap_and_prices(tmp_path):
    job = PageJob("p1", tmp_path / "scan.jpg")
    prompt_bytes = len(prompt(job).encode("utf-8"))
    estimate = CloudReader("claude", Memory()).estimate(job)
    assert estimate == pytest.approx(((4784 + prompt_bytes) * 4 + 32_000 * 20) / 1_000_000)


def test_claude_incomplete_stream_retains_usage_but_discards_transcript():
    from heocr_proofreader.services.readers import claude_stream

    data = b'data: {"type":"message_start","message":{"usage":{"input_tokens":90,"output_tokens":2}}}\n\n'
    data += b'data: {"type":"content_block_start","index":0,"content_block":{"type":"text","text":"partial"}}\n\n'
    data += b'data: {"type":"message_delta"'
    reading = CloudReader("claude", Memory())._answer(claude_stream(data), "invented-secret-for-test")
    assert (reading.status, reading.reason, reading.raw) == ("failed", "no_network", "")
    assert reading.cost_usd == pytest.approx(.0004)


def test_claude_output_limit_reserves_halves_before_retry(server, tmp_path):
    store = Memory()
    store.set("claude", "invented-secret-for-test")
    scan = tmp_path / "page.jpg"
    Image.new("RGB", (80, 100)).save(scan)
    for stop, text in (("max_tokens", "חלק"), ("end_turn", "בוקר"), ("end_turn", "ערב")):
        server.answers.append((200, {
            "content": [{"type": "text", "text": text}], "stop_reason": stop,
            "usage": {"input_tokens": 100, "output_tokens": 10},
        }))
    reservations = []

    def reserve(cost, maximum):
        reservations.append((len(server.calls), cost, maximum))
        return True

    reader = CloudReader("claude", store, ("127.0.0.1", server.server_port, False))
    reading = reader.read(PageJob("p1", scan, reserve_retry=reserve), threading.Event())
    assert len(reservations) == 1 and reservations[0][:2] == (1, pytest.approx(.0006))
    assert reservations[0][2] > 2 * reader.estimate(PageJob("p1", scan))
    assert (reading.status, reading.text) == ("ok", "בוקר\nערב")
    assert reading.cost_usd == pytest.approx(.0018)
    assert len(server.calls) == 3
