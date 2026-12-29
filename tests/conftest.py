from __future__ import annotations

import inspect
from typing import Any

import pytest

from kantesti import AsyncKantesti, Kantesti

BASE = "https://api.test"
KEY = "kt_live_abcdefgh_secret"


class Driver:
    """Runs the same test against the synchronous and the asynchronous client."""

    def __init__(self, kind: type) -> None:
        self.kind = kind

    def client(self, **options: Any) -> Any:
        return self.kind(**{"api_key": KEY, "base_url": BASE, **options})

    async def run(self, value: Any) -> Any:
        return await value if inspect.isawaitable(value) else value


@pytest.fixture(params=[Kantesti, AsyncKantesti], ids=["sync", "async"])
def sdk(request: pytest.FixtureRequest) -> Driver:
    return Driver(request.param)


@pytest.fixture(autouse=True)
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """No test waits; the requested pauses are recorded."""
    calls: list[float] = []

    async def fake_async(seconds: float) -> None:
        calls.append(seconds)

    monkeypatch.setattr("time.sleep", calls.append)
    monkeypatch.setattr("asyncio.sleep", fake_async)
    monkeypatch.delenv("KANTESTI_API_KEY", raising=False)
    return calls
