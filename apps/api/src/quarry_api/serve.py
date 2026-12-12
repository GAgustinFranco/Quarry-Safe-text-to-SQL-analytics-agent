"""Run the API with uvicorn: `uv run python -m quarry_api.serve [--host H] [--port P]`.

On Windows uvicorn defaults to the Proactor event loop, which psycopg's async connections (the
LangGraph checkpointer) do not support, so this entry point always runs on a selector loop.
"""

import argparse
import asyncio

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Quarry API.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    config = uvicorn.Config(
        "quarry_api.main:create_app", factory=True, host=args.host, port=args.port
    )
    asyncio.run(uvicorn.Server(config).serve(), loop_factory=asyncio.SelectorEventLoop)


if __name__ == "__main__":
    main()
