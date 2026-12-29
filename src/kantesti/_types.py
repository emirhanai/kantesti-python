from __future__ import annotations

from typing import Any, Dict, List, Mapping, Union

from typing_extensions import Literal, NotRequired, TypedDict

__all__ = [
    "BloodTestData",
    "BloodTestReport",
    "Job",
    "OutputFormat",
    "Parameter",
    "ParameterInput",
    "Quota",
    "Report",
    "ReportMetadata",
    "ReportType",
]

ReportType = Literal["full", "short", "health"]
OutputFormat = Literal["json", "fhir"]

Json = Dict[str, Any]
JsonMapping = Mapping[str, Any]

Report = Dict[str, Any]
"""The answer of an endpoint, decoded from JSON. The documentation lists its fields."""


class Parameter(TypedDict, total=False):
    category: Union[str, None]
    long_name: str
    short_name: str
    result: Union[float, str, None]
    unit: Union[str, None]
    type: Literal["range", "binary"]
    range_optimal_min: Union[float, None]
    range_optimal_max: Union[float, None]
    range_normal_min: Union[float, None]
    range_normal_max: Union[float, None]
    range_min: Union[float, None]
    range_max: Union[float, None]
    evaluation: str
    short_description: str
    long_description: str


class ReportMetadata(TypedDict, total=False):
    patient_name: str
    patient_age: str
    patient_dob: str
    patient_sex: str
    lab_name: str
    lab_city: str
    lab_country: str
    lab_date: str
    results_date: str


class BloodTestData(TypedDict):
    metadata: ReportMetadata
    parameters: List[Parameter]
    interpretation: List[Json]


class BloodTestReport(TypedDict):
    status: str
    api_version: str
    timestamp: str
    data: BloodTestData
    sandbox: NotRequired[bool]


class ParameterInput(TypedDict, total=False):
    short_name: str
    long_name: str
    result: Union[float, str]
    unit: str
    range_normal_min: float
    range_normal_max: float
    evaluation: str
    category: str


class Quota(TypedDict):
    username: str
    remaining_quota: int
    timestamp: str


class Job(TypedDict):
    job_id: str
    status: Literal["pending", "running", "completed", "failed"]
    progress: NotRequired[int]
    stage: NotRequired[Union[str, None]]
    result: NotRequired[Any]
    error: NotRequired[Any]
