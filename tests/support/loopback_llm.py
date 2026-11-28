"""Validating OpenAI-compatible chat-completions server on the loopback interface.

The server stands in for a remote LLM at the HTTP boundary, so tests exercise the
real ``openai`` SDK, the adapters and (for E2E) a real ``nest`` subprocess.
It rejects any request a real provider would reject, records every accepted
request, and records every rejection so a test cannot pass past a malformed call:
``close`` (and therefore the context manager and the ``loopback_llm`` fixture)
raises when a rejection went unclaimed.

Request kinds are told apart by shape:

- ``vision``: one user message with a text part and a decodable ``image_url`` part.
- ``glossary``: system and user text messages whose system prompt mentions a glossary.
- ``text``: any other system and user text messages (index descriptions).

Each kind reports distinguishable token usage so token totals prove which calls ran.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from types import TracebackType
from typing import Literal
from urllib.parse import parse_qs, urlsplit

from PIL import Image

RequestKind = Literal["text", "glossary", "vision"]
Flavor = Literal["openai", "azure"]
Fault = Literal["empty_choices", "null_content", "no_usage", "unauthorized", "bad_json"]

API_KEY = "loopback-api-key"
TEXT_MODEL = "loopback-text-model"
VISION_MODEL = "loopback-vision-model"
AZURE_API_VERSION = "2024-12-01-preview"

#: (prompt_tokens, completion_tokens) reported for each request kind.
USAGE_BY_KIND: dict[RequestKind, tuple[int, int]] = {
    "text": (12, 5),
    "glossary": (30, 9),
    "vision": (150, 75),
}

DEFAULT_GLOSSARY_ROWS = (
    "| PDC | Acronym | Project Delivery Committee |\n| SOW | Acronym | Statement of Work |"
)
DEFAULT_VISION_DESCRIPTION = "A bar chart showing quarterly sales performance for 2025."

Reply = str | None | Callable[["RecordedRequest"], "str | None"]


@dataclass(frozen=True)
class RecordedRequest:
    """One accepted chat-completions request."""

    kind: RequestKind
    model: str
    system_prompt: str
    user_text: str
    image_sha256: str | None
    image_mime: str | None
    image_bytes: bytes | None


class _Rejection(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def default_text_reply(request: RecordedRequest) -> str:
    """Describe the file named on the first line of an index-description prompt."""
    first_line = request.user_text.splitlines()[0] if request.user_text else ""
    return f"Loopback summary of {first_line.removeprefix('File: ')}"


class LoopbackLLMServer:
    """Per-test validating server; use as a context manager or via ``loopback_llm``."""

    def __init__(
        self,
        *,
        flavor: Flavor = "openai",
        text_reply: Reply = default_text_reply,
        glossary_reply: Reply = DEFAULT_GLOSSARY_ROWS,
        vision_reply: Reply = DEFAULT_VISION_DESCRIPTION,
        text_model: str = TEXT_MODEL,
        vision_model: str = VISION_MODEL,
    ) -> None:
        self.flavor = flavor
        self.text_model = text_model
        self.vision_model = vision_model
        self.fault: Fault | None = None
        self._replies: dict[RequestKind, Reply] = {
            "text": text_reply,
            "glossary": glossary_reply,
            "vision": vision_reply,
        }
        self.requests: list[RecordedRequest] = []
        self.errors: list[str] = []
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    # -- lifecycle ---------------------------------------------------------------

    def __enter__(self) -> LoopbackLLMServer:
        self.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close(check_errors=exc_type is None)

    def start(self) -> None:
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                owner._handle(self)

            def do_GET(self) -> None:  # noqa: N802
                owner._reject_unrouted(self)

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                """Silence per-request logging."""

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )
        self._thread.start()

    def close(self, *, check_errors: bool = True) -> None:
        """Stop serving, release the socket and join the thread; raise on unclaimed rejections."""
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=10)
            self._thread = None
        if check_errors and self.errors:
            raise AssertionError("loopback LLM rejected requests:\n" + "\n".join(self.errors))

    # -- client-facing helpers ---------------------------------------------------

    @property
    def port(self) -> int:
        assert self._server is not None, "server is not running"
        return int(self._server.server_address[1])

    @property
    def base_url(self) -> str:
        """Endpoint for the OpenAI-style client (``base_url``) and for ``NEST_LLM_ENDPOINT``."""
        return f"http://127.0.0.1:{self.port}/v1"

    @property
    def azure_endpoint(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def env_vars(self) -> dict[str, str]:
        """Environment that points a ``nest`` subprocess at this server."""
        return {
            "NEST_LLM_API_KEY": API_KEY,
            "NEST_LLM_ENDPOINT": self.base_url,
            "NEST_LLM_MODEL": self.text_model,
            "NEST_LLM_VISION_MODEL": self.vision_model,
        }

    @property
    def call_count(self) -> int:
        return len(self.requests)

    def count(self, kind: RequestKind) -> int:
        return sum(1 for request in self.requests if request.kind == kind)

    def total_usage(self) -> tuple[int, int]:
        """Prompt and completion tokens reported across all accepted requests."""
        prompt = sum(USAGE_BY_KIND[request.kind][0] for request in self.requests)
        completion = sum(USAGE_BY_KIND[request.kind][1] for request in self.requests)
        return prompt, completion

    def take_errors(self) -> list[str]:
        """Return and clear recorded rejections (for tests that send bad requests on purpose)."""
        with self._lock:
            errors, self.errors = self.errors, []
        return errors

    # -- request handling --------------------------------------------------------

    def _handle(self, handler: BaseHTTPRequestHandler) -> None:
        length = int(handler.headers.get("Content-Length", 0))
        raw = handler.rfile.read(length)
        try:
            request = self._validate(handler, raw)
        except _Rejection as rejection:
            with self._lock:
                self.errors.append(f"{rejection.status} {handler.path}: {rejection.message}")
            self._send(handler, rejection.status, {"error": {"message": rejection.message}})
            return
        with self._lock:
            self.requests.append(request)
        self._respond(handler, request)

    def _reject_unrouted(self, handler: BaseHTTPRequestHandler) -> None:
        message = f"unexpected {handler.command} {handler.path}"
        with self._lock:
            self.errors.append(message)
        self._send(handler, 405, {"error": {"message": message}})

    def _validate(self, handler: BaseHTTPRequestHandler, raw: bytes) -> RecordedRequest:
        deployment = self._check_route_and_auth(handler)
        try:
            body = json.loads(raw)
        except json.JSONDecodeError as error:
            raise _Rejection(400, f"body is not JSON: {error}") from error
        if not isinstance(body, dict):
            raise _Rejection(400, "body is not a JSON object")
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            raise _Rejection(400, "messages must be a non-empty list")
        request = self._classify(messages)
        expected_model = self.vision_model if request.kind == "vision" else self.text_model
        for source, model in (("path", deployment), ("body", body.get("model"))):
            if model is None and source == "path":
                continue
            if model != expected_model:
                raise _Rejection(
                    404 if source == "path" else 400,
                    f"{request.kind} request used model {model!r} in {source}, "
                    f"expected {expected_model!r}",
                )
        return RecordedRequest(**{**request.__dict__, "model": expected_model})

    def _check_route_and_auth(self, handler: BaseHTTPRequestHandler) -> str | None:
        split = urlsplit(handler.path)
        if self.flavor == "openai":
            if split.path != "/v1/chat/completions":
                raise _Rejection(404, f"wrong route {split.path}")
            if handler.headers.get("Authorization") != f"Bearer {API_KEY}":
                raise _Rejection(401, "missing or wrong bearer token")
            return None
        match = re.fullmatch(r"/openai/deployments/([^/]+)/chat/completions", split.path)
        if match is None:
            raise _Rejection(404, f"wrong Azure route {split.path}")
        if parse_qs(split.query).get("api-version") != [AZURE_API_VERSION]:
            raise _Rejection(400, f"wrong api-version in {split.query!r}")
        if handler.headers.get("api-key") != API_KEY:
            raise _Rejection(401, "missing or wrong api-key header")
        return match.group(1)

    def _classify(self, messages: list[object]) -> RecordedRequest:
        roles = [m.get("role") if isinstance(m, dict) else None for m in messages]
        if roles == ["user"]:
            return self._vision_request(messages[0])
        if roles == ["system", "user"]:
            system, user = messages  # type: ignore[misc]
            if not isinstance(system["content"], str) or not isinstance(user["content"], str):
                raise _Rejection(400, "text messages must have string content")
            kind: RequestKind = "glossary" if "glossary" in system["content"].lower() else "text"
            return RecordedRequest(kind, "", system["content"], user["content"], None, None, None)
        raise _Rejection(400, f"unsupported message roles {roles}")

    @staticmethod
    def _vision_request(message: object) -> RecordedRequest:
        content = message.get("content") if isinstance(message, dict) else None  # type: ignore[union-attr]
        if not isinstance(content, list) or [p.get("type") for p in content] != [
            "text",
            "image_url",
        ]:
            raise _Rejection(400, "vision request needs a text part and an image_url part")
        url = content[1].get("image_url", {}).get("url", "")
        match = re.fullmatch(r"data:(image/[a-z0-9.+-]+);base64,(.+)", url, re.DOTALL)
        if match is None:
            raise _Rejection(400, "image_url is not an image data URL")
        try:
            image_bytes = base64.b64decode(match.group(2), validate=True)
            Image.open(BytesIO(image_bytes)).verify()
        except (binascii.Error, OSError, ValueError) as error:
            raise _Rejection(400, f"image part is not a decodable image: {error}") from error
        return RecordedRequest(
            "vision",
            "",
            "",
            content[0].get("text", ""),
            hashlib.sha256(image_bytes).hexdigest(),
            match.group(1),
            image_bytes,
        )

    # -- responses ---------------------------------------------------------------

    def _respond(self, handler: BaseHTTPRequestHandler, request: RecordedRequest) -> None:
        if self.fault == "unauthorized":
            self._send(handler, 401, {"error": {"message": "rejected by fault injection"}})
            return
        if self.fault == "bad_json":
            self._send_raw(handler, 200, b"not json")
            return
        reply = self._replies[request.kind]
        content = reply(request) if callable(reply) else reply
        prompt_tokens, completion_tokens = USAGE_BY_KIND[request.kind]
        payload: dict[str, object] = {
            "id": "chatcmpl-loopback",
            "object": "chat.completion",
            "created": 0,
            "model": request.model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        }
        if self.fault == "empty_choices":
            payload["choices"] = []
        elif self.fault == "null_content":
            payload["choices"][0]["message"]["content"] = None  # type: ignore[index]
        elif self.fault == "no_usage":
            del payload["usage"]
        self._send(handler, 200, payload)

    def _send(self, handler: BaseHTTPRequestHandler, status: int, payload: object) -> None:
        self._send_raw(handler, status, json.dumps(payload).encode())

    @staticmethod
    def _send_raw(handler: BaseHTTPRequestHandler, status: int, body: bytes) -> None:
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
