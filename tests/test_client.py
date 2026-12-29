from __future__ import annotations

import io
import json
import pickle
import traceback
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

import kantesti
from kantesti import Kantesti
from kantesti._request import poll_interval

from .conftest import BASE, KEY, Driver

FULL = f"{BASE}/api/v12/18-09-2026"
REPORT = {"status": "success", "api_version": "v12", "data": {"parameters": []}}
PENDING = {
    "status": "pending",
    "job_id": "job-1",
    "poll_url": "https://evil.example/api/jobs/job-1",
    "poll_interval_ms": 2000,
}
PDF = b"%PDF-1.4 test"


def finished(response: Any = REPORT, status: int = 200, state: str = "completed") -> dict[str, Any]:
    return {
        "job_id": "job-1",
        "status": state,
        "result": {"http_status": status, "response": response},
    }


@respx.mock
async def test_analyze_submits_once_and_polls(sdk: Driver, sleeps: list[float]) -> None:
    submit = respx.post(f"{FULL}/analyze").respond(202, json=PENDING)
    poll = respx.get(f"{BASE}/api/jobs/job-1").mock(
        side_effect=[
            httpx.Response(200, json={"job_id": "job-1", "status": "running"}),
            httpx.Response(200, json=finished()),
        ]
    )
    client = sdk.client()
    assert await sdk.run(client.blood_tests.analyze(PDF, language="de")) == REPORT
    assert submit.call_count == 1
    assert poll.call_count == 2
    assert sleeps == [2.0]
    request = submit.calls.last.request
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    assert request.headers["X-Async"] == "1"
    assert "X-Zero-Retention" not in request.headers
    body = request.read()
    assert b'name="language"\r\n\r\nde' in body
    assert b'filename="document.pdf"' in body
    assert PDF in body
    assert b"pdf_password" not in body


@respx.mock
async def test_result_without_job(sdk: Driver) -> None:
    respx.post(f"{FULL}/analyze").respond(200, json=REPORT)
    assert await sdk.run(sdk.client().blood_tests.analyze(PDF)) == REPORT


@pytest.mark.parametrize(
    ("report", "path"),
    [
        ("full", "/api/v12/18-09-2026"),
        ("short", "/api/v12/short"),
        ("health", "/api/v12/health-score"),
    ],
)
@respx.mock
async def test_report_types_and_sandbox(sdk: Driver, report: Any, path: str) -> None:
    live = respx.post(f"{BASE}{path}/analyze").respond(200, json=REPORT)
    sandbox = respx.post(f"{BASE}{path}/sandbox").respond(200, json=REPORT)
    await sdk.run(sdk.client().blood_tests.analyze(PDF, report=report))
    assert (live.call_count, sandbox.call_count) == (1, 0)
    await sdk.run(sdk.client(sandbox=True).blood_tests.analyze(PDF, report=report))
    assert (live.call_count, sandbox.call_count) == (1, 1)
    assert "X-Async" not in sandbox.calls.last.request.headers


async def test_unknown_report_type(sdk: Driver) -> None:
    with pytest.raises(ValueError, match="report must be"):
        await sdk.run(sdk.client().blood_tests.analyze(PDF, report="long"))


@respx.mock
async def test_zero_retention(sdk: Driver) -> None:
    route = respx.post(f"{FULL}/analyze").respond(200, json=REPORT)
    await sdk.run(sdk.client().blood_tests.analyze(PDF, zero_retention=True))
    assert route.calls.last.request.headers["X-Zero-Retention"] == "1"
    client = sdk.client(zero_retention=True)
    await sdk.run(client.blood_tests.analyze(PDF))
    assert route.calls.last.request.headers["X-Zero-Retention"] == "1"
    await sdk.run(client.blood_tests.analyze(PDF, zero_retention=False))
    assert "X-Zero-Retention" not in route.calls.last.request.headers


CASES = [
    (
        lambda c: c.blood_tests.analyze_hl7("MSH|", report="short", output="fhir"),
        "/api/v12/hl7/analyze",
        {"message": "MSH|", "report": "short", "output": "fhir"},
    ),
    (
        lambda c: c.blood_tests.analyze_fhir({"resourceType": "Bundle"}, language="tr"),
        "/api/v12/fhir/analyze",
        {
            "resource": {"resourceType": "Bundle"},
            "language": "tr",
            "report": "full",
            "output": "json",
        },
    ),
    (
        lambda c: c.blood_tests.analyze_csv("test,result"),
        "/api/v12/csv/analyze",
        {"message": "test,result", "report": "full", "output": "json"},
    ),
    (
        lambda c: c.trends.analyze([{}, {}, {}]),
        "/api/v1/analytics/trends/analyze",
        {"blood_tests": [{}, {}, {}], "language": "en"},
    ),
    (
        lambda c: c.comparisons.analyze([{}, {}]),
        "/api/v1/bloodtest/comparison/analyze",
        {"blood_tests": [{}, {}], "language": "en"},
    ),
    (
        lambda c: c.nutrition.analyze({"age": 40}, {"parameters": []}, health_goals=["maintain"]),
        "/api/v1/nutrition/diet-plan/analyze",
        {
            "patient": {"age": 40},
            "blood_test": {"parameters": []},
            "language": "en",
            "health_goals": ["maintain"],
        },
    ),
    (
        lambda c: c.family_health.analyze({"age": 40, "gender": "female"}, family_members=[]),
        "/api/v1/family-health/analyze",
        {"patient_data": {"age": 40, "gender": "female"}, "family_members": [], "language": "en"},
    ),
    (
        lambda c: c.body_maps.analyze([{"short_name": "ALT"}], include_image=False),
        "/api/v1/body-map/analyze",
        {"parameters": [{"short_name": "ALT"}], "include_image": False},
    ),
    (
        lambda c: c.blood_age.analyze([{"short_name": "ALB"}], patient={"age": 40}),
        "/api/v1/blood-age/analyze",
        {"parameters": [{"short_name": "ALB"}], "patient": {"age": 40}},
    ),
    (
        lambda c: c.dna.interpret(genotype_text="rs1 AA"),
        "/api/v1/dna-interpretation/analyze",
        {"genotype_text": "rs1 AA", "language": "en"},
    ),
    (
        lambda c: c.dna.blood_report({"a": 1}, {"b": 2}),
        "/api/v1/dna-blood-report/analyze",
        {"dna_report": {"a": 1}, "blood_test": {"b": 2}, "language": "en"},
    ),
    (
        lambda c: c.dna.supplements({"a": 1}, {"diet_type": "vegan"}, use_clinic_catalogue=False),
        "/api/v1/dna-supplements/analyze",
        {
            "dna_report": {"a": 1},
            "answers": {"diet_type": "vegan"},
            "use_clinic_catalogue": False,
            "language": "en",
        },
    ),
]


@pytest.mark.parametrize(("call", "path", "body"), CASES, ids=[case[1] for case in CASES])
@respx.mock
async def test_json_endpoints(sdk: Driver, call: Any, path: str, body: Any) -> None:
    route = respx.post(BASE + path).respond(200, json={"ok": True})
    assert await sdk.run(call(sdk.client())) == {"ok": True}
    assert json.loads(route.calls.last.request.content) == body
    in_sandbox = path.replace(
        "/analyze", "/sandbox/analyze" if "family-health" in path else "/sandbox"
    )
    sandbox = respx.post(BASE + in_sandbox).respond(200, json={"ok": True})
    await sdk.run(call(sdk.client(sandbox=True)))
    assert sandbox.call_count == 1


@respx.mock
async def test_dna_file_and_questionnaire(sdk: Driver) -> None:
    route = respx.post(f"{BASE}/api/v1/dna-interpretation/analyze").respond(200, json={})
    client = sdk.client()
    await sdk.run(client.dna.interpret(("genome.txt", b"rs1\tAA"), patient={"age": 41}))
    body = route.calls.last.request.read()
    assert b'name="patient"\r\n\r\n{"age": 41}' in body
    assert b'filename="genome.txt"' in body
    with pytest.raises(ValueError, match="either file or genotype_text"):
        await sdk.run(client.dna.interpret())
    respx.get(f"{BASE}/api/v1/dna-supplements/questionnaire").respond(200, json={"q": 25})
    assert await sdk.run(client.dna.questionnaire()) == {"q": 25}


async def test_family_health_needs_input(sdk: Driver) -> None:
    with pytest.raises(ValueError, match="family_members"):
        await sdk.run(sdk.client().family_health.analyze({"age": 1, "gender": "male"}))


@respx.mock
async def test_jobs(sdk: Driver) -> None:
    respx.get(f"{BASE}/api/jobs/job-1").respond(200, json=finished())
    client = sdk.client()
    assert await sdk.run(client.jobs.wait("job-1")) == REPORT
    assert (await sdk.run(client.jobs.retrieve(PENDING)))["status"] == "completed"


@respx.mock
async def test_gateway_timeout_goes_on_with_the_job(sdk: Driver) -> None:
    submit = respx.post(f"{FULL}/analyze").respond(504, json={"error": {}, "job_id": "job-1"})
    respx.get(f"{BASE}/api/jobs/job-1").respond(200, json=finished())
    assert await sdk.run(sdk.client().blood_tests.analyze(PDF)) == REPORT
    assert submit.call_count == 1


@respx.mock
async def test_the_answer_may_take_as_long_as_the_timeout(sdk: Driver) -> None:
    route = respx.post(f"{FULL}/analyze").respond(200, json=REPORT)
    await sdk.run(sdk.client().blood_tests.analyze(PDF, timeout=700))
    limits = route.calls.last.request.extensions["timeout"]
    assert (round(limits["read"]), limits["connect"]) == (700, 10.0)


@respx.mock
async def test_job_timeout_keeps_the_job_id(sdk: Driver) -> None:
    respx.post(f"{FULL}/analyze").respond(202, json=PENDING)
    respx.get(f"{BASE}/api/jobs/job-1").respond(200, json={"job_id": "job-1", "status": "running"})
    with pytest.raises(kantesti.JobTimeoutError) as error:
        await sdk.run(sdk.client().blood_tests.analyze(PDF, timeout=1))
    assert error.value.job_id == "job-1"


@respx.mock
async def test_failed_jobs(sdk: Driver) -> None:
    respx.post(f"{FULL}/analyze").respond(202, json=PENDING)
    route = respx.get(f"{BASE}/api/jobs/job-1")
    client = sdk.client()
    route.respond(200, json={"job_id": "job-1", "status": "failed", "result": None, "error": "No"})
    with pytest.raises(kantesti.JobFailedError, match="No") as failed:
        await sdk.run(client.blood_tests.analyze(PDF))
    assert failed.value.job_id == "job-1"
    body = {"error": {"code": "FILE_2001", "message": "Bad file"}}
    route.respond(200, json=finished(body, 400, "failed"))
    with pytest.raises(kantesti.BadRequestError, match="Bad file"):
        await sdk.run(client.blood_tests.analyze(PDF))


@pytest.mark.parametrize("job_id", ["", "../quota/check", "a/b", "a?b", "x" * 201])
async def test_job_id_cannot_change_the_path(sdk: Driver, job_id: str) -> None:
    with pytest.raises(ValueError, match="Not a job ID"):
        await sdk.run(sdk.client().jobs.retrieve(job_id))


@pytest.mark.parametrize(
    ("status", "code", "kind"),
    [
        (400, "VAL_1", kantesti.BadRequestError),
        (401, "AUTH_1005", kantesti.AuthenticationError),
        (403, "AUTH_1006", kantesti.PermissionDeniedError),
        (403, "QUOTA_1101", kantesti.InsufficientCreditsError),
        (429, "QUOTA_1102", kantesti.InsufficientCreditsError),
        (404, None, kantesti.NotFoundError),
        (429, "RATE_1201", kantesti.RateLimitError),
        (500, "PROC_3007", kantesti.InternalServerError),
    ],
)
@respx.mock
async def test_errors(sdk: Driver, status: int, code: Any, kind: Any) -> None:
    body = {"error": {"code": code, "message": "Nope", "details": "Why"}}
    route = respx.post(f"{FULL}/analyze").respond(status, json=body)
    with pytest.raises(kind) as error:
        await sdk.run(sdk.client().blood_tests.analyze(PDF))
    assert route.call_count == 1
    assert (error.value.status_code, error.value.code) == (status, code)
    assert error.value.details == "Why"
    assert KEY not in str(error.value) + repr(error.value)


@respx.mock
async def test_html_and_redirect_answers(sdk: Driver) -> None:
    route = respx.post(f"{FULL}/analyze").respond(502, html="<h1>Bad gateway</h1>")
    with pytest.raises(kantesti.InternalServerError, match="502"):
        await sdk.run(sdk.client().blood_tests.analyze(PDF))
    route.respond(200, html="<h1>Hello</h1>")
    with pytest.raises(kantesti.APIError, match="unexpected answer"):
        await sdk.run(sdk.client().blood_tests.analyze(PDF))
    other = respx.post("https://evil.example/").respond(200, json=REPORT)
    route.respond(307, headers={"Location": "https://evil.example/"})
    with pytest.raises(kantesti.APIStatusError, match="307"):
        await sdk.run(sdk.client().blood_tests.analyze(PDF))
    assert other.call_count == 0


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(500),
        httpx.Response(503),
        httpx.Response(429),
        httpx.ReadTimeout("t"),
        httpx.ReadError("r"),
        httpx.WriteError("w"),
        httpx.RemoteProtocolError("p"),
    ],
    ids=str,
)
@respx.mock
async def test_an_analysis_is_never_sent_twice(sdk: Driver, answer: Any) -> None:
    route = respx.post(f"{FULL}/analyze").mock(side_effect=[answer, answer, answer])
    with pytest.raises(kantesti.APIError):
        await sdk.run(sdk.client().blood_tests.analyze(PDF))
    assert route.call_count == 1


@respx.mock
async def test_an_analysis_is_repeated_when_it_never_started(
    sdk: Driver, sleeps: list[float]
) -> None:
    route = respx.post(f"{FULL}/analyze").mock(
        side_effect=[
            httpx.ConnectError("refused"),
            httpx.Response(429, headers={"Retry-After": "7"}),
            httpx.Response(200, json=REPORT),
        ]
    )
    assert await sdk.run(sdk.client().blood_tests.analyze(io.BytesIO(PDF))) == REPORT
    assert route.call_count == 3
    assert PDF in route.calls.last.request.read()
    assert sleeps[-1] == 7.0


@respx.mock
async def test_retry_limits(sdk: Driver) -> None:
    route = respx.post(f"{FULL}/analyze").respond(429, headers={"Retry-After": "3600"})
    with pytest.raises(kantesti.RateLimitError) as error:
        await sdk.run(sdk.client().blood_tests.analyze(PDF))
    assert (route.call_count, error.value.retry_after) == (1, 3600.0)
    route.mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(kantesti.APIConnectionError):
        await sdk.run(sdk.client(max_retries=0).blood_tests.analyze(PDF))
    assert route.call_count == 2


@respx.mock
async def test_polling_survives_an_outage(sdk: Driver) -> None:
    submit = respx.post(f"{FULL}/analyze").respond(202, json=PENDING)
    poll = respx.get(f"{BASE}/api/jobs/job-1").mock(
        side_effect=[
            httpx.ReadTimeout("t"),
            httpx.ConnectError("offline"),
            httpx.DecodingError("gzip"),
            *[httpx.Response(503)] * 20,
            httpx.Response(429, headers={"Retry-After": "9"}),
            httpx.Response(200, json=finished()),
        ]
    )
    assert await sdk.run(sdk.client().blood_tests.analyze(PDF)) == REPORT
    assert (submit.call_count, poll.call_count) == (1, 25)


@respx.mock
async def test_errors_while_waiting_carry_the_job_id(sdk: Driver) -> None:
    poll = respx.get(f"{BASE}/api/jobs/job-1").respond(503)
    client = sdk.client()
    with pytest.raises(kantesti.JobTimeoutError) as timeout:
        await sdk.run(client.jobs.wait("job-1", timeout=2))
    assert timeout.value.job_id == "job-1"
    for answer in (httpx.Response(404), httpx.Response(200, json=[1])):
        poll.mock(return_value=answer)
        with pytest.raises(kantesti.APIError) as error:
            await sdk.run(client.jobs.wait("job-1"))
        assert error.value.job_id == "job-1"


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan"), "60"])
@respx.mock
async def test_timeouts_are_checked_before_sending(sdk: Driver, timeout: Any) -> None:
    route = respx.post(f"{FULL}/analyze").respond(200, json=REPORT)
    with pytest.raises(ValueError, match="timeout"):
        await sdk.run(sdk.client().blood_tests.analyze(PDF, timeout=timeout))
    with pytest.raises(ValueError, match="timeout"):
        sdk.client(timeout=timeout)
    with pytest.raises(ValueError, match="timeout"):
        sdk.client(timeout=None)
    assert route.call_count == 0


@respx.mock
async def test_the_timeout_is_a_deadline(sdk: Driver) -> None:
    route = respx.post(f"{FULL}/analyze").respond(429, headers={"Retry-After": "30"})
    with pytest.raises(kantesti.RateLimitError):
        await sdk.run(sdk.client().blood_tests.analyze(PDF, timeout=10))
    assert route.call_count == 1
    poll = respx.get(f"{BASE}/api/jobs/job-1").respond(200, json=finished())
    await sdk.run(sdk.client().jobs.wait("job-1", timeout=20))
    assert poll.calls.last.request.extensions["timeout"]["read"] <= 20


@respx.mock
async def test_the_key_is_not_in_traceback_locals(sdk: Driver) -> None:
    respx.post(f"{FULL}/analyze").mock(side_effect=httpx.ReadError("reset"))
    try:
        await sdk.run(sdk.client().blood_tests.analyze(PDF))
    except kantesti.APIConnectionError as error:
        text = "".join(
            traceback.TracebackException.from_exception(error, capture_locals=True).format()
        )
    assert "ReadError" in text
    assert "_secret" not in text


@respx.mock
async def test_login_of_a_custom_http_client_is_not_used(sdk: Driver) -> None:
    route = respx.post(f"{BASE}/api/quota/check").respond(200, json={"data": {}})
    kind = httpx.Client if sdk.kind is Kantesti else httpx.AsyncClient
    client = sdk.client(http_client=kind(auth=("user", "password"), follow_redirects=True))
    await sdk.run(client.account.quota())
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {KEY}"


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(400, json={"error": {"code": 7, "message": "\x1b[2J\nfake log line"}}),
        httpx.Response(200, content=b"[" * 100_000),
        httpx.Response(202, json={"status": "pending", "job_id": "../quota/check"}),
        httpx.Response(202, json={"status": "pending", "job_id": None}),
    ],
    ids=["escape-codes", "deep-json", "path-in-job-id", "no-job-id"],
)
@respx.mock
async def test_hostile_answers_are_api_errors(sdk: Driver, answer: httpx.Response) -> None:
    route = respx.post(f"{FULL}/analyze").mock(return_value=answer)
    with pytest.raises(kantesti.APIError) as error:
        await sdk.run(sdk.client().blood_tests.analyze(PDF))
    assert str(error.value).isprintable()
    assert route.call_count == 1


@pytest.mark.parametrize("interval", [None, "x", float("nan"), -5, 10**400])
def test_poll_interval_stays_in_bounds(interval: Any) -> None:
    assert 1 <= poll_interval({"poll_interval_ms": interval}) <= 15


@respx.mock
async def test_file_names_cannot_add_headers(sdk: Driver) -> None:
    route = respx.post(f"{FULL}/analyze").respond(200, json=REPORT)
    name = "data:image/x\r\nX-Evil: 1\r\n\r\nBODY,.pdf"
    await sdk.run(sdk.client().blood_tests.analyze((name, PDF)))
    body = route.calls.last.request.read()
    assert b"\r\nX-Evil" not in body
    assert b"Content-Type: application/pdf" in body


@respx.mock
async def test_quota(sdk: Driver) -> None:
    data = {"username": "clinic", "remaining_quota": 5, "timestamp": "2026-12-30T00:00:00Z"}
    route = respx.post(f"{BASE}/api/quota/check").mock(
        side_effect=[httpx.Response(502), httpx.Response(200, json={"data": data})]
    )
    assert await sdk.run(sdk.client().account.quota()) == data
    route.mock(return_value=httpx.Response(200, json={}))
    with pytest.raises(kantesti.APIError, match="unexpected"):
        await sdk.run(sdk.client().account.quota())


@respx.mock
async def test_file_inputs(sdk: Driver, tmp_path: Path) -> None:
    route = respx.post(f"{FULL}/analyze").respond(200, json=REPORT)
    client = sdk.client()
    path = tmp_path / "seite 1.png"
    path.write_bytes(b"\x89PNG1")
    with path.open("rb") as opened:
        await sdk.run(client.blood_tests.analyze([path, str(path), opened, ("b.jpg", b"\xff\xd8")]))
    body = route.calls.last.request.read()
    assert body.count(b'name="file"') == 4
    assert body.count(b'filename="seite 1.png"') == 3
    assert b"image/jpeg" in body
    named = io.BytesIO(b"%PDF")
    named.name = "/tmp/tmpbni5404q"
    for content, name in (
        (named, "document.pdf"),
        (b"rs1 AA", "upload.txt"),
        (b"PK\x03\x04", ".zip"),
    ):
        await sdk.run(client.blood_tests.analyze(content))
        assert name.encode() in route.calls.last.request.read()
    for wrong, kind in (
        (b"", ValueError),
        ([], ValueError),
        (tmp_path / "no.pdf", FileNotFoundError),
        (("a.pdf", "b.pdf"), TypeError),
        (io.StringIO("text"), TypeError),
    ):
        with pytest.raises(kind):
            await sdk.run(client.blood_tests.analyze(wrong))
    assert route.call_count == 4


def test_settings(sdk: Driver, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(kantesti.KantestiError, match="No API key"):
        sdk.kind()
    for key in ("sk-123", "kt_live_a\r\nX-Evil: 1", "kt_live_ü"):
        with pytest.raises(kantesti.KantestiError, match="not valid") as error:
            sdk.kind(key)
        assert key not in str(error.value)
    with pytest.raises(kantesti.KantestiError, match="https"):
        sdk.client(base_url="http://api.kantesti.net")
    with pytest.raises(kantesti.KantestiError, match="login"):
        sdk.client(base_url="https://user:pw@api.kantesti.net")
    sdk.client(base_url="http://localhost:8080")
    monkeypatch.setenv("KANTESTI_API_KEY", KEY)
    client = sdk.kind()
    assert KEY not in repr(client) + repr(client._settings) + str(vars(client))


@respx.mock
async def test_closing(sdk: Driver) -> None:
    own = httpx.Client() if sdk.kind is Kantesti else httpx.AsyncClient()
    client = sdk.client(http_client=own)
    await sdk.run(client.close())
    assert not own.is_closed
    client = sdk.client()
    await sdk.run(client.close())
    assert client._http.is_closed


def test_context_manager() -> None:
    with Kantesti(KEY) as client:
        assert not client._http.is_closed
    assert client._http.is_closed


def test_languages() -> None:
    assert len(kantesti.LANGUAGES) == 101
    assert set(kantesti.LANGUAGES) == set(kantesti.LanguageCode.__args__)  # type: ignore[attr-defined]


def test_errors_can_be_pickled() -> None:
    timeout = pickle.loads(pickle.dumps(kantesti.JobTimeoutError("job-1", 5)))
    assert (type(timeout), timeout.job_id) == (kantesti.JobTimeoutError, "job-1")
    status = pickle.loads(pickle.dumps(kantesti.NotFoundError("404: No", status_code=404)))
    assert (str(status), status.status_code) == ("404: No", 404)
