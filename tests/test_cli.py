import base64
import json
from pathlib import Path

import pytest

from llm_cassette.cli import main

EXAMPLE = Path(__file__).parent.parent / "examples" / "cassettes" / "test_capital.test_capital_of_france.json"


def write(path, url="https://api.openai.com/v1/x", request=None, response=None, headers=None):
    item = {
        "request": {"method": "POST", "url": url, "body": request},
        "response": {"status": 200, "reason": "OK", "headers": headers or {}, "body": response},
    }
    path.write_text(json.dumps({"schema_version": 1, "interactions": [item]}))
    return str(path)


def test_show(capsys, tmp_path):
    assert main(["show", str(EXAMPLE)]) == 0
    out = capsys.readouterr().out
    assert "1  POST https://api.openai.com/v1/chat/completions -> 200\n" in out
    assert out.endswith("1 call(s)\n")
    path = write(tmp_path / "a.json", request={"text": "\x1b[31m" + "x" * 200}, response={"base64": "AAEC"})
    assert main(["show", path]) == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out and "x..." in out and "(binary, 3 bytes)" in out
    assert main(["show", "--full", path]) == 0
    assert "x" * 200 in capsys.readouterr().out


def test_check_finds_keys_everywhere(capsys, tmp_path, keys):
    key = keys["anthropic"]
    cases = {
        "request.url": {"url": "https://api.openai.com/v1/x?key=abc"},
        "request.body.json.messages[0].content": {"request": {"json": {"messages": [{"content": key}]}}},
        "request.body.json.api_key": {"request": {"json": {"api_key": "short"}}},
        "response.body.text": {"response": {"text": f"data: {key}"}},
        "response.body.base64": {"response": {"base64": base64.b64encode(b"\xff " + key.encode()).decode()}},
        "response.headers.set-cookie": {"headers": {"set-cookie": "session=1"}},
        "response.headers.x-echo": {"headers": {"x-echo": key}},
    }
    for where, fields in cases.items():
        path = write(tmp_path / "a.json", **fields)
        assert main(["check", path]) == 1, where
        out = capsys.readouterr().out
        assert f"call 1: possible secret in {where}\n" in out
        assert key not in out
        main(["show", "--full", path])
        assert key not in capsys.readouterr().out


def test_check_clean_and_broken_files(capsys, tmp_path, keys):
    assert main(["check", str(EXAMPLE)]) == 0
    assert capsys.readouterr().out == "1 file(s) checked: no possible secret(s)\n"
    leaking = write(tmp_path / "a.json", response={"text": keys["openai"]})
    assert main(["check", str(tmp_path / "missing.json"), leaking]) == 2
    captured = capsys.readouterr()
    assert "missing.json: No such file" in captured.err
    assert "1 file(s) checked: 1 possible secret(s)" in captured.out


def test_errors(capsys, tmp_path):
    assert main(["show", str(tmp_path)]) == 2
    assert capsys.readouterr().err.startswith("error: ")
    with pytest.raises(SystemExit) as error:
        main([])
    assert error.value.code == 2
