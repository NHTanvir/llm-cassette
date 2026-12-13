"""Runs with the real httpx against 127.0.0.1. Skipped when httpx is not installed."""

import asyncio
import gzip

import pytest

from llm_cassette import CassetteMiss, use_cassette

httpx = pytest.importorskip("httpx")
HOSTS = ["127.0.0.1"]


def test_sync_and_streaming(server, tmp_path, keys):
    path = tmp_path / "chat.json"
    events = b"data: 1\n\ndata: 2\n\n"
    server.replies = [
        (200, {"Content-Type": "application/json"}, b'{"n": 1}'),
        (200, {"Content-Type": "text/event-stream", "Content-Encoding": "gzip"}, gzip.compress(events)),
    ]
    headers = {"Authorization": f"Bearer {keys['unknown']}"}
    with httpx.Client(headers=headers) as client:  # created before the cassette is active
        for mode in ("record", "replay"):
            with use_cassette(path, mode, HOSTS):
                response = client.post(server.url + "/v1", json={"q": 1})
                assert (response.status_code, response.reason_phrase, response.json()) == (
                    200,
                    "OK",
                    {"n": 1},
                )
                with client.stream("POST", server.url + "/v1", json={"stream": True}) as stream:
                    assert list(stream.iter_lines()) == ["data: 1", "", "data: 2", ""]
                if mode == "replay":
                    with pytest.raises(CassetteMiss):
                        client.post(server.url + "/v1", json={"q": 2})
    assert len(server.requests) == 2
    assert server.requests[0][1]["Authorization"] == headers["Authorization"]
    assert keys["unknown"] not in path.read_text()


def test_async(server, tmp_path):
    path = tmp_path / "chat.json"

    async def call():
        async with httpx.AsyncClient() as client:
            async with client.stream("POST", server.url, json={"q": 1}) as response:
                return b"".join([chunk async for chunk in response.aiter_bytes()])

    for mode in ("record", "replay"):
        with use_cassette(path, mode, HOSTS):
            assert asyncio.run(call()) == b'{"call": 1}'
    with use_cassette(path, "replay", ["127.0.0.1", "other"]) as cassette:
        cassette._unused.clear()
        with pytest.raises(CassetteMiss):
            asyncio.run(call())
    assert len(server.requests) == 1


def test_file_upload_matches_despite_random_boundary(server, tmp_path):
    path = tmp_path / "upload.json"
    for mode in ("record", "replay"):
        with use_cassette(path, mode, HOSTS):
            reply = httpx.post(server.url, files={"file": ("a.bin", b"\xff\x00\x01")}, data={"model": "m"})
            assert reply.json() == {"call": 1}
    assert len(server.requests) == 1


def test_httpx_patches_are_removed(tmp_path):
    before = (httpx.HTTPTransport.handle_request, httpx.AsyncHTTPTransport.handle_async_request)
    with pytest.raises(ZeroDivisionError), use_cassette(tmp_path / "a.json"):
        assert httpx.HTTPTransport.handle_request is not before[0]
        raise ZeroDivisionError
    assert (httpx.HTTPTransport.handle_request, httpx.AsyncHTTPTransport.handle_async_request) == before
