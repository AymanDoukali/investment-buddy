"""The local web-labs gateway (data/lab_gateway): an OpenAI-compatible address in front of the web chats of ChatGPT, DeepSeek and Grok.

Used only on a click of the owner (docs/decisions.md, 2026-12-01). Standard library only: the two calls below are all the project needs.
Every failure is a ValueError whose message is written for the owner, never a raw exception."""
import json
import urllib.error
import urllib.request

from investment_buddy import config

_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # the gateway is on this machine: never through a system proxy


def _call(path: str, body: dict | None, timeout: int) -> dict:
    cfg = config.get().research.gateway
    req = urllib.request.Request(cfg.url.rstrip("/") + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with _opener.open(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:  # the gateway answered with an error: its message says which service is unavailable
        try:
            message = json.loads(e.read())["error"]["message"]
        except (ValueError, KeyError, TypeError):
            message = f"HTTP {e.code}"
        raise ValueError(f"the gateway refused the call: {message}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        if isinstance(getattr(e, "reason", e), TimeoutError):
            raise ValueError(f"no answer after {timeout} s") from None
        raise ValueError("the gateway is not running: start data\\lab_gateway\\start.bat") from None
    except ValueError:
        raise ValueError("the gateway sent something that is not JSON") from None


def status() -> bool:
    """True when the gateway answers (no model is called: it only lists them)."""
    try:
        _call("/models", None, config.get().research.gateway.status_timeout_s)
    except ValueError:
        return False
    return True


def ask(messages: list[dict], model: str) -> str:
    """The reply of `model` to `messages` ([{role, content}]). Blocking: a web chat takes from 20 s to several minutes."""
    data = _call("/chat/completions", {"model": model, "messages": messages}, config.get().research.gateway.timeout_s)
    try:
        text = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise ValueError("the gateway's answer has no text") from None
    if not isinstance(text, str) or not text.strip():
        raise ValueError("the model sent an empty answer")
    return text
