import base64
import json

import pytest
from test_cassette import HOSTS, post

from llm_cassette import use_cassette
from llm_cassette.cassette import load
from llm_cassette.redact import REDACTED, find_secrets, redact_json, redact_text, redact_url


def test_no_key_reaches_the_disk(server, tmp_path, keys):
    path = tmp_path / "chat.json"
    echo = json.dumps({"echo": list(keys.values())}).encode()
    server.replies = [
        (200, {"Set-Cookie": "session=abc", "X-Upload": f"http://x/?key={keys['unknown']}&id=7"}, echo),
        (200, {}, b"data: " + keys["unknown"].encode() + b"\n\n"),
        (200, {}, b"\xff\xfe" + keys["unknown"].encode() + b"\n" + keys["openai"].encode()),
    ]
    url = f"{server.url}/v1/models?key={keys['google']}&alt=sse"
    headers = {
        "Authorization": f"Bearer {keys['unknown']}",
        "x-api-key": keys["anthropic"],
        "X-Goog-Api-Key": keys["google"],
        "Cookie": "login=my-private-cookie",
    }
    bodies = [
        {"prompt": f"my key is {keys['openai']}", "tools": [{"authorization_token": "short"}]},
        "\n".join(keys.values()).encode(),
        b"\xff" + "\n".join(keys.values()).encode(),
    ]
    with use_cassette(path, hosts=HOSTS):
        # The program itself still gets the real answer.
        live = [post(url, body, headers) for body in bodies]
    assert live[0] == echo

    stored = path.read_text()
    blobs = [
        base64.b64decode(part["body"]["base64"]).decode("latin-1")
        for item in load(path)
        for part in item.values()
        if "base64" in (part["body"] or {})
    ]
    assert len(blobs) == 2
    for secret in (*keys.values(), "my-private-cookie", "session=abc", "short"):
        assert secret not in stored
        assert all(secret not in blob for blob in blobs)
    assert "alt=sse" in stored and "id=7" in stored
    assert not [found for item in load(path) for found in find_secrets(item)]

    # Another key, or a key in another place, still finds the recording.
    server.close()
    with use_cassette(path, "replay", HOSTS):
        body = {"prompt": f"my key is {keys['openai']}", "tools": [{"authorization_token": "other"}]}
        replayed = json.loads(post(f"{server.url}/v1/models?alt=sse", body, {"x-api-key": "test"}))
    assert replayed == {"echo": [REDACTED] * 4}


def test_key_that_is_used_after_it_was_received(server, tmp_path, keys):
    path = tmp_path / "chat.json"
    server.replies = [(200, {}, b"new key: " + keys["unknown"].encode())]
    with use_cassette(path, hosts=HOSTS):
        post(server.url + "/keys", {})
        post(server.url + "/chat", {}, {"Authorization": f"Bearer {keys['unknown']}"})
    assert keys["unknown"] not in path.read_text()


def test_redact_url():
    assert redact_url("https://me:pass@h.com/a?x=1&KEY=abc&api-key=d#top") == (
        "https://h.com/a?x=1&KEY=REDACTED&api-key=REDACTED"
    )
    assert redact_url("https://h.com/a?keyword=b&monkey=c") == "https://h.com/a?keyword=b&monkey=c"


@pytest.mark.parametrize(
    "key",
    [
        "AQ" + "." + "Ab8" * 12,
        "gs" + "k_" + "a1B2" * 10,
        "gh" + "p_" + "a1B2" * 9,
        "AK" + "IA" + "ABCD2345" * 2,
        "xo" + "xb-" + "1234-abcd-" * 3,
        "-----BEGIN RSA " + "PRIVATE KEY-----\nabc\n-----END RSA " + "PRIVATE KEY-----",
    ],
)
def test_known_key_patterns(key):
    assert redact_text(f'a "{key}" b') == f'a "{REDACTED}" b'


def test_normal_text_is_not_changed():
    data = {
        "text": "a risk-assessment-for-the-whole-company-in-2026, see task-sk and key=value",
        "max_tokens": 10,
        "api_key": None,
        "properties": {"api_key": {"type": "string"}},
    }
    assert redact_json(data) == data
