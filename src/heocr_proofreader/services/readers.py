"""Cloud reading; requests contain only a page and the transcription prompt."""
from __future__ import annotations

import base64
import http.client
import io
import json
import re
import socket
import ssl
import threading
import time

from PIL import Image
import truststore

from heocr_proofreader import net
from heocr_proofreader.model import Reading, reading_from_text

# Model ID, USD per million input/output/cached tokens, output cap (including thinking),
# and documented image token allowance, checked 2026-12-03:
# https://aistudio.google.com/docs/pricing#gemini-4-carbon
# https://aistudio.google.com/docs/media-resolution?generate-content=true#token-counts
# https://platform.claude.com/docs/en/models/overview
# https://platform.claude.com/docs/en/build-with-claude/vision#resolution-and-token-cost
MODELS = {
    "gemini": ("gemini-4-carbon", 4.0, 20.0, 0.20, 16_384, 1_120),
    "claude": ("claude-opus-5-5", 4.0, 20.0, 0.20, 32_000, 4_784),
}
PROMPT = ("דיגיטציה מלאה של העמוד. אל תשנה דבר בטקסט: לא כתיב, לא ניקוד ולא פיסוק, גם אם משהו נראה כשגיאה. "
          "שמור על חלוקה לפסקאות, השאר את מספר העמוד ואת הערות השוליים במקומן. החזר טקסט טהור בלבד. "
          "בשירה שמור כל שורה בשורה נפרדת ושורה ריקה בין בתים.")
TIMEOUT = 240


def prompt(job):
    return PROMPT + ("\n\nהוראות מאת המגיה לספר זה:\n" + job.instructions if job.instructions else "")


def jpeg(path):
    with Image.open(path) as image:
        image = image.convert("RGB")
        image.thumbnail((3072, 3072), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        image.save(out, format="JPEG", quality=92)
        return base64.b64encode(out.getvalue()).decode("ascii")


def clean(text):
    # Only remove recognizable wrappers; preserve the actual transcription.
    text = re.sub(r"\A\s*```(?:text|plaintext)?\s*\n", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\n```\s*\Z", "", text)
    text = re.sub(r"\A(?:הנה (?:התמלול|הטקסט)[^\n]*|(?:Here is|Here's) (?:the )?transcription[^\n]*)\n+", "", text, flags=re.IGNORECASE)
    return text


def gemini_quota(data):
    """Read QuotaFailure and RetryInfo details without trusting the generic message."""
    try:
        details = json.loads(data)["error"]["details"]
    except (KeyError, TypeError, ValueError):
        return False, 0.0
    daily_or_zero = False
    retry_delay = 0.0
    for detail in details if isinstance(details, list) else ():
        if not isinstance(detail, dict):
            continue
        kind = detail.get("@type")
        if kind == "type.googleapis.com/google.rpc.QuotaFailure":
            violations = detail.get("violations")
            for violation in violations if isinstance(violations, list) else ():
                if not isinstance(violation, dict):
                    continue
                limit = violation.get("quotaValue", violation.get("quotaLimitValue"))
                name = " ".join(str(violation.get(field, "")) for field in ("quotaId", "quotaMetric", "quotaLimit"))
                daily_or_zero |= str(limit) == "0" or "perday" in re.sub(r"[^a-z]", "", name.lower())
        elif kind == "type.googleapis.com/google.rpc.RetryInfo":
            delay = detail.get("retryDelay")
            if isinstance(delay, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]{1,9})?s", delay):
                retry_delay = max(retry_delay, float(delay[:-1]))
    return daily_or_zero, retry_delay


def error_reason(service, status, data):
    error = data.decode("utf-8", "replace").lower()
    if status in (401, 403) or "api key not valid" in error:
        return "bad_key"
    if service == "gemini" and status == 429:
        return "no_quota" if gemini_quota(data)[0] else "busy"
    if status == 402 or any(word in error for word in ("billing", "daily quota", "spend_limit", "credit balance")):
        return "no_quota"
    if status == 429 or 500 <= status < 600:
        return "busy"
    return "bad_answer"


def request(host, path, method, headers, body, cancel, endpoint=None, deadline=None):
    """Bound the entire operation, including DNS, while closing a live socket on cancellation."""
    if cancel.is_set():
        return "no_network"
    result = []
    done = threading.Event()
    state = {}

    def run():
        connection = None
        try:
            actual_host, port, secure = endpoint or (host, 443, True)
            with net.allowed(host):
                if secure:
                    context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                    connection = http.client.HTTPSConnection(actual_host, port, timeout=TIMEOUT, context=context)
                else:
                    connection = http.client.HTTPConnection(actual_host, port, timeout=TIMEOUT)
                state["connection"] = connection
                connection.connect()
                if cancel.is_set() or (deadline is not None and time.monotonic() >= deadline):
                    result.append("no_network" if cancel.is_set() else "slow")
                    return
                connection.request(method, path, body=body, headers=headers)
                state["socket"] = connection.sock
                response = connection.getresponse()
                result.append((response.status, response.read()))
        except TimeoutError:
            result.append("slow")
        except Exception:
            result.append(None)
        finally:
            if connection:
                connection.close()
            done.set()

    until = deadline if deadline is not None else time.monotonic() + TIMEOUT
    if time.monotonic() >= until:
        return "slow"
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    while not done.wait(0.1):
        if cancel.is_set() or time.monotonic() >= until:
            conn = state.get("connection")
            sock = state.get("socket") or (conn.sock if conn else None)
            if sock:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            if conn:
                conn.close()
            return "slow" if not cancel.is_set() else "no_network"
    if not result or result[0] is None:
        return "no_network"
    return result[0]


class CloudReader:
    paid = True

    def __init__(self, service, store, endpoint=None):
        self.id = self.family = service
        self._store, self._endpoint = store, endpoint

    def ready(self):
        try:
            return "" if self._store.has(self.id) else "no_key"
        except Exception:
            return "no_key"

    def estimate(self, job):
        _, inp, out, _, max_output, image_tokens = MODELS[self.id]
        input_tokens = image_tokens + len(prompt(job).encode("utf-8"))
        margin = 2 if self.id == "gemini" else 1
        return margin * (input_tokens * inp + max_output * out) / 1_000_000

    def _failure(self, reason, status="failed", cost=0.0):
        return Reading(reader=self.id, family=self.family, status=status, reason=reason, version=MODELS[self.id][0], cost_usd=cost)

    def read(self, job, cancel):
        deadline = time.monotonic() + TIMEOUT
        result = []
        done = threading.Event()

        def run():
            try:
                result.append(self._read(job, cancel, deadline))
            finally:
                done.set()

        if cancel.is_set():
            return self._failure("no_network")
        threading.Thread(target=run, daemon=True).start()
        while not done.wait(0.1):
            if cancel.is_set():
                return self._failure("no_network")
            if time.monotonic() >= deadline:
                return self._failure("slow")
        return result[0] if result else self._failure("bad_answer")

    def _read(self, job, cancel, deadline):
        try:
            if cancel.is_set():
                return self._failure("no_network")
            key = self._store.get(self.id)
            if not key:
                return self._failure("bad_key")
            image = jpeg(job.scan)
            model, _, _, _, max_output, _ = MODELS[self.id]
            if self.id == "gemini":
                payload = {"contents": [{"parts": [{"text": prompt(job)}, {"inline_data": {"mime_type": "image/jpeg", "data": image}}]}],
                           "generationConfig": {"temperature": 0, "maxOutputTokens": max_output},
                           "safetySettings": [{"category": category, "threshold": "OFF"} for category in (
                               "HARM_CATEGORY_HARASSMENT", "HARM_CATEGORY_HATE_SPEECH", "HARM_CATEGORY_SEXUALLY_EXPLICIT", "HARM_CATEGORY_DANGEROUS_CONTENT")]}
                host = "generativelanguage.googleapis.com"
                path = "/v1beta/models/" + model + ":generateContent"
                headers = {"Content-Type": "application/json", "x-goog-api-key": key}
            else:
                payload = {"model": model, "max_tokens": max_output, "messages": [{"role": "user", "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": image}},
                    {"type": "text", "text": prompt(job)}]}]}
                host, path = "api.anthropic.com", "/v1/messages"
                headers = {"Content-Type": "application/json", "x-api-key": key, "anthropic-version": "2023-06-01"}
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            for attempt in range(3):
                response = request(host, path, "POST", headers, body, cancel, self._endpoint, deadline)
                if isinstance(response, str):
                    return self._failure(response)
                status, data = response
                if status == 200:
                    return self._answer(json.loads(data), key)
                reason = error_reason(self.id, status, data)
                if reason != "busy" or attempt == 2:
                    return self._failure(reason)
                delay = 2 ** attempt
                if self.id == "gemini" and status == 429:
                    delay = max(delay, gemini_quota(data)[1])
                if time.monotonic() + delay >= deadline:
                    return self._failure("slow")
                if cancel.wait(delay):
                    return self._failure("no_network")
        except Exception:
            return self._failure("bad_answer")

    def _answer(self, answer, key):
        _, inp, out, cached_rate, _, _ = MODELS[self.id]
        if self.id == "gemini":
            usage = answer.get("usageMetadata", {})
            input_tokens = usage.get("promptTokenCount", 0)
            cached_tokens = usage.get("cachedContentTokenCount", 0)
            output_tokens = usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0)
        else:
            usage = answer.get("usage", {})
            input_tokens, output_tokens = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
            cached_tokens = 0
        cost = ((input_tokens - cached_tokens) * inp + cached_tokens * cached_rate + output_tokens * out) / 1_000_000
        if self.id == "gemini":
            candidates = answer.get("candidates") or []
            candidate = candidates[0] if candidates else {}
            stop = candidate.get("finishReason", answer.get("promptFeedback", {}).get("blockReason", ""))
            if stop in ("SAFETY", "RECITATION"):
                return self._failure(stop.lower(), "refused", cost)
            if stop == "MAX_TOKENS":
                return self._failure("bad_answer", cost=cost)
            raw = "".join(part.get("text", "") for part in candidate.get("content", {}).get("parts", []) if not part.get("thought"))
        else:
            stop = answer.get("stop_reason", "")
            if stop == "refusal":
                return self._failure("refused", "refused", cost)
            if stop in ("max_tokens", "model_context_window_exceeded"):
                return self._failure("bad_answer", cost=cost)
            raw = "".join(part.get("text", "") for part in answer.get("content", []) if part.get("type") == "text")
        if not raw:
            return self._failure("refused", "refused", cost)
        if key in raw:
            return self._failure("bad_answer", cost=cost)
        reading = reading_from_text(clean(raw), self.id, self.family, version=MODELS[self.id][0], cost_usd=cost)
        reading.raw = raw
        return reading


def check_service_key(service, store, endpoint=None):
    if service not in MODELS:
        return "bad_key"
    try:
        key = store.get(service)
        if not key:
            return "bad_key"
        if service == "gemini":
            host, path = "generativelanguage.googleapis.com", "/v1beta/models"
            headers = {"x-goog-api-key": key}
        else:
            host, path = "api.anthropic.com", "/v1/models"
            headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
        response = request(host, path, "GET", headers, None, threading.Event(), endpoint)
        if isinstance(response, str):
            return "no_network"
        status, data = response
        if status == 200:
            return ""
        reason = error_reason(service, status, data)
        return reason if reason in ("bad_key", "no_quota") else "no_network"
    except Exception:
        return "no_network"
