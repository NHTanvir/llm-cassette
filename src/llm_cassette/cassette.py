"""The cassette file: matching, storing and loading recorded calls."""

import base64
import gzip
import json
import os
import re
import threading
import zlib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .redact import (
    PRIVATE_HEADERS,
    is_secret_param,
    redact_bytes,
    redact_json,
    redact_text,
    redact_url,
    request_secrets,
)

SCHEMA_VERSION = 1
MODES = ("once", "record", "replay")
LLM_HOSTS = ("api.openai.com", "api.anthropic.com", "generativelanguage.googleapis.com")
# Bodies are stored decoded and complete, so these headers would be wrong.
TRANSFER_HEADERS = {"connection", "content-encoding", "content-length", "keep-alive", "transfer-encoding"}


class CassetteError(RuntimeError):
    """A cassette can't be read or written."""


class CassetteMiss(CassetteError):
    """A request has no recording left, and the mode does not allow a real call."""


@dataclass
class Request:
    method: str
    url: str
    headers: list[tuple[str, str]]
    body: bytes = b""


@dataclass
class Response:
    status: int
    headers: list[tuple[str, str]]
    body: bytes = b""
    reason: str = ""


def _header(headers: Iterable[tuple[str, str]], wanted: str) -> str:
    return ", ".join(value for name, value in headers if name.lower() == wanted)


def decode_body(headers: Iterable[tuple[str, str]], body: bytes) -> bytes:
    encoding = _header(headers, "content-encoding").strip().lower()
    if not body or encoding in ("", "identity"):
        return body
    try:
        if encoding in ("gzip", "x-gzip"):
            return gzip.decompress(body)
        if encoding == "deflate":
            try:
                return zlib.decompress(body)
            except zlib.error:
                return zlib.decompress(body, -zlib.MAX_WBITS)
    except (OSError, EOFError, zlib.error) as error:
        raise CassetteError(f"body is not valid {encoding}: {error}") from error
    raise CassetteError(f"can't store a body with content-encoding {encoding!r}")


def pack_body(body: bytes, secrets: Iterable[str] = ()) -> dict[str, Any] | None:
    """Store JSON as JSON, other text as text and the rest as base64."""
    if not body:
        return None
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return {"base64": base64.b64encode(redact_bytes(body, secrets)).decode("ascii")}
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        data = None
    if isinstance(data, dict | list):
        return {"json": redact_json(data, secrets)}
    return {"text": redact_text(text, secrets)}


def unpack_body(body: dict[str, Any] | None) -> bytes:
    if not body:
        return b""
    if "base64" in body:
        return base64.b64decode(body["base64"])
    if "json" in body:
        return json.dumps(body["json"]).encode("ascii")
    return body["text"].encode("utf-8", "surrogatepass")


def _match_key(request: dict[str, Any]) -> tuple[str, str, tuple[str, ...], str]:
    url, _, query = request["url"].partition("?")
    params = tuple(sorted(part for part in query.split("&") if part and not is_secret_param(part)))
    return request["method"], url, params, json.dumps(request.get("body"), sort_keys=True)


def _valid(item: Any) -> bool:
    try:
        request, response = item["request"], item["response"]
        for part in (request, response):
            unpack_body(part.get("body"))
            headers = part.get("headers") or {}
            if not all(isinstance(value, str) for value in headers.values()):
                return False
        urlsplit(request["url"])
        return isinstance(request["method"], str) and isinstance(response["status"], int)
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def load(path: Path) -> list[dict[str, Any]]:
    """Read and check a cassette file."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise CassetteError(f"{path}: {error.strerror or error}") from error
    except (ValueError, RecursionError) as error:
        raise CassetteError(f"{path}: not valid JSON: {error}") from error
    if not isinstance(data, dict) or not isinstance(data.get("interactions"), list):
        raise CassetteError(f"{path}: not a cassette file")
    if data.get("schema_version") != SCHEMA_VERSION:
        raise CassetteError(f"{path}: schema_version {data.get('schema_version')!r} is not supported")
    for number, item in enumerate(data["interactions"], 1):
        if not _valid(item):
            raise CassetteError(f"{path}: interaction {number} is not valid")
    return data["interactions"]


class Cassette:
    def __init__(self, path: str | os.PathLike[str], mode: str = "once", hosts: Iterable[str] = ()) -> None:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}, not {mode!r}")
        if isinstance(hosts, str):
            raise TypeError("hosts must be a list of host names, not a string")
        self.path = Path(path)
        self.hosts = {host.lower() for host in (*LLM_HOSTS, *hosts)}
        exists = self.path.exists()
        self.recording = mode == "record" or (mode == "once" and not exists)
        self.interactions = [] if self.recording or not exists else load(self.path)
        self.keep = True  # set to False to throw the recording away
        self._unused = list(self.interactions)
        self._secrets: set[str] = set()
        self._lock = threading.Lock()

    def handles(self, url: str) -> bool:
        parts = urlsplit(url)
        return self.handles_host(parts.hostname or "", parts.port)

    def handles_host(self, host: str, port: object) -> bool:
        host = host.lower().rstrip(".")
        return host in self.hosts or f"{host}:{port}" in self.hosts

    def _pack_request(self, request: Request) -> dict[str, Any]:
        self._secrets |= request_secrets(request.url, request.headers)
        body = decode_body(request.headers, request.body)
        # Clients pick a random multipart boundary for each upload, which would never match again.
        boundary = re.search(r'boundary="?([^";,\s]+)', _header(request.headers, "content-type"))
        if boundary:
            body = body.replace(boundary[1].encode("latin-1"), b"BOUNDARY")
        return {
            "method": request.method.upper(),
            "url": redact_url(request.url, self._secrets),
            "body": pack_body(body, self._secrets),
        }

    def replay(self, request: Request) -> Response:
        with self._lock:
            wanted = self._pack_request(request)
            key = _match_key(wanted)
            for index, item in enumerate(self._unused):
                if _match_key(item["request"]) == key:
                    del self._unused[index]
                    stored = item["response"]
                    headers = [(name, value) for name, value in (stored.get("headers") or {}).items()]
                    return Response(
                        stored["status"], headers, unpack_body(stored.get("body")), stored.get("reason") or ""
                    )
            raise CassetteMiss(self._explain(wanted, key))

    def _explain(self, wanted: dict[str, Any], key: tuple) -> str:
        keys = [_match_key(item["request"]) for item in self.interactions]
        if not self.path.exists():
            why = "the cassette file does not exist"
        elif key in keys:
            why = f"it was recorded {keys.count(key)} time(s) and all of them are used"
        elif any(other[:3] == key[:3] for other in keys):
            why = "the cassette has this URL, but with another request body"
        else:
            why = "the cassette has no such request"
        return (
            f"no recording for {wanted['method']} {wanted['url']} in {self.path}: {why}. "
            'Use mode "record" to record it again.'
        )

    def record(self, request: Request, response: Response) -> None:
        """Add a finished call. Expects a decoded response body."""
        with self._lock:
            packed = self._pack_request(request)
            headers: dict[str, str] = {}
            for name, value in response.headers:
                name = name.lower()
                if name not in PRIVATE_HEADERS and name not in TRANSFER_HEADERS:
                    value = redact_text(value, self._secrets)
                    headers[name] = f"{headers[name]}, {value}" if name in headers else value
            stored = {
                "status": response.status,
                "reason": redact_text(response.reason, self._secrets),
                "headers": headers,
                "body": pack_body(response.body, self._secrets),
            }
            self.interactions.append({"request": packed, "response": stored})

    def save(self) -> None:
        """Write the file in one step, so a crash never leaves half a cassette."""
        if not self.recording or not self.keep or not (self.interactions or self.path.exists()):
            return
        # A later request can use a key that an earlier body already contained.
        for item in self.interactions:
            for part in (item["request"], item["response"]):
                part["body"] = pack_body(unpack_body(part["body"]), self._secrets)
        data = {"schema_version": SCHEMA_VERSION, "interactions": self.interactions}
        try:
            content = json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8")
        except UnicodeEncodeError:  # half of a surrogate pair, for example a cut emoji
            content = json.dumps(data, indent=2).encode("ascii")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
        try:
            temporary.write_bytes(content + b"\n")
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)
