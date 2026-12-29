"""Everything the two clients share: settings, request building, retry rules."""

from __future__ import annotations

import math
import os
import platform
import random
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Mapping, Optional, Union
from urllib.parse import urlsplit

import httpx

from ._exceptions import (
    APIError,
    APIStatusError,
    JobFailedError,
    KantestiError,
    parse_retry_after,
    status_error,
)
from ._files import FileInputs, to_parts
from ._version import __version__

DEFAULT_BASE_URL = "https://api.kantesti.net"
DEFAULT_TIMEOUT = 900.0
DEFAULT_MAX_RETRIES = 2
CONNECT_TIMEOUT = 10.0
READ_TIMEOUT = 60.0
MAX_RETRY_WAIT = 60.0

_JOB_ID = re.compile(r"[A-Za-z0-9_-]{1,200}")
_KEY = re.compile(r"kt_[\x21-\x7e]+")
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


@dataclass(frozen=True)
class Settings:
    api_key: str = field(repr=False)
    base_url: str
    timeout: float
    max_retries: int
    sandbox: bool
    zero_retention: bool


@dataclass
class Request:
    method: str
    path: str
    json: Optional[Any] = None
    data: Optional[Dict[str, str]] = None
    files: Optional[FileInputs] = None
    idempotent: bool = False
    """True when sending the request twice does no harm."""
    deadline: float = math.inf
    """``time.monotonic()`` value after which no attempt starts."""
    max_timeout: float = READ_TIMEOUT
    retry: bool = True


def make_settings(
    *,
    api_key: Optional[str],
    base_url: Optional[str],
    timeout: float,
    max_retries: int,
    sandbox: bool,
    zero_retention: bool,
) -> Settings:
    key = (api_key if api_key is not None else os.environ.get("KANTESTI_API_KEY", "")).strip()
    if not key:
        raise KantestiError(
            "No API key. Pass api_key=... or set the KANTESTI_API_KEY environment variable."
        )
    if not _KEY.fullmatch(key):
        raise KantestiError("The API key is not valid. Kantesti API keys start with 'kt_'.")
    url = (base_url or DEFAULT_BASE_URL).rstrip("/")
    parts = urlsplit(url)
    if parts.username is not None:
        raise KantestiError("base_url must not contain a login.")
    if parts.scheme != "https" and parts.hostname not in _LOCAL_HOSTS:
        raise KantestiError("base_url must use https.")
    check_timeout(timeout)
    if max_retries < 0:
        raise ValueError("max_retries must be 0 or more.")
    return Settings(key, url, timeout, max_retries, sandbox, zero_retention)


def check_timeout(seconds: float) -> float:
    if isinstance(seconds, (int, float)) and 0 < seconds < math.inf:
        return seconds
    raise ValueError(f"timeout must be a number of seconds above 0, not {seconds!r}.")


def compact(**fields: Any) -> Dict[str, Any]:
    """The given fields without those that are None."""
    return {name: value for name, value in fields.items() if value is not None}


def build(settings: Settings, request: Request, headers: Mapping[str, str]) -> Dict[str, Any]:
    """Keyword arguments for ``httpx.Client.build_request``."""
    # httpx.Headers hides the key when a traceback prints local variables.
    all_headers = httpx.Headers(
        {
            "Authorization": f"Bearer {settings.api_key}",
            "Accept": "application/json",
            "User-Agent": f"kantesti-python/{__version__} (python {platform.python_version()})",
            **headers,
        }
    )
    kwargs: Dict[str, Any] = {
        "method": request.method,
        "url": settings.base_url + request.path,
        "headers": all_headers,
        "auth": None,
        "follow_redirects": False,
    }
    if request.files is not None:
        kwargs["files"] = to_parts(request.files)
        kwargs["data"] = request.data or {}
    elif request.json is not None:
        kwargs["json"] = request.json
    return kwargs


def http_timeout(request: Request, now: float) -> httpx.Timeout:
    seconds = min(request.max_timeout, max(request.deadline - now, 1.0))
    return httpx.Timeout(seconds, connect=min(seconds, CONNECT_TIMEOUT))


def analysis_path(path: str, sandbox: bool) -> str:
    if not sandbox:
        return f"{path}/analyze"
    return f"{path}/sandbox/analyze" if path.endswith("/family-health") else f"{path}/sandbox"


def is_job_id(value: Any) -> bool:
    return isinstance(value, str) and _JOB_ID.fullmatch(value) is not None


def job_path(job_id: str) -> str:
    if not is_job_id(job_id):
        raise ValueError(f"Not a job ID: {job_id!r}")
    return f"/api/jobs/{job_id}"


def job_id_of(job: Union[str, Mapping[str, Any]]) -> str:
    return job if isinstance(job, str) else str(job["job_id"])


def decode(response: httpx.Response) -> Dict[str, Any]:
    """The JSON object of a good answer; raises for every other one."""
    try:
        body = response.json()
    except (ValueError, RecursionError):
        body = None
    if not response.is_success:
        raise status_error(response.status_code, body, response.headers)
    if not isinstance(body, dict):
        raise APIError(f"The API sent an unexpected answer (HTTP {response.status_code}).")
    return body


def backoff(attempt: int) -> float:
    delay: float = min(0.5 * 2**attempt, 8.0)
    return delay * (0.75 + random.random() / 4)


def retry_delay(request: Request, response: httpx.Response, attempt: int) -> Optional[float]:
    """Seconds until the next attempt, or None when the answer is final.

    A request that starts an analysis is only repeated when the API turned it away
    before any work was done: 429 with a Retry-After header.
    """
    if response.status_code == 429:
        wait = parse_retry_after(response.headers)
        if wait is not None:
            return max(wait, 0.1) if wait <= MAX_RETRY_WAIT else None
        return backoff(attempt) if request.idempotent else None
    if request.idempotent and response.status_code >= 500:
        return backoff(attempt)
    return None


def may_retry(request: Request, error: httpx.RequestError) -> bool:
    """A request that never left the machine can always be sent again."""
    return request.idempotent or isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout))


def running_job(error: APIStatusError) -> Optional[Mapping[str, Any]]:
    """The job in a 504 answer: the analysis goes on and its result can still be read."""
    body = error.body
    if error.status_code == 504 and isinstance(body, dict) and body.get("job_id"):
        return body
    return None


def poll_interval(body: Mapping[str, Any]) -> float:
    try:
        seconds = float(body.get("poll_interval_ms") or 3000) / 1000
    except (TypeError, ValueError, OverflowError):
        seconds = 3.0
    return max(1.0, min(15.0, seconds))  # in this order NaN becomes 15


def job_result(job: Mapping[str, Any]) -> Dict[str, Any]:
    """The report of a finished job; raises when the job failed."""
    result = job.get("result")
    status, body = 200, result
    if isinstance(result, dict) and "response" in result:
        status, body = result.get("http_status") or 200, result["response"]
    if isinstance(status, int) and status >= 400:
        raise status_error(status, body, {})
    if job.get("status") == "failed" or not isinstance(body, dict):
        message = str(job.get("error") or "The analysis ended without a result.")
        raise JobFailedError(message, status_code=500, body=dict(job))
    return body
