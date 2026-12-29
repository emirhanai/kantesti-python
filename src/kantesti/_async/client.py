from __future__ import annotations

import asyncio
import itertools
import time
from types import TracebackType
from typing import Any, Dict, Mapping, Optional

import httpx
from typing_extensions import Self

from .._exceptions import APIConnectionError, APIError, APIStatusError, APITimeoutError
from .._request import (
    DEFAULT_MAX_RETRIES,
    DEFAULT_TIMEOUT,
    Request,
    analysis_path,
    backoff,
    build,
    check_timeout,
    decode,
    http_timeout,
    is_job_id,
    make_settings,
    may_retry,
    retry_delay,
    running_job,
)
from .resources import (
    AsyncAccount,
    AsyncBloodAge,
    AsyncBloodTests,
    AsyncBodyMaps,
    AsyncComparisons,
    AsyncDna,
    AsyncFamilyHealth,
    AsyncJobs,
    AsyncNutrition,
    AsyncTrends,
)

__all__ = ["AsyncKantesti"]


class AsyncKantesti:
    """Asynchronous client for the Kantesti API.

    Args:
        api_key: Your API key. Defaults to the ``KANTESTI_API_KEY`` environment variable.
        sandbox: Send every analysis to the sandbox. It returns sample data and is free.
        zero_retention: Ask the API to delete each result as soon as it was delivered.
        timeout: Seconds to wait for an analysis to finish.
        max_retries: How often a failed request is repeated when that is safe.
        base_url: Address of the API.
        http_client: Your own ``httpx.AsyncClient``, for example with a proxy. You close it.
    """

    blood_tests: AsyncBloodTests
    trends: AsyncTrends
    comparisons: AsyncComparisons
    nutrition: AsyncNutrition
    family_health: AsyncFamilyHealth
    body_maps: AsyncBodyMaps
    blood_age: AsyncBloodAge
    dna: AsyncDna
    jobs: AsyncJobs
    account: AsyncAccount

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        sandbox: bool = False,
        zero_retention: bool = False,
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        base_url: Optional[str] = None,
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self._settings = make_settings(
            api_key=api_key,
            base_url=base_url,
            timeout=timeout,
            max_retries=max_retries,
            sandbox=sandbox,
            zero_retention=zero_retention,
        )
        self._owns_http = http_client is None
        self._http = http_client or httpx.AsyncClient()

        self.blood_tests = AsyncBloodTests(self)
        self.trends = AsyncTrends(self)
        self.comparisons = AsyncComparisons(self)
        self.nutrition = AsyncNutrition(self)
        self.family_health = AsyncFamilyHealth(self)
        self.body_maps = AsyncBodyMaps(self)
        self.blood_age = AsyncBloodAge(self)
        self.dna = AsyncDna(self)
        self.jobs = AsyncJobs(self)
        self.account = AsyncAccount(self)

    def __repr__(self) -> str:
        settings = self._settings
        return f"{type(self).__name__}(base_url={settings.base_url!r}, sandbox={settings.sandbox})"

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: Optional[type[BaseException]],
        exc: Optional[BaseException],
        traceback: Optional[TracebackType],
    ) -> None:
        await self.close()

    async def close(self) -> None:
        """Close the connections."""
        if self._owns_http:
            await self._http.aclose()

    async def _request(
        self, request: Request, headers: Optional[Mapping[str, str]] = None
    ) -> Dict[str, Any]:
        prepared = build(self._settings, request, headers or {})
        retries = self._settings.max_retries if request.retry else 0
        for attempt in itertools.count():
            delay: Optional[float] = None
            try:
                response = await self._http.request(
                    **prepared, timeout=http_timeout(request, time.monotonic())
                )
            except httpx.RequestError as error:
                if may_retry(request, error):
                    delay = backoff(attempt)
                if not self._goes_on(request, delay, attempt < retries):
                    if isinstance(error, httpx.TimeoutException):
                        raise APITimeoutError() from error
                    raise APIConnectionError(f"Connection error: {error}") from error
            else:
                delay = retry_delay(request, response, attempt)
                if not self._goes_on(request, delay, attempt < retries):
                    return decode(response)
            await asyncio.sleep(delay or 0)
        raise AssertionError  # pragma: no cover

    @staticmethod
    def _goes_on(request: Request, delay: Optional[float], retries_left: bool) -> bool:
        return retries_left and delay is not None and time.monotonic() + delay < request.deadline

    async def _analyze(
        self,
        request: Request,
        *,
        zero_retention: Optional[bool] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        settings = self._settings
        request.path = analysis_path(request.path, settings.sandbox)
        limit = settings.timeout if timeout is None else check_timeout(timeout)
        request.deadline = time.monotonic() + limit
        request.max_timeout = limit
        if settings.sandbox:
            return await self._request(request)
        headers = {"X-Async": "1"}
        if settings.zero_retention if zero_retention is None else zero_retention:
            headers["X-Zero-Retention"] = "1"
        try:
            body = await self._request(request, headers)
        except APIStatusError as error:
            job = running_job(error)
            if job is None:
                raise
            body = {**job, "status": "pending"}
        if body.get("status") == "pending" and "job_id" in body:
            if not is_job_id(body["job_id"]):
                raise APIError("The API sent an unexpected answer (job ID).")
            return await self.jobs._wait(body, request.deadline, limit)
        return body
