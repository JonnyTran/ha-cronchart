"""One HTTP request and one jq run, plus scrubbing of connection secrets."""

import asyncio
import base64
import json
import math
import re
import time
from contextlib import suppress
from datetime import UTC
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote, quote_plus, unquote

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_HEADERS,
    CONF_PARAMS,
    CONF_PASSWORD,
    CONF_URL,
    CONF_USERNAME,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from yarl import URL

MAX_BYTES = 10 * 1024 * 1024
JQ_TIMEOUT = 5
JQ_SHELL = 'ulimit -c 0; ulimit -v 262144; exec /usr/bin/jq -c "$1"'
JQ_PREFIX = "def env: {}; {} as $ENV |\n"
REDACTED = "**REDACTED**"


class FetchError(HomeAssistantError):
    """A message that is safe to show once scrubbed."""


class RateLimited(FetchError):
    """HTTP 429; retry_after is in seconds, or None if the server gave none."""

    def __init__(self, message: str, retry_after: float | None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class JqSyntaxError(FetchError):
    """The chart's jq program does not compile."""


def _retry_after(value: str) -> float | None:
    if re.fullmatch(r"\s*[0-9]+\s*", value):
        return float(value)
    try:
        when = parsedate_to_datetime(value)
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        return max(0.0, when.timestamp() - time.time())
    except (ValueError, TypeError, OverflowError):
        return None


def _basic(data) -> str:
    return base64.b64encode(
        f"{data[CONF_USERNAME]}:{data[CONF_PASSWORD]}".encode()
    ).decode()


def _variants(secret: str):
    encoded = [
        quote(secret),
        quote(secret, safe=""),
        quote_plus(secret),
        URL.build(path="/", query={"k": secret}).raw_query_string[2:],
    ]
    yield secret
    yield repr(secret)[1:-1]
    yield from encoded
    yield from (re.sub("%[0-9A-F]{2}", lambda m: m[0].lower(), e) for e in encoded)
    for ascii_only in (True, False):
        escaped = json.dumps(secret, ensure_ascii=ascii_only)[1:-1]
        yield escaped
        yield escaped.replace("/", "\\/")


def scrubber(entries: list[ConfigEntry]):
    """Return a function that redacts these connections' secrets and makes JSON safe."""
    secrets = []
    for data in (entry.data for entry in entries):
        headers = data[CONF_HEADERS].values()
        secrets += [*headers, *data[CONF_PARAMS].values()]
        secrets += [data[CONF_USERNAME], data[CONF_PASSWORD]]
        # APIs echo the token without its "Bearer " scheme
        secrets += [v.partition(" ")[2].strip() for v in headers]
        if data[CONF_USERNAME] or data[CONF_PASSWORD]:
            secrets.append(_basic(data))
    # shortcut: secrets under 4 characters are not scrubbed (a param v=2 would
    # corrupt all output); lower the floor only if real keys are that short.
    needles = {v for s in secrets if len(s) >= 4 for v in _variants(s)}
    pattern = re.compile(
        "|".join(map(re.escape, sorted(needles, key=len, reverse=True))) or "(?!)"
    )

    def scrub(value):
        if isinstance(value, str):
            # lone surrogates would make the websocket message unserializable
            return pattern.sub(REDACTED, value).encode(errors="replace").decode()
        if isinstance(value, dict):
            return {scrub(str(k)): scrub(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [scrub(v) for v in value]
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if isinstance(value, float) and not math.isfinite(value):
                return None
            if pattern.search(str(value)):
                return REDACTED
            if isinstance(value, int) and not -(2**63) <= value < 2**64:
                return str(value)
        return value

    return scrub


def build_url(base: str, resource: str) -> URL:
    """Join a chart's resource below the connection's base path."""
    decoded = resource
    while (once := unquote(decoded)) != decoded:
        decoded = once
    if (
        re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:|//", decoded)
        or set("?#") & set(resource)
        or "\\" in decoded
        or any(c <= " " for c in resource)
        or any(s.partition(";")[0] in (".", "..") for s in decoded.split("/"))
    ):
        raise FetchError(
            "'resource' must be a path below the connection URL: no scheme, host, "
            "query, fragment, backslash, space or dot segments"
        )
    root = URL(base)
    url = URL(f"{base.rstrip('/')}/{resource.lstrip('/')}")
    if url.origin() != root.origin() or not url.raw_path.startswith(
        root.raw_path.rstrip("/") + "/"
    ):
        raise FetchError("'resource' leaves the connection URL")
    return url


def merge(data, headers: dict, params: dict) -> tuple[dict, dict]:
    """Add the connection's headers, params and basic auth; they win."""
    own = dict(data[CONF_HEADERS])
    if data[CONF_USERNAME] or data[CONF_PASSWORD]:
        own["Authorization"] = f"Basic {_basic(data)}"
    taken = {k.lower() for k in own}
    return (
        {k: v for k, v in headers.items() if k.lower() not in taken} | own,
        params | data[CONF_PARAMS],
    )


async def request(
    hass: HomeAssistant,
    entry: ConfigEntry,
    method: str,
    resource: str,
    *,
    headers: dict,
    params: dict,
    payload: dict | str | None,
    timeout: float,
):
    """Send one request and return the decoded JSON response."""
    url = build_url(entry.data[CONF_URL], resource)
    path = url.raw_path
    headers, params = merge(entry.data, headers, params)
    body = bytearray()
    try:
        async with async_get_clientsession(hass).request(
            method,
            url,
            headers={k: str(v) for k, v in headers.items()},
            params=params,
            json=payload if isinstance(payload, dict) else None,
            data=payload if isinstance(payload, str) else None,
            timeout=aiohttp.ClientTimeout(total=timeout),
            allow_redirects=False,
        ) as response:
            status = response.status
            if 300 <= status < 400:
                target = response.headers.get("Location", "(no Location)")
                raise FetchError(
                    f"HTTP {status} redirect from {path} refused, new URL: {target}"
                )
            if status == 401:
                entry.async_start_reauth(hass)
                raise FetchError(f"HTTP 401 from {path}: reauthentication started")
            if status == 429:
                after = response.headers.get("Retry-After", "not given")
                raise RateLimited(
                    f"HTTP 429 from {path}, Retry-After: {after}",
                    _retry_after(after),
                )
            if not 200 <= status < 300:
                raise FetchError(f"HTTP {status} from {path}")
            async for chunk in response.content.iter_chunked(65536):
                body += chunk
                if len(body) > MAX_BYTES:
                    raise FetchError(f"response from {path} is over 10 MB")
    except TimeoutError:
        raise FetchError(f"request to {path} timed out after {timeout} s") from None
    except (aiohttp.ClientError, OSError, ValueError, TypeError) as err:
        # str(err) can hold the URL with its query or a header value
        raise FetchError(f"request to {path} failed: {type(err).__name__}") from None
    try:
        return await hass.async_add_executor_job(json.loads, body)
    except (ValueError, RecursionError):
        raise FetchError(f"response from {path} is not JSON") from None


async def _read(stream: asyncio.StreamReader, keep: int) -> bytes:
    out = bytearray()
    while chunk := await stream.read(65536):
        out += chunk[: keep - len(out)]
    return bytes(out)


async def _feed(stdin: asyncio.StreamWriter, data: bytes) -> None:
    with suppress(BrokenPipeError, ConnectionResetError):
        stdin.write(data)
        await stdin.drain()
    stdin.close()


async def run_jq(hass: HomeAssistant, program: str, records: Any) -> list:
    """Run a chart's jq program over the records, or the whole response, in a confined subprocess."""
    data = await hass.async_add_executor_job(lambda: json.dumps(records).encode())
    try:
        proc = await asyncio.create_subprocess_exec(
            "/bin/sh",
            "-c",
            JQ_SHELL,
            "sh",
            JQ_PREFIX + program,
            env={},
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except (OSError, ValueError) as err:
        raise FetchError(f"cannot start jq: {type(err).__name__}") from None
    tasks = [
        asyncio.create_task(_feed(proc.stdin, data)),
        asyncio.create_task(_read(proc.stderr, 2000)),
    ]
    out = bytearray()
    try:
        async with asyncio.timeout(JQ_TIMEOUT):
            while chunk := await proc.stdout.read(65536):
                out += chunk
                if len(out) > MAX_BYTES:
                    raise FetchError("jq output is over 10 MB")
            _, errors = await asyncio.gather(*tasks)
            code = await proc.wait()
    except TimeoutError:
        raise FetchError(f"jq did not finish within {JQ_TIMEOUT} s") from None
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if proc.returncode is None:
            with suppress(ProcessLookupError):
                proc.kill()
            # communicate() drains the pipes; wait() alone can hang on a full one
            await proc.communicate()
    if code == 3:
        raise JqSyntaxError(f"jq syntax error: {errors.decode(errors='replace')}")
    if code:
        # runtime messages quote response data, so they are not shown
        raise FetchError(
            f"jq failed (exit {code}): runtime error or over the 256 MB memory "
            "limit; preview without 'jq' to see the records"
        )
    try:
        result = await hass.async_add_executor_job(json.loads, out)
    except (ValueError, RecursionError):
        raise FetchError("jq must output one list of records") from None
    if not isinstance(result, list):
        raise FetchError("jq must output one list of records")
    return result
