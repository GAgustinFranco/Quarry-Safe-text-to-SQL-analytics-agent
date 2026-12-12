import json
from pathlib import Path

import pytest

from quarry_api.openapi import main


def test_writes_openapi_with_event_union(tmp_path: Path) -> None:
    out = tmp_path / "openapi.json"
    main([str(out)])
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert "/runs" in doc["paths"]
    stream = doc["paths"]["/runs"]["post"]["responses"]["200"]["content"]["text/event-stream"]
    union = stream["itemSchema"]["properties"]["data"]["contentSchema"]
    assert union["discriminator"]["propertyName"] == "type"
    assert "Done" in doc["components"]["schemas"]


def test_requires_one_argument() -> None:
    with pytest.raises(SystemExit):
        main([])
