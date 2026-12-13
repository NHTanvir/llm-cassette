# llm-cassette

[![CI](https://github.com/NHTanvir/llm-cassette/actions/workflows/ci.yml/badge.svg)](https://github.com/NHTanvir/llm-cassette/actions/workflows/ci.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

`llm-cassette` is a Python CLI and pytest fixture that records LLM API calls from OpenAI, Anthropic and Gemini and replays them offline.

The first test run calls the real API and saves the answers in a JSON file. Later runs read the file, so they are fast, free and give the same result every time. It works below the SDKs, at HTTP level, and has no dependencies. API keys are removed before anything is written.

## Install

```bash
pip install git+https://github.com/NHTanvir/llm-cassette
```

## Use with pytest

Add the `llm_cassette` fixture to a test:

```python
from openai import OpenAI


def test_capital(llm_cassette):
    answer = OpenAI().responses.create(model="gpt-4o-mini", input="Capital of France?")
    assert "Paris" in answer.output_text
```

```bash
pytest                               # records missing cassettes, replays the others
pytest --llm-cassette-mode=record    # calls the API again and overwrites
pytest --llm-cassette-mode=replay    # never calls the API, use this in CI
```

Each test gets its own file in `cassettes/` next to the test file. Commit these files. A failed test does not write a cassette.

The SDKs want an API key even when they don't use it. In CI, set `OPENAI_API_KEY` to any text.

## Use without pytest

```python
from llm_cassette import use_cassette

with use_cassette("cassettes/chat.json", mode="once"):
    ...  # your LLM calls
```

| Mode | What it does |
|---|---|
| `once` | Records when the file does not exist, replays when it does (default) |
| `record` | Always calls the API and overwrites the file |
| `replay` | Never calls the API. A request without a recording raises `CassetteMiss` |

## Which calls are recorded

Calls to `api.openai.com`, `api.anthropic.com` and `generativelanguage.googleapis.com`. All other traffic passes through, in every mode. Add more hosts with `use_cassette(path, hosts=["openrouter.ai"])`, or for pytest:

```toml
[tool.pytest.ini_options]
llm_cassette_hosts = ["openrouter.ai", "localhost:11434"]
```

A recording matches when the method, the URL without keys and the body are the same. The order of JSON fields does not matter. The same request sent twice replays in the recorded order.

| HTTP client | Support |
|---|---|
| `httpx` and `httpx2`, sync and async (OpenAI, Anthropic and Gemini SDKs) | yes |
| `urllib.request` | yes |
| `requests`, `aiohttp`, plain `http.client` | not recorded. In replay, their calls to these hosts are stopped with `CassetteMiss` |

The Gemini SDK uses `aiohttp` for async calls when it is installed. Without it, it uses httpx.

## Look at a cassette

```console
$ llm-cassette show examples/cassettes/test_capital.test_capital_of_france.json
1  POST https://api.openai.com/v1/chat/completions -> 200
   request   {"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "What is the capital of France?...
   response  {"choices": [{"index": 0, "message": {"role": "assistant", "content": "The capital of France is P...
1 call(s)
```

This example was written by hand. Run its test with `pytest examples --llm-cassette-mode=replay`.

## Check for keys

```console
$ llm-cassette check examples/cassettes/*.json
1 file(s) checked: no possible secret(s)
```

| Exit code | Meaning |
|---|---|
| 0 | Fine |
| 1 | `check` found something that looks like a secret |
| 2 | A file could not be read, or wrong options |

What is removed while recording:

- Request headers are not stored at all. `Set-Cookie` and account id headers of responses are dropped.
- The values of the `Authorization`, `x-api-key`, `x-goog-api-key`, `api-key` and `Cookie` headers and of `key=` in the URL are also removed from URLs and bodies, if they have 12 or more characters.
- Known key formats in bodies: OpenAI, Anthropic, Google, Groq, Hugging Face, xAI, GitHub, AWS, Slack and private keys.
- JSON fields such as `api_key`, `access_token` and `authorization_token`.

## Limits

- Prompts and answers are stored as they are. Names, emails, passwords in a prompt and keys in an unknown format stay in the file, so read a cassette before you commit it.
- A key that a model streams in several pieces is not recognized.
- Streams are read to the end before your code gets the first part, also while recording. Time between parts is not kept.
- JSON answers are stored as data, so spaces can differ from the original.
- SDKs may wrap `CassetteMiss` in their own connection error and retry first. The message is then further up in the traceback.
- Prompts with a date or random id never match. Use fixed values in tests.
- The patches are global for the process. Don't use two cassettes in parallel threads.
- WebSockets (realtime APIs) and calls through other hosts, such as Bedrock or Vertex AI, are not recorded.

## What was tested

The tests use a local server on 127.0.0.1, with urllib and the real httpx. The OpenAI 3.68, Anthropic 2.20 and Gemini (google-genai 3.9) SDKs were tried by hand against a fake local API: recording and replay worked, and replay opened no connection. Nothing was tested against the real APIs.

## Contributing

```bash
pip install -e ".[dev]"
pytest && ruff check .
```

## License

MIT
