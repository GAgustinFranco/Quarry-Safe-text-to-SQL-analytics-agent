"""Minimal FastAPI entrypoint. Replaced by an app factory in T01."""

from fastapi import FastAPI

app = FastAPI(title="Quarry API", version="0.1.0")


@app.get("/health")
async def health() -> dict[str, str]:
    """Liveness probe."""
    return {"status": "ok"}
