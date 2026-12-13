"""Look at recorded LLM calls and check them for API keys."""

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .cassette import CassetteError, load
from .redact import find_secrets, redact_text, redact_url

WIDTH = 100


def _printable(text: str) -> str:
    """Cassettes hold text from a model, so they may hold terminal codes."""
    return "".join(char if char.isprintable() else f"\\x{ord(char):02x}" for char in text)


def _preview(body: dict[str, Any] | None, full: bool) -> str:
    if not body:
        return "(empty)"
    if "base64" in body:
        return f"(binary, {len(body['base64']) * 3 // 4} bytes)"
    if "json" in body:
        text = json.dumps(body["json"], ensure_ascii=False)
    else:
        text = " ".join(body["text"].split())
    text = _printable(redact_text(text))
    return text if full or len(text) <= WIDTH else text[: WIDTH - 3] + "..."


def show(path: str, full: bool) -> int:
    interactions = load(Path(path))
    for number, item in enumerate(interactions, 1):
        request, response = item["request"], item["response"]
        line = f"{number}  {request['method']} {redact_url(request['url'])} -> {response['status']}"
        print(_printable(line))
        print(f"   request   {_preview(request.get('body'), full)}")
        print(f"   response  {_preview(response.get('body'), full)}")
    print(f"{len(interactions)} call(s)")
    return 0


def check(paths: list[str]) -> int:
    found = broken = 0
    for path in paths:
        try:
            interactions = load(Path(path))
        except CassetteError as error:
            # A broken file must not hide the keys in the others.
            print(f"error: {_printable(str(error))}", file=sys.stderr)
            broken += 1
            continue
        for number, item in enumerate(interactions, 1):
            for where in find_secrets(item):
                found += 1
                print(_printable(f"{path}: call {number}: possible secret in {redact_text(where)}"))
    print(f"{len(paths) - broken} file(s) checked: {found or 'no'} possible secret(s)")
    return 2 if broken else int(found > 0)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="llm-cassette", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("show", help="list the calls in a cassette")
    command.add_argument("file")
    command.add_argument("--full", action="store_true", help="do not shorten the bodies")
    command = commands.add_parser("check", help="exit with 1 when a cassette may contain an API key")
    command.add_argument("files", nargs="+", metavar="file")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        code = show(args.file, args.full) if args.command == "show" else check(args.files)
        sys.stdout.flush()
        return code
    except CassetteError as error:
        print(f"error: {_printable(str(error))}", file=sys.stderr)
        return 2
    except BrokenPipeError:  # for example: llm-cassette show FILE | head
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 2


if __name__ == "__main__":
    sys.exit(main())
