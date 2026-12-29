from __future__ import annotations

import asyncio
import json
import time
from typing import TYPE_CHECKING, Any, Mapping, Optional, Sequence, Union, cast, overload

from typing_extensions import Literal

from .._exceptions import (
    APIConnectionError,
    APIError,
    InternalServerError,
    JobTimeoutError,
    RateLimitError,
)
from .._files import FileInputs
from .._languages import Language
from .._request import (
    Request,
    check_timeout,
    compact,
    job_id_of,
    job_path,
    job_result,
    poll_interval,
)
from .._types import (
    BloodTestReport,
    Job,
    JsonMapping,
    OutputFormat,
    ParameterInput,
    Quota,
    Report,
    ReportType,
)

if TYPE_CHECKING:
    from .client import AsyncKantesti

_REPORT_PATHS = {
    "full": "/api/v12/18-09-2026",
    "short": "/api/v12/short",
    "health": "/api/v12/health-score",
}


class _Resource:
    def __init__(self, client: AsyncKantesti) -> None:
        self._client = client


def _upload(
    file: FileInputs, language: Language, report: ReportType, pdf_password: Optional[str]
) -> Request:
    if report not in _REPORT_PATHS:
        raise ValueError(f"report must be one of {', '.join(_REPORT_PATHS)}, not {report!r}.")
    return Request(
        "POST",
        _REPORT_PATHS[report],
        files=file,
        data=compact(language=language, pdf_password=pdf_password),
    )


class AsyncBloodTests(_Resource):
    @overload
    async def analyze(
        self,
        file: FileInputs,
        *,
        language: Language = ...,
        report: Literal["full"] = ...,
        pdf_password: Optional[str] = ...,
        zero_retention: Optional[bool] = ...,
        timeout: Optional[float] = ...,
    ) -> BloodTestReport: ...

    @overload
    async def analyze(
        self,
        file: FileInputs,
        *,
        language: Language = ...,
        report: Literal["short", "health"],
        pdf_password: Optional[str] = ...,
        zero_retention: Optional[bool] = ...,
        timeout: Optional[float] = ...,
    ) -> Report: ...

    async def analyze(
        self,
        file: FileInputs,
        *,
        language: Language = "en",
        report: ReportType = "full",
        pdf_password: Optional[str] = None,
        zero_retention: Optional[bool] = None,
        timeout: Optional[float] = None,
    ) -> Any:
        """Analyze a laboratory report and wait for the result.

        Args:
            file: A PDF or image: path, bytes, open binary file or ``(name, content)``.
                Pass a list to send several pages of one report as images.
            language: Language of the report, for example ``"de"``.
            report: ``"full"``, ``"short"`` or ``"health"`` (with a health score).
            pdf_password: Password of an encrypted PDF.
            zero_retention: Overrides the setting of the client.
            timeout: Overrides the setting of the client, in seconds.
        """
        return await self._client._analyze(
            _upload(file, language, report, pdf_password),
            zero_retention=zero_retention,
            timeout=timeout,
        )

    async def analyze_hl7(
        self,
        message: str,
        *,
        language: Optional[Language] = None,
        report: ReportType = "full",
        output: OutputFormat = "json",
        zero_retention: Optional[bool] = None,
        timeout: Optional[float] = None,
    ) -> Report:
        """Analyze an HL7 v2 message. ``output="fhir"`` adds a FHIR R4 Bundle as ``data.fhir``."""
        return await self._structured(
            "hl7", {"message": message}, language, report, output, zero_retention, timeout
        )

    async def analyze_fhir(
        self,
        resource: JsonMapping,
        *,
        language: Optional[Language] = None,
        report: ReportType = "full",
        output: OutputFormat = "json",
        zero_retention: Optional[bool] = None,
        timeout: Optional[float] = None,
    ) -> Report:
        """Analyze a FHIR R4 Bundle, DiagnosticReport or Observation."""
        return await self._structured(
            "fhir", {"resource": resource}, language, report, output, zero_retention, timeout
        )

    async def analyze_csv(
        self,
        content: str,
        *,
        language: Optional[Language] = None,
        report: ReportType = "full",
        output: OutputFormat = "json",
        zero_retention: Optional[bool] = None,
        timeout: Optional[float] = None,
    ) -> Report:
        """Analyze the text of a CSV result file."""
        return await self._structured(
            "csv", {"message": content}, language, report, output, zero_retention, timeout
        )

    async def _structured(
        self,
        source: str,
        body: JsonMapping,
        language: Optional[Language],
        report: ReportType,
        output: OutputFormat,
        zero_retention: Optional[bool],
        timeout: Optional[float],
    ) -> Report:
        payload = {**body, **compact(language=language, report=report, output=output)}
        return await self._client._analyze(
            Request("POST", f"/api/v12/{source}", json=payload),
            zero_retention=zero_retention,
            timeout=timeout,
        )


class _JsonResource(_Resource):
    async def _post(
        self,
        path: str,
        zero_retention: Optional[bool],
        timeout: Optional[float],
        /,
        **fields: Any,
    ) -> Report:
        return await self._client._analyze(
            Request("POST", path, json=compact(**fields)),
            zero_retention=zero_retention,
            timeout=timeout,
        )


class AsyncTrends(_JsonResource):
    async def analyze(
        self,
        blood_tests: Sequence[JsonMapping],
        *,
        language: Language = "en",
        zero_retention: Optional[bool] = None,
        timeout: Optional[float] = None,
    ) -> Report:
        """Analyze how the values of 3 to 50 blood tests of one patient develop."""
        return await self._post(
            "/api/v1/analytics/trends",
            zero_retention,
            timeout,
            blood_tests=list(blood_tests),
            language=language,
        )


class AsyncComparisons(_JsonResource):
    async def analyze(
        self,
        blood_tests: Sequence[JsonMapping],
        *,
        language: Language = "en",
        zero_retention: Optional[bool] = None,
        timeout: Optional[float] = None,
    ) -> Report:
        """Compare 2 to 20 blood tests of one patient."""
        return await self._post(
            "/api/v1/bloodtest/comparison",
            zero_retention,
            timeout,
            blood_tests=list(blood_tests),
            language=language,
        )


class AsyncNutrition(_JsonResource):
    async def analyze(
        self,
        patient: JsonMapping,
        blood_test: JsonMapping,
        *,
        language: Language = "en",
        health_goals: Optional[Sequence[str]] = None,
        dietary_restrictions: Optional[Sequence[str]] = None,
        zero_retention: Optional[bool] = None,
        timeout: Optional[float] = None,
    ) -> Report:
        """Create a nutrition plan from a blood test."""
        return await self._post(
            "/api/v1/nutrition/diet-plan",
            zero_retention,
            timeout,
            patient=patient,
            blood_test=blood_test,
            language=language,
            health_goals=health_goals,
            dietary_restrictions=dietary_restrictions,
        )


class AsyncFamilyHealth(_JsonResource):
    async def analyze(
        self,
        patient_data: JsonMapping,
        *,
        family_members: Optional[Sequence[JsonMapping]] = None,
        health_profile: Optional[JsonMapping] = None,
        blood_test_data: Optional[Sequence[JsonMapping]] = None,
        language: Language = "en",
        zero_retention: Optional[bool] = None,
        timeout: Optional[float] = None,
    ) -> Report:
        """Assess family health risks. Needs ``family_members`` or ``health_profile``.

        Every language except Cebuano (``ceb``).
        """
        if family_members is None and health_profile is None:
            raise ValueError("Pass family_members, health_profile or both.")
        return await self._post(
            "/api/v1/family-health",
            zero_retention,
            timeout,
            patient_data=patient_data,
            family_members=family_members,
            health_profile=health_profile,
            blood_test_data=blood_test_data,
            language=language,
        )


class AsyncBodyMaps(_JsonResource):
    async def analyze(
        self,
        parameters: Sequence[Union[ParameterInput, JsonMapping]],
        *,
        interpretation: Optional[Sequence[JsonMapping]] = None,
        ai_assist: Optional[bool] = None,
        include_image: Optional[bool] = None,
        image_wait: Optional[int] = None,
    ) -> Report:
        """Map results outside their range onto regions of the body."""
        return await self._post(
            "/api/v1/body-map",
            None,
            None,
            parameters=list(parameters),
            interpretation=interpretation,
            ai_assist=ai_assist,
            include_image=include_image,
            image_wait=image_wait,
        )


class AsyncBloodAge(_JsonResource):
    async def analyze(
        self,
        parameters: Sequence[Union[ParameterInput, JsonMapping]],
        *,
        patient: Optional[JsonMapping] = None,
        metadata: Optional[JsonMapping] = None,
        interpretation: Optional[Sequence[JsonMapping]] = None,
        language: Optional[Language] = None,
        ai_assist: Optional[bool] = None,
        ai_estimate: Optional[bool] = None,
        ai_note: Optional[bool] = None,
    ) -> Report:
        """Calculate the biological blood age. Every language except Cebuano (``ceb``)."""
        return await self._post(
            "/api/v1/blood-age",
            None,
            None,
            parameters=list(parameters),
            patient=patient,
            metadata=metadata,
            interpretation=interpretation,
            language=language,
            ai_assist=ai_assist,
            ai_estimate=ai_estimate,
            ai_note=ai_note,
        )


class AsyncDna(_JsonResource):
    async def interpret(
        self,
        file: Optional[FileInputs] = None,
        *,
        genotype_text: Optional[str] = None,
        patient: Optional[JsonMapping] = None,
        source_label: Optional[str] = None,
        language: Language = "en",
        zero_retention: Optional[bool] = None,
        timeout: Optional[float] = None,
    ) -> Report:
        """Interpret a DNA test, from a file or from genotypes as text."""
        path = "/api/v1/dna-interpretation"
        if (file is None) == (genotype_text is None):
            raise ValueError("Pass either file or genotype_text.")
        if file is None:
            return await self._post(
                path,
                zero_retention,
                timeout,
                genotype_text=genotype_text,
                patient=patient,
                source_label=source_label,
                language=language,
            )
        data = compact(
            language=language,
            source_label=source_label,
            patient=None if patient is None else json.dumps(patient),
        )
        return await self._client._analyze(
            Request("POST", path, files=file, data=data),
            zero_retention=zero_retention,
            timeout=timeout,
        )

    async def blood_report(
        self,
        dna_report: JsonMapping,
        blood_test: Union[JsonMapping, Sequence[JsonMapping]],
        *,
        patient: Optional[JsonMapping] = None,
        language: Language = "en",
        zero_retention: Optional[bool] = None,
        timeout: Optional[float] = None,
    ) -> Report:
        """Combine a DNA interpretation with a blood test."""
        return await self._post(
            "/api/v1/dna-blood-report",
            zero_retention,
            timeout,
            dna_report=dna_report,
            blood_test=blood_test,
            patient=patient,
            language=language,
        )

    async def supplements(
        self,
        dna_report: JsonMapping,
        answers: JsonMapping,
        *,
        blood_test: Optional[Union[JsonMapping, Sequence[JsonMapping]]] = None,
        patient: Optional[JsonMapping] = None,
        use_clinic_catalogue: Optional[bool] = None,
        language: Language = "en",
        zero_retention: Optional[bool] = None,
        timeout: Optional[float] = None,
    ) -> Report:
        """Suggest supplements from a DNA interpretation and the questionnaire."""
        return await self._post(
            "/api/v1/dna-supplements",
            zero_retention,
            timeout,
            dna_report=dna_report,
            answers=answers,
            blood_test=blood_test,
            patient=patient,
            use_clinic_catalogue=use_clinic_catalogue,
            language=language,
        )

    async def questionnaire(self) -> Report:
        """The questions, and the answers they allow, for ``supplements``."""
        return await self._client._request(
            Request("GET", "/api/v1/dna-supplements/questionnaire", idempotent=True)
        )


class AsyncJobs(_Resource):
    async def retrieve(self, job: Union[str, Mapping[str, Any]]) -> Job:
        """The current state of a job."""
        return cast(
            Job,
            await self._client._request(
                Request("GET", job_path(job_id_of(job)), idempotent=True),
            ),
        )

    async def wait(
        self, job: Union[str, Mapping[str, Any]], *, timeout: Optional[float] = None
    ) -> Report:
        """Wait until a job is finished and return its report."""
        limit = self._client._settings.timeout if timeout is None else check_timeout(timeout)
        return await self._wait(job, time.monotonic() + limit, limit)

    async def _wait(
        self, job: Union[str, Mapping[str, Any]], deadline: float, limit: float
    ) -> Report:
        job_id = job_id_of(job)
        path = job_path(job_id)
        interval = 3.0 if isinstance(job, str) else poll_interval(job)
        while True:
            pause = interval
            state: Mapping[str, Any] = {}
            request = Request("GET", path, idempotent=True, deadline=deadline, retry=False)
            try:
                state = await self._client._request(request)
            except (APIConnectionError, InternalServerError):
                pass  # the analysis goes on, so an outage only delays the answer
            except RateLimitError as error:
                pause = max(interval, error.retry_after or 0)
            except APIError as error:
                error.job_id = job_id
                raise
            if state.get("status") in ("completed", "failed"):
                try:
                    return job_result(state)
                except APIError as error:
                    error.job_id = job_id
                    raise
            if time.monotonic() + pause >= deadline:
                raise JobTimeoutError(job_id, limit)
            await asyncio.sleep(pause)


class AsyncAccount(_Resource):
    async def quota(self) -> Quota:
        """The credits that are left on the account."""
        body = await self._client._request(
            Request("POST", "/api/quota/check", json={}, idempotent=True)
        )
        if not isinstance(body.get("data"), dict):
            raise APIError("The API sent an unexpected answer (quota).")
        return cast(Quota, body["data"])
