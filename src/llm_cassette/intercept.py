"""Send LLM calls through a cassette by patching httpx, httpx2 and urllib."""

import functools
import http.client
import importlib
import io
import os
import socket
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from typing import Any

from .cassette import TRANSFER_HEADERS, Cassette, CassetteMiss, Request, Response, decode_body

Patches = list[tuple[Any, str, Any]]


@contextmanager
def use_cassette(
    path: str | os.PathLike[str], mode: str = "once", hosts: Iterable[str] = ()
) -> Iterator[Cassette]:
    """Record or replay LLM calls inside the block. After an exception, nothing is written."""
    cassette = Cassette(path, mode, hosts)
    patches: Patches = []
    try:
        _patch_urllib(cassette, patches)
        if not cassette.recording:
            _block_lookups(cassette, patches)
        for name in ("httpx", "httpx2"):
            try:
                module = importlib.import_module(name)
            except ImportError:
                continue
            _patch_httpx(module, cassette, patches)
        yield cassette
    finally:
        for owner, name, original in reversed(patches):
            setattr(owner, name, original)
    cassette.save()


def _patch(patches: Patches, owner: Any, name: str, make: Callable[[Any], Any]) -> None:
    original = getattr(owner, name)
    patches.append((owner, name, original))
    setattr(owner, name, functools.wraps(original)(make(original)))


def _block_lookups(cassette: Cassette, patches: Patches) -> None:
    """In replay, stop clients that are not patched (requests, aiohttp) before they reach an LLM host."""

    def make(original: Any) -> Any:
        def getaddrinfo(host: Any, port: Any, *args: Any, **options: Any) -> Any:
            name = host.decode("ascii", "replace") if isinstance(host, bytes) else host or ""
            if cassette.handles_host(name, port):
                raise CassetteMiss(f"blocked a connection to {name}: this HTTP client can't be replayed")
            return original(host, port, *args, **options)

        return getaddrinfo

    _patch(patches, socket, "getaddrinfo", make)


def _finish(cassette: Cassette, request: Request, response: Response) -> Response:
    """Store a live response, and hand it on in the same decoded form as a replayed one."""
    response.body = decode_body(response.headers, response.body)
    response.headers = [item for item in response.headers if item[0].lower() not in TRANSFER_HEADERS]
    cassette.record(request, response)
    return response


def _patch_httpx(module: Any, cassette: Cassette, patches: Patches) -> None:
    def convert(request: Any, body: bytes) -> Request:
        return Request(request.method, str(request.url), list(request.headers.multi_items()), body)

    def limit_encodings(request: Any) -> None:
        # httpx may offer br and zstd, which the standard library can't always decode.
        request.headers["accept-encoding"] = "gzip, deflate"

    def live(response: Any, body: bytes) -> Response:
        reason = response.extensions.get("reason_phrase", b"").decode("latin-1")
        return Response(response.status_code, list(response.headers.multi_items()), body, reason)

    def build(response: Response) -> Any:
        headers = [*response.headers, ("content-length", str(len(response.body)))]
        extensions = {
            "http_version": b"HTTP/1.1",
            "reason_phrase": response.reason.encode("latin-1", "replace"),
        }
        return module.Response(
            response.status, headers=headers, stream=module.ByteStream(response.body), extensions=extensions
        )

    def make_sync(original: Any) -> Any:
        def handle_request(self: Any, request: Any) -> Any:
            if not cassette.handles(str(request.url)):
                return original(self, request)
            call = convert(request, request.read())
            if not cassette.recording:
                return build(cassette.replay(call))
            limit_encodings(request)
            response = original(self, request)
            try:
                body = b"".join(response.iter_raw())
            finally:
                response.close()
            return build(_finish(cassette, call, live(response, body)))

        return handle_request

    def make_async(original: Any) -> Any:
        async def handle_async_request(self: Any, request: Any) -> Any:
            if not cassette.handles(str(request.url)):
                return await original(self, request)
            call = convert(request, await request.aread())
            if not cassette.recording:
                return build(cassette.replay(call))
            limit_encodings(request)
            response = await original(self, request)
            try:
                body = b"".join([chunk async for chunk in response.aiter_raw()])
            finally:
                await response.aclose()
            return build(_finish(cassette, call, live(response, body)))

        return handle_async_request

    _patch(patches, module.HTTPTransport, "handle_request", make_sync)
    _patch(patches, module.AsyncHTTPTransport, "handle_async_request", make_async)


class _Socket:
    """Gives http.client a stored response to parse."""

    def __init__(self, data: bytes) -> None:
        self.data = data

    def makefile(self, mode: str) -> io.BytesIO:
        return io.BytesIO(self.data)


def _patch_urllib(cassette: Cassette, patches: Patches) -> None:
    def build(url: str, method: str, response: Response) -> http.client.HTTPResponse:
        headers = [*response.headers, ("Content-Length", str(len(response.body)))]
        lines = [
            f"HTTP/1.1 {response.status} {response.reason}",
            *(f"{name}: {value}" for name, value in headers),
        ]
        head = "".join(" ".join(line.splitlines()) + "\r\n" for line in lines)
        result = http.client.HTTPResponse(
            _Socket(head.encode("latin-1", "replace") + b"\r\n" + response.body),  # type: ignore[arg-type]
            method=method,
        )
        result.begin()
        # urllib sets these two on its own responses.
        result.url = url
        result.msg = result.reason  # type: ignore[assignment]
        return result

    def make(original: Any) -> Any:
        def do_open(self: Any, http_class: Any, req: urllib.request.Request, **options: Any) -> Any:
            if not cassette.handles(req.full_url):
                return original(self, http_class, req, **options)
            data: Any = req.data
            if data is not None and not isinstance(data, bytes):
                data = data.read() if hasattr(data, "read") else b"".join(data)
                req.data = data
            call = Request(req.get_method(), req.full_url, req.header_items(), data or b"")
            if not cassette.recording:
                return build(req.full_url, call.method, cassette.replay(call))
            with original(self, http_class, req, **options) as result:
                live = Response(result.status, result.headers.items(), result.read(), result.reason)
            return build(req.full_url, call.method, _finish(cassette, call, live))

        return do_open

    _patch(patches, urllib.request.AbstractHTTPHandler, "do_open", make)
