# Kantesti Python API library

[![PyPI version](https://img.shields.io/pypi/v/kantesti.svg?label=pypi)](https://pypi.org/project/kantesti/)
[![Python versions](https://img.shields.io/pypi/pyversions/kantesti.svg)](https://pypi.org/project/kantesti/)
[![CI](https://github.com/emirhanai/kantesti-python/actions/workflows/ci.yml/badge.svg)](https://github.com/emirhanai/kantesti-python/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/emirhanai/kantesti-python/blob/main/LICENSE)

The official Python library for the [Kantesti API](https://www.kantesti.net/api/). It turns laboratory
reports into structured results and a written interpretation, in 101 languages. It works with Python
3.9 and later, has type definitions for all requests, and comes with a synchronous and an asynchronous
client.

The REST API is documented at [kantesti.net/docs](https://www.kantesti.net/docs/en/).

## Installation

```sh
pip install kantesti
```

## Usage

Create an API key in the [dashboard](https://www.kantesti.net/api/dashboard/) and set it as the
environment variable `KANTESTI_API_KEY`.

```python
from kantesti import Kantesti

client = Kantesti()  # reads KANTESTI_API_KEY

report = client.blood_tests.analyze("blood_test.pdf", language="en")

for parameter in report["data"]["parameters"]:
    print(parameter["short_name"], parameter["result"], parameter["unit"], parameter["evaluation"])
```

Keep the key out of your source code and out of programs that run on the devices of your users.

### Sandbox

The sandbox returns sample data and does not use credits. Only the client changes:

```python
client = Kantesti(sandbox=True)
```

### Async

`AsyncKantesti` has the same methods:

```python
import asyncio

from kantesti import AsyncKantesti


async def main() -> None:
    async with AsyncKantesti() as client:
        report = await client.blood_tests.analyze("blood_test.pdf")
        print(report["status"])


asyncio.run(main())
```

## Blood tests

### Files

`file` is a PDF or an image (PNG, JPG or WEBP): a path, the bytes, an open binary file, or a
`(name, content)` tuple. Pass a list to send several images of one report.

```python
client.blood_tests.analyze(["page_1.jpg", "page_2.jpg"])
client.blood_tests.analyze("protected.pdf", pdf_password="...")
```

A string is a path on your machine. In a web application, never pass a string that came from a user;
pass the uploaded bytes or `(name, content)`.

### Report types

```python
client.blood_tests.analyze("blood_test.pdf", report="short")  # short interpretation
client.blood_tests.analyze("blood_test.pdf", report="health")  # with a health score
```

### HL7 v2, FHIR R4 and CSV

```python
client.blood_tests.analyze_hl7(message)
client.blood_tests.analyze_fhir(bundle)
client.blood_tests.analyze_csv(text)

# With a FHIR R4 Bundle in the report
report = client.blood_tests.analyze_hl7(message, output="fhir")
bundle = report["data"]["fhir"]
```

### Languages

Reports come in 101 languages. `LANGUAGES` lists every code with its name.

```python
from kantesti import LANGUAGES

client.blood_tests.analyze("blood_test.pdf", language="tr")
print(LANGUAGES["tr"])  # Turkish
```

## Other endpoints

| Method | Endpoint |
| --- | --- |
| `client.trends.analyze(blood_tests)` | [Trend analysis](https://www.kantesti.net/docs/en/endpoints/trend-analysis/) |
| `client.comparisons.analyze(blood_tests)` | [Comparison](https://www.kantesti.net/docs/en/endpoints/comparison/) |
| `client.nutrition.analyze(patient, blood_test)` | [Nutrition](https://www.kantesti.net/docs/en/endpoints/nutrition/) |
| `client.family_health.analyze(patient_data, family_members=...)` | [Family health](https://www.kantesti.net/docs/en/endpoints/family-health/) |
| `client.body_maps.analyze(parameters)` | [Body map](https://www.kantesti.net/docs/en/endpoints/body-map/) |
| `client.blood_age.analyze(parameters)` | [Biological blood age](https://www.kantesti.net/docs/en/endpoints/blood-age/) |
| `client.dna.interpret(file)` | [DNA interpretation](https://www.kantesti.net/docs/en/endpoints/dna-health/) |
| `client.dna.blood_report(dna_report, blood_test)` | [DNA and blood report](https://www.kantesti.net/docs/en/endpoints/dna-health/) |
| `client.dna.supplements(dna_report, answers)` | [DNA supplement advisor](https://www.kantesti.net/docs/en/endpoints/dna-health/) |
| `client.account.quota()` | Credits left |

The parameters from a blood test report can be passed to the other endpoints as they are:

```python
report = client.blood_tests.analyze("blood_test.pdf")
body_map = client.body_maps.analyze(report["data"]["parameters"])
```

## Long analyses

`analyze` returns when the result is ready. Long reports can take several minutes. When an answer
takes too long for one connection, the library reads the result of the running analysis instead of
starting a new one. To run other work in the meantime, use `AsyncKantesti`.

## Zero data retention

A result normally stays available for about 24 hours. With `zero_retention=True` it is deleted from
Kantesti's servers as soon as it was delivered to you. It cannot be fetched a second time.

```python
client = Kantesti(zero_retention=True)  # for all analyses
client.blood_tests.analyze("blood_test.pdf", zero_retention=True)  # for one analysis
```

The option covers Kantesti's own servers. See
[Data handling and retention](https://www.kantesti.net/docs/en/authentication/#data-handling).

## Handling errors

Every API error is a subclass of `kantesti.KantestiError`. Wrong arguments raise the usual `ValueError`
or `TypeError`. Answers with an error status raise a subclass
of `kantesti.APIStatusError` with `status_code`, `code`, `details` and `body`.

```python
import kantesti

try:
    report = client.blood_tests.analyze("blood_test.pdf")
except kantesti.InsufficientCreditsError:
    print("No credits left.")
except kantesti.RateLimitError as error:
    print("Too many requests. Try again in", error.retry_after, "seconds.")
except kantesti.APIStatusError as error:
    print(error.status_code, error.code)
except kantesti.APIConnectionError:
    print("The API could not be reached.")
```

| Cause | Error |
| --- | --- |
| 400, 413, 415, 422 | `BadRequestError` |
| 401 | `AuthenticationError` |
| 403 | `PermissionDeniedError` |
| No credits left | `InsufficientCreditsError` |
| 404 | `NotFoundError` |
| 429 | `RateLimitError` |
| 5xx | `InternalServerError` |
| The analysis ended without a result | `JobFailedError` |
| No answer within `timeout` | `APITimeoutError` |
| No connection | `APIConnectionError` |

### Retries

An analysis costs a credit, so the library does not send one twice. It repeats the request only when
it never reached the API, or when the API turned it away with a `Retry-After` header. Requests that
only read are also repeated after connection errors and 5xx answers. The default is 2 retries:

```python
client = Kantesti(max_retries=5)
```

### Timeouts

The library waits up to 15 minutes for an analysis. Change this for the client or for one call, in
seconds. When the time is over it raises `APITimeoutError`, or its subclass `JobTimeoutError`; the
analysis itself may still finish. A `JobTimeoutError` has a `job_id`, so that you can go on waiting with
`client.jobs.wait(error.job_id)`.

```python
client = Kantesti(timeout=300)
client.blood_tests.analyze("blood_test.pdf", timeout=120)
```

## Proxies and custom HTTP clients

```python
import httpx

client = Kantesti(http_client=httpx.Client(proxy="http://proxy.example.com:8080"))
```

Use one HTTP client per API key.

## Versioning

This package follows [SemVer](https://semver.org/). Changes are listed in the
[changelog](https://github.com/emirhanai/kantesti-python/blob/main/CHANGELOG.md).

## Support

Questions about the API: [api@kantesti.net](mailto:api@kantesti.net). Bugs in this library:
[GitHub issues](https://github.com/emirhanai/kantesti-python/issues). Never post an API key or patient
data there. For security problems see
[SECURITY.md](https://github.com/emirhanai/kantesti-python/blob/main/SECURITY.md).

## Maintainers

Developed by [Kantesti](https://www.kantesti.net/). Technically reviewed and approved by
Julian Emirhan Bulut.

Reports support healthcare professionals and do not replace medical advice.
