"""The llm_cassette pytest fixture."""

import hashlib
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

from .cassette import MODES, Cassette
from .intercept import use_cassette

FAILED = pytest.StashKey[bool]()


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("llm-cassette")
    group.addoption(
        "--llm-cassette-mode",
        choices=MODES,
        default="once",
        help="once: record when the cassette is missing, else replay (default). "
        "record: call the API and overwrite. replay: never call the API",
    )
    parser.addini("llm_cassette_hosts", "More API hosts to record, one per line", type="linelist")


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> None:
    if call.excinfo is not None:
        item.stash[FAILED] = True


def cassette_path(test_file: Path, nodeid: str) -> Path:
    name = ".".join([test_file.stem, *nodeid.split("::")[1:]])
    safe = re.sub(r"[^\w.\[\]-]", "-", name)[:120]
    if safe != name:  # "a/b" and "a:b" must not share a file
        safe += "-" + hashlib.sha256(name.encode("utf-8", "replace")).hexdigest()[:8]
    return test_file.parent / "cassettes" / f"{safe}.json"


@pytest.fixture
def llm_cassette(request: pytest.FixtureRequest) -> Iterator[Cassette]:
    """Record or replay the LLM calls of this test. A failed test writes no cassette."""
    path = cassette_path(request.path, request.node.nodeid)
    mode = request.config.getoption("--llm-cassette-mode")
    with use_cassette(path, mode, request.config.getini("llm_cassette_hosts")) as cassette:
        yield cassette
        cassette.keep = not request.node.stash.get(FAILED, False)
