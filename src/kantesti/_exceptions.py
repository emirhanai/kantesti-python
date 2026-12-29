from __future__ import annotations

import re
from typing import Any, Mapping, Optional

import httpx

__all__ = [
    "APIConnectionError",
    "APIError",
    "APIStatusError",
    "APITimeoutError",
    "AuthenticationError",
    "BadRequestError",
    "InsufficientCreditsError",
    "InternalServerError",
    "JobFailedError",
    "JobTimeoutError",
    "KantestiError",
    "NotFoundError",
    "PermissionDeniedError",
    "RateLimitError",
]


def _restore(cls: type[KantestiError], args: tuple[Any, ...], state: dict[str, Any]) -> Any:
    error = cls.__new__(cls, *args)
    error.args = args
    error.__dict__.update(state)
    return error


class KantestiError(Exception):
    """Base class of every error this library raises."""

    def __reduce__(self) -> Any:  # lets errors travel between processes
        return _restore, (type(self), self.args, self.__dict__)


class APIError(KantestiError):
    """Something went wrong while talking to the API."""

    message: str
    job_id: Optional[str] = None
    """The analysis this error belongs to, when it is known."""

    def __init__(self, message: str) -> None:
        # Text from outside must not reach a terminal or a log with control characters in it.
        self.message = re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", message)
        super().__init__(self.message)


class APIConnectionError(APIError):
    """The API could not be reached."""

    def __init__(self, message: str = "Connection error.") -> None:
        super().__init__(message)


class APITimeoutError(APIConnectionError):
    """There was no answer within ``timeout``."""

    def __init__(self, message: str = "Request timed out.") -> None:
        super().__init__(message)


class APIStatusError(APIError):
    """The API answered with an error."""

    status_code: int
    """HTTP status of the answer."""
    code: Optional[str]
    """Kantesti error code, for example ``AUTH_1005``."""
    details: Optional[Any]
    """Further details, when the API sends any."""
    body: Any
    """The decoded answer."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int,
        code: Optional[str] = None,
        details: Optional[Any] = None,
        body: Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.details = details
        self.body = body


class BadRequestError(APIStatusError):
    """400, 413, 415 or 422: the request is not valid."""


class AuthenticationError(APIStatusError):
    """401: the API key is missing or not valid."""


class PermissionDeniedError(APIStatusError):
    """403: the API key may not make this call."""


class InsufficientCreditsError(APIStatusError):
    """The account has no credits left."""


class NotFoundError(APIStatusError):
    """404: the resource does not exist, or no longer exists."""


class RateLimitError(APIStatusError):
    """429: too many requests."""

    retry_after: Optional[float] = None
    """Seconds to wait before the next request, when the API sends it."""


class InternalServerError(APIStatusError):
    """5xx: the API could not process the request."""


class JobFailedError(APIStatusError):
    """The analysis ended without a result and without an error of its own."""


class JobTimeoutError(APITimeoutError):
    """The analysis did not finish within ``timeout``. It keeps running on the server."""

    def __init__(self, job_id: str, timeout: float) -> None:
        super().__init__(
            f"Job {job_id} did not finish within {timeout:g} seconds. "
            f"It is still running: fetch it later with client.jobs.wait({job_id!r})."
        )
        self.job_id = job_id


def parse_retry_after(headers: Mapping[str, str]) -> Optional[float]:
    try:
        value = float(headers.get("retry-after", ""))
    except ValueError:
        return None
    return value if 0 <= value < float("inf") else None


def _class_for(status_code: int, code: Optional[str]) -> type[APIStatusError]:
    if code and code.startswith("QUOTA_"):
        return InsufficientCreditsError
    if status_code == 401:
        return AuthenticationError
    if status_code == 403:
        return PermissionDeniedError
    if status_code == 404:
        return NotFoundError
    if status_code == 429:
        return RateLimitError
    if status_code >= 500:
        return InternalServerError
    return BadRequestError if status_code >= 400 else APIStatusError


def status_error(status_code: int, body: Any, headers: Mapping[str, str]) -> APIStatusError:
    """Build the exception for an error answer."""
    error = body.get("error") if isinstance(body, dict) else None
    code = details = None
    message = ""
    if isinstance(error, dict):
        code = error.get("code") if isinstance(error.get("code"), str) else None
        details = error.get("details")
        message = str(error.get("message") or "")
    elif isinstance(error, str):
        message = error
    if not message and isinstance(body, dict):
        message = str(body.get("message") or "")
    if not message:
        message = httpx.codes.get_reason_phrase(status_code) or "Unknown error"
    text = f"{status_code} {code}: {message}" if code else f"{status_code}: {message}"
    err = _class_for(status_code, code)(
        text, status_code=status_code, code=code, details=details, body=body
    )
    if isinstance(err, RateLimitError):
        err.retry_after = parse_retry_after(headers)
    return err
