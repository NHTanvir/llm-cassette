import gzip
import http.client
import json
import socket
import urllib.error
import urllib.request

import pytest

from llm_cassette import CassetteError, CassetteMiss, use_cassette

HOSTS = ["127.0.0.1"]


def post(url, data, headers=None):
    body = data if isinstance(data, bytes) else json.dumps(data).encode()
    request = urllib.request.Request(url, body, headers or {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=5) as response:
        return response.read()


def test_once_records_then_replays_without_network(server, tmp_path):
    path = tmp_path / "cassettes" / "chat.json"
    url = server.url + "/v1/chat"
    with use_cassette(path, hosts=HOSTS):
        assert [post(url, {"a": 1, "b": 2}), post(url, {"a": 1, "b": 2})] == [b'{"call": 1}', b'{"call": 2}']
    server.close()
    with use_cassette(path, hosts=HOSTS):
        # Same order as recorded. Key order and spaces in the JSON body don't matter.
        assert post(url, b'{"b":2,  "a":1}') == b'{"call": 1}'
        assert post(url, {"a": 1, "b": 2}) == b'{"call": 2}'
        with pytest.raises(CassetteMiss, match=r"recorded 2 time\(s\) and all of them are used"):
            post(url, {"a": 1, "b": 2})
    assert len(server.requests) == 2


def test_replay_never_reaches_the_server(server, tmp_path):
    path = tmp_path / "chat.json"
    with use_cassette(path, "replay", HOSTS), pytest.raises(CassetteMiss, match="does not exist"):
        post(server.url, {})
    with use_cassette(path, "record", HOSTS):
        post(server.url + "/v1?b=2&a=1", {"n": 1})
    with use_cassette(path, "replay", HOSTS):
        with pytest.raises(CassetteMiss, match="another request body"):
            post(server.url + "/v1?a=1&b=2", {"n": True})
        with pytest.raises(CassetteMiss, match="no such request"):
            post(server.url + "/v2", {"n": 1})
        assert post(server.url + "/v1?a=1&b=2", {"n": 1}) == b'{"call": 1}'
    assert len(server.requests) == 1


def test_replay_blocks_clients_that_are_not_patched(server, tmp_path):
    with use_cassette(tmp_path / "chat.json", "replay", HOSTS):
        connection = http.client.HTTPConnection("127.0.0.1", server.server.server_port)
        with pytest.raises(CassetteMiss, match="can't be replayed"):
            connection.request("GET", "/")
        with pytest.raises(CassetteMiss):
            socket.getaddrinfo("API.openai.com.", 443)
    assert server.requests == []


def test_record_overwrites(server, tmp_path):
    path = tmp_path / "chat.json"
    for expected in (b'{"call": 1}', b'{"call": 2}'):
        with use_cassette(path, "record", HOSTS):
            assert post(server.url, {}) == expected
    assert len(json.loads(path.read_text())["interactions"]) == 1


def test_other_hosts_pass_through(server, tmp_path):
    path = tmp_path / "chat.json"
    with use_cassette(path, "replay"):
        assert post(server.url, {}) == b'{"call": 1}'
    with use_cassette(path, hosts=["127.0.0.1:1"]):
        post(server.url, {})
    assert not path.exists()


def test_error_status_gzip_stream_and_binary(server, tmp_path):
    path = tmp_path / "chat.json"
    events = 'data: {"text": "Grüße"}\n\ndata: [DONE]\n\n'.encode()
    server.replies = [
        (429, {"Retry-After": "1"}, b'{"error": "slow down"}'),
        (200, {"Content-Encoding": "gzip", "Content-Type": "text/event-stream"}, gzip.compress(events)),
        (200, {"Content-Type": "audio/mpeg"}, b"\xff\xfb\x00\x01"),
        (204, {}, b""),
    ]
    for mode in ("record", "replay"):
        with use_cassette(path, mode, HOSTS):
            with pytest.raises(urllib.error.HTTPError) as error:
                post(server.url, {})
            assert (error.value.code, error.value.headers["retry-after"]) == (429, "1")
            assert json.load(error.value) == {"error": "slow down"}
            assert [post(server.url, {}) for _ in range(3)] == [events, b"\xff\xfb\x00\x01", b""]
    text = path.read_text(encoding="utf-8")
    assert "Grüße" in text
    assert "content-encoding" not in text.lower() and "content-length" not in text.lower()
    assert len(server.requests) == 4


def test_patches_are_removed_and_nothing_is_saved_after_an_error(server, tmp_path):
    path = tmp_path / "chat.json"
    before = (urllib.request.AbstractHTTPHandler.do_open, socket.getaddrinfo)
    for mode in ("record", "replay"):
        with pytest.raises(ZeroDivisionError), use_cassette(path, mode, HOSTS):
            assert urllib.request.AbstractHTTPHandler.do_open is not before[0]
            if mode == "record":
                post(server.url, {})
            raise ZeroDivisionError
        assert (urllib.request.AbstractHTTPHandler.do_open, socket.getaddrinfo) == before
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("{", "not valid JSON"),
        ("[]", "not a cassette"),
        ('{"schema_version": 2, "interactions": []}', "schema_version 2"),
        ('{"schema_version": 1, "interactions": [{"request": {}}]}', "interaction 1 is not valid"),
    ],
)
def test_broken_cassette(tmp_path, content, message):
    path = tmp_path / "chat.json"
    path.write_text(content)
    with pytest.raises(CassetteError, match=message), use_cassette(path):
        pass


def test_wrong_arguments(tmp_path):
    with pytest.raises(ValueError, match="mode must be"), use_cassette(tmp_path / "a.json", "always"):
        pass
    with (
        pytest.raises(TypeError, match="list of host names"),
        use_cassette(tmp_path / "a.json", hosts="localhost"),
    ):
        pass
