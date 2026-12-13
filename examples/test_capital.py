"""Replays a cassette that was written by hand, so it needs no API key.

Run it with: pytest examples --llm-cassette-mode=replay
"""

import json
import os
import urllib.request


def ask(question):
    request = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        json.dumps({"model": "gpt-4o-mini", "messages": [{"role": "user", "content": question}]}).encode(),
        {
            "Authorization": f"Bearer {os.environ.get('OPENAI_API_KEY', 'not-set')}",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(request) as response:
        return json.load(response)["choices"][0]["message"]["content"]


def test_capital_of_france(llm_cassette):
    assert "Paris" in ask("What is the capital of France?")
