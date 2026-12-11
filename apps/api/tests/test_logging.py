import json
import logging

import pytest
from httpx import AsyncClient

from quarry_api.logging_config import JsonFormatter, request_id_var


def _access_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == "quarry_api.access"]


def test_json_formatter_includes_request_id_and_extras() -> None:
    token = request_id_var.set("abc123")
    try:
        record = logging.makeLogRecord(
            {"name": "x", "levelname": "INFO", "msg": "hello", "status_code": 200}
        )
        payload = json.loads(JsonFormatter().format(record))
    finally:
        request_id_var.reset(token)

    assert payload["message"] == "hello"
    assert payload["request_id"] == "abc123"
    assert payload["status_code"] == 200


async def test_request_id_generated_and_logged(
    client: AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="quarry_api.access")

    response = await client.get("/openapi.json")

    request_id = response.headers["X-Request-ID"]
    assert len(request_id) == 32
    (record,) = _access_records(caplog)
    payload = json.loads(JsonFormatter().format(record))
    assert payload["path"] == "/openapi.json"
    assert payload["status_code"] == 200
    assert "duration_ms" in payload


async def test_valid_incoming_request_id_is_propagated(client: AsyncClient) -> None:
    response = await client.get("/openapi.json", headers={"X-Request-ID": "trace-42"})

    assert response.headers["X-Request-ID"] == "trace-42"


async def test_unsafe_incoming_request_id_is_replaced(client: AsyncClient) -> None:
    response = await client.get("/openapi.json", headers={"X-Request-ID": "bad id\ninjected"})

    assert response.headers["X-Request-ID"] != "bad id\ninjected"
    assert len(response.headers["X-Request-ID"]) == 32
