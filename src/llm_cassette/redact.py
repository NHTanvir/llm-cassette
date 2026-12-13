"""Remove API keys from everything that is written to a cassette."""

import base64
import re
from collections.abc import Iterable, Iterator
from typing import Any
from urllib.parse import parse_qsl, unquote_plus, urlsplit, urlunsplit

REDACTED = "REDACTED"

# Names of JSON fields and query parameters, compared in lower case with "_" for "-".
SECRET_NAMES = {
    "access_token",
    "api_key",
    "apikey",
    "authorization",
    "authorization_token",
    "client_secret",
    "x_api_key",
    "x_goog_api_key",
}
SECRET_PARAMS = SECRET_NAMES | {"key"}

# These request headers hold a secret. Their values are also removed from bodies.
SECRET_HEADERS = {
    "api-key",
    "authorization",
    "cookie",
    "proxy-authorization",
    "x-api-key",
    "x-goog-api-key",
}
# Response headers that are never stored: secrets and account ids.
PRIVATE_HEADERS = SECRET_HEADERS | {
    "anthropic-organization-id",
    "openai-organization",
    "openai-project",
    "set-cookie",
}

KEY_PATTERN = re.compile(
    r"""(?<![A-Za-z0-9])(?:
        sk-[A-Za-z0-9_-]{20,}                   # OpenAI, Anthropic, OpenRouter
      | AIza[A-Za-z0-9_-]{35}                   # Google
      | AQ\.[A-Za-z0-9_-]{30,}                  # Google, newer format
      | (?:gsk_|hf_|xai-)[A-Za-z0-9]{30,}       # Groq, Hugging Face, xAI
      | gh[opsur]_[A-Za-z0-9]{36,}              # GitHub
      | github_pat_[A-Za-z0-9_]{40,}
      | A[KS]IA[A-Z0-9]{16}(?![A-Za-z0-9])      # AWS
      | xox[abprs]-[A-Za-z0-9-]{20,}            # Slack
    )
    | -----BEGIN\ [A-Z ]*PRIVATE\ KEY-----[\s\S]*?(?:-----END\ [A-Z ]*PRIVATE\ KEY-----|\Z)
    """,
    re.VERBOSE,
)
PARAM_PATTERN = re.compile(r"((?:^|[?&])(?:key|api_key|access_token)=)[A-Za-z0-9_.%-]{16,}", re.IGNORECASE)


def request_secrets(url: str, headers: Iterable[tuple[str, str]]) -> set[str]:
    """The secret values a request was sent with. Short ones could be normal words, so they are skipped."""
    values = [
        value.split()[-1] for name, value in headers if name.lower() in SECRET_HEADERS and value.split()
    ]
    values += [value for name, value in parse_qsl(urlsplit(url).query) if is_secret_param(name)]
    return {value for value in values if len(value) >= 12}


def redact_text(text: str, secrets: Iterable[str] = ()) -> str:
    for secret in sorted(secrets, key=len, reverse=True):
        text = text.replace(secret, REDACTED)
    return PARAM_PATTERN.sub(rf"\g<1>{REDACTED}", KEY_PATTERN.sub(REDACTED, text))


def is_secret_param(part: str) -> bool:
    return unquote_plus(part.partition("=")[0]).lower().replace("-", "_") in SECRET_PARAMS


def redact_url(url: str, secrets: Iterable[str] = ()) -> str:
    parts = urlsplit(url)
    query = "&".join(
        f"{part.partition('=')[0]}={REDACTED}" if is_secret_param(part) else part
        for part in parts.query.split("&")
    )
    host = parts.netloc.rpartition("@")[2]
    return redact_text(urlunsplit((parts.scheme, host, parts.path, query, "")), secrets)


def redact_json(data: Any, secrets: Iterable[str] = ()) -> Any:
    if isinstance(data, str):
        return redact_text(data, secrets)
    if isinstance(data, list):
        return [redact_json(item, secrets) for item in data]
    if isinstance(data, dict):
        return {
            redact_text(name, secrets): REDACTED
            if isinstance(value, str) and value and name.lower().replace("-", "_") in SECRET_NAMES
            else redact_json(value, secrets)
            for name, value in data.items()
        }
    return data


def redact_bytes(body: bytes, secrets: Iterable[str] = ()) -> bytes:
    """Latin-1 maps every byte to one character, so binary data survives this."""
    return redact_text(body.decode("latin-1"), secrets).encode("latin-1")


def find_secrets(interaction: dict[str, Any]) -> Iterator[str]:
    """Yield the places in a stored interaction that redaction would still change."""
    request, response = interaction["request"], interaction["response"]
    if redact_url(request["url"]) != request["url"]:
        yield "request.url"
    reason = response.get("reason") or ""
    if redact_text(reason) != reason:
        yield "response.reason"
    for side, part in (("request", request), ("response", response)):
        for name, value in (part.get("headers") or {}).items():
            if (name.lower() in PRIVATE_HEADERS and value != REDACTED) or redact_text(value) != value:
                yield f"{side}.headers.{name}"
        body = part.get("body") or {}
        if "base64" in body:
            raw = base64.b64decode(body["base64"])
            if redact_bytes(raw) != raw:
                yield f"{side}.body.base64"
        else:
            yield from _changed(body, f"{side}.body")


def _changed(data: Any, where: str) -> Iterator[str]:
    if isinstance(data, dict):
        for name, value in data.items():
            if redact_text(name) != name:
                yield f"{where} (field name)"
            elif isinstance(value, str):
                if redact_json({name: value}) != {name: value}:
                    yield f"{where}.{name}"
            else:
                yield from _changed(value, f"{where}.{name}")
    elif isinstance(data, list):
        for index, value in enumerate(data):
            yield from _changed(value, f"{where}[{index}]")
    elif isinstance(data, str) and redact_text(data) != data:
        yield where
