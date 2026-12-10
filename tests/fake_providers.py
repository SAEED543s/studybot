"""Tiny fake OpenAI-compatible providers for offline tests / browser E2E.

mode: ok | limit (429) | daily (429 + quota text) | garbage (200, not JSON) | think (JSON wrapped in <think>+fences)
      | trunc (JSON cut mid-way) | auth (401) | down (500)
"""
import http.server
import json
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(__file__))
import test_pipeline as T  # noqa: E402  (MockLLM = deterministic "model")


class Fake(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, mode="ok", models=None):
        self.mode, self.hits, self.models = mode, 0, models or [{"id": "fake-70b"}]
        super().__init__(("127.0.0.1", 0), _H)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_address[1]}/v1"


class _H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj, headers=None):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(b)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        self._send(200, {"data": self.server.models})

    def do_POST(self):
        s = self.server
        s.hits += 1
        raw = self.rfile.read(int(self.headers["content-length"]))
        m = s.mode
        if self.path.endswith("/audio/transcriptions") or ":generateContent" in self.path or "/hf-inference/" in self.path:
            s.asr_hits = getattr(s, "asr_hits", 0) + 1
            if m == "limit":
                return self._send(429, {"error": {"message": "rate limit"}})
            if m == "auth":
                return self._send(401, {"error": {"message": "invalid api key"}})
            text = (f"Part {s.asr_hits}. The fuzzy set maps every element to a membership degree between zero and one. "
                    "The centroid method computes the centre of gravity of the aggregated output shape. "
                    "A rule base combines several antecedents with the minimum operator in a Mamdani controller. "
                    "Defuzzification converts the aggregated fuzzy output back into one crisp control value.")
            if ":generateContent" in self.path:
                return self._send(200, {"candidates": [{"content": {"parts": [{"text": text}]}}]})
            return self._send(200, {"text": text})
        body = json.loads(raw)
        if m == "limit":
            return self._send(429, {"error": {"message": "rate limit"}}, {"retry-after": "2"})
        if m == "daily":
            return self._send(429, {"error": {"message": "Rate limit reached: tokens per day (TPD)"}})
        if m == "auth":
            return self._send(401, {"error": {"message": "invalid api key"}})
        if m == "down":
            return self._send(500, {"error": {"message": "boom"}})
        msgs = body["messages"]
        user = msgs[1]["content"]
        if isinstance(user, list):                                       # vision request
            return self._reply("Transcribed: Bode plot. Diagram: low-pass filter block diagram.")
        if m == "garbage":
            return self._reply("Sorry, I can't help with that request.")
        try:
            out = json.dumps(T.MockLLM().json(msgs[0]["content"], user))
        except AssertionError:
            return self._send(500, {"error": {"message": "unknown prompt"}})
        if m == "think":
            out = "<think>let me reason...</think>\n```json\n" + out + "\n```"
        elif m == "trunc":
            out = out[: int(len(out) * 0.8)]
        self._reply(out)

    def _reply(self, text):
        self._send(200, {"choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}]})
