import json
from importlib.metadata import entry_points

import pytest

TEST = """
import json, urllib.request
import pytest

def ask(question):
    body = json.dumps({{"q": question}}).encode()
    with urllib.request.urlopen(urllib.request.Request({url!r}, body), timeout=5) as response:
        return json.load(response)["call"]

@pytest.mark.parametrize("question", ["a/b", "a:b"])
def test_ask(llm_cassette, question):
    assert ask(question) in (1, 2)

class TestGroup:
    def test_two_calls(self, llm_cassette):
        assert ask("x") < ask("x")

def test_without_calls(llm_cassette):
    pass
"""


@pytest.fixture
def run(pytester, server):
    pytester.makeini("[pytest]\nllm_cassette_hosts =\n    127.0.0.1\n")
    # When the package is installed, pytest loads the plugin by itself.
    installed = any(entry.value == "llm_cassette.plugin" for entry in entry_points(group="pytest11"))
    options = [] if installed else ["-p", "llm_cassette.plugin"]
    return lambda *args: pytester.runpytest(*options, *args)


def test_record_then_replay(run, pytester, server):
    pytester.makepyfile(test_chat=TEST.format(url=server.url))
    run().assert_outcomes(passed=4)
    names = sorted(path.name for path in (pytester.path / "cassettes").iterdir())
    assert len(names) == 3
    assert names[0] == "test_chat.TestGroup.test_two_calls.json"
    assert names[1].startswith("test_chat.test_ask[a-b]-")
    assert len(server.requests) == 4
    run().assert_outcomes(passed=4)
    run("--llm-cassette-mode=replay").assert_outcomes(passed=4)
    assert len(server.requests) == 4
    run("--llm-cassette-mode=record", "-k", "two_calls").assert_outcomes(passed=1)
    assert len(server.requests) == 6


def test_replay_without_cassette_fails(run, pytester, server):
    pytester.makepyfile(test_chat=TEST.format(url=server.url))
    result = run("--llm-cassette-mode=replay")
    result.assert_outcomes(passed=1, failed=3)
    result.stdout.fnmatch_lines(["*CassetteMiss: no recording for POST*does not exist*"])
    assert server.requests == []


def test_failed_test_keeps_the_old_cassette(run, pytester, server):
    path = pytester.makepyfile(test_chat=TEST.format(url=server.url))
    run("-k", "two_calls").assert_outcomes(passed=1)
    cassette = pytester.path / "cassettes" / "test_chat.TestGroup.test_two_calls.json"
    before = cassette.read_text()
    path.write_text(path.read_text().replace('ask("x") <', 'ask("x") >'))
    run("-k", "two_calls", "--llm-cassette-mode=record").assert_outcomes(failed=1)
    assert len(server.requests) == 4
    assert cassette.read_text() == before
    assert len(json.loads(before)["interactions"]) == 2
