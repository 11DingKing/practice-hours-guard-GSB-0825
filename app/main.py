from __future__ import annotations

from fastapi import FastAPI

from .routers import router

app = FastAPI(
    title="Practice Hours Guard",
    version="0.1.0",
    description="Practice hours compliance: timezone-aware replay, freezable audit snapshots",
)
app.include_router(router)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}
