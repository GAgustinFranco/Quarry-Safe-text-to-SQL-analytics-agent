"""Write the API's OpenAPI document to a file (used to generate the typed web client).

Usage: `uv run python -m quarry_api.openapi <output.json>`. No database connection is needed.
"""

import json
import sys
from pathlib import Path
from typing import Any

from quarry_api.main import create_app


def openapi_document() -> dict[str, Any]:
    return create_app().openapi()


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        raise SystemExit("usage: python -m quarry_api.openapi <output.json>")
    text = json.dumps(openapi_document(), indent=2, sort_keys=True) + "\n"
    Path(args[0]).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
