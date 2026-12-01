import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from investment_buddy import config, llm_gateway


@pytest.fixture
def gateway(monkeypatch):
    """A local server standing in for the gateway: the reply to a chat call is the one the test puts in `box`."""
    box = {"status": 200, "body": {"choices": [{"message": {"content": "hello"}}]}}

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self._send(200, {"data": []})

        def do_POST(self):
            box["asked"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self._send(box["status"], box["body"])

        def _send(self, status, body):
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(config.get().research.gateway, "url", f"http://127.0.0.1:{server.server_port}/v1")
    yield box
    server.shutdown()


def test_ask_returns_the_text_and_sends_the_model(gateway):
    assert llm_gateway.ask([{"role": "user", "content": "hi"}], "chatgpt-web-search") == "hello"
    assert gateway["asked"]["model"] == "chatgpt-web-search" and gateway["asked"]["messages"][0]["content"] == "hi"
    assert llm_gateway.status()


@pytest.mark.parametrize("status, body, said", [(503, {"error": {"message": "chatgpt is paused"}}, "chatgpt is paused"),
                                                (200, {"choices": [{"message": {"content": "  "}}]}, "empty"),
                                                (200, {"nothing": 1}, "no text")])
def test_ask_says_what_went_wrong(gateway, status, body, said):
    gateway.update(status=status, body=body)
    with pytest.raises(ValueError, match=said):
        llm_gateway.ask([{"role": "user", "content": "hi"}], "m")


def test_a_gateway_that_is_not_running(monkeypatch):
    monkeypatch.setattr(config.get().research.gateway, "url", "http://127.0.0.1:9/v1")  # nothing listens on the discard port
    assert not llm_gateway.status()
    with pytest.raises(ValueError, match="not running"):
        llm_gateway.ask([{"role": "user", "content": "hi"}], "m")
