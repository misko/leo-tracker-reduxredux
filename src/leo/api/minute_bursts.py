"""HTTP read port for scheduled fixed-frequency rooftop bursts."""

from typing import Annotated, Protocol

from fastapi import APIRouter, HTTPException, Path, Query, Response
from pydantic import StringConstraints

_ID = r"^[0-9]{8}T[0-9]{6}Z(?:-0[123])?$"
BurstId = Annotated[str, Path(pattern=_ID)]
TrendBurstId = Annotated[str, StringConstraints(pattern=_ID)]


class MinuteBursts(Protocol):
    def page(self, limit: int, before: str | None) -> dict: ...
    def detail(self, burst: str) -> dict: ...
    def artifact(self, burst: str, name: str) -> bytes: ...
    def recording_file(self, burst: str, name: str) -> bytes: ...
    def los_trend_csv(self, bursts: list[str]) -> bytes: ...


def minute_burst_router(store: MinuteBursts | None) -> APIRouter:
    router = APIRouter(prefix="/api/v1/minute-bursts")

    def read(operation, *args):
        try:
            return operation(*args)
        except FileNotFoundError as exc:
            raise HTTPException(404, "Minute burst or published file unavailable") from exc
        except (OSError, ValueError, KeyError) as exc:
            raise HTTPException(503, "Minute burst publication could not be verified") from exc

    @router.get("")
    def history(
        response: Response,
        limit: Annotated[int, Query(ge=1, le=100)] = 30,
        before: Annotated[str | None, Query(pattern=_ID)] = None,
    ):
        response.headers["Cache-Control"] = "no-store"
        if store is None:
            return {"items": [], "next_before": None, "schedule": None}
        return read(store.page, limit, before)

    @router.get("/los-trends.csv")
    def los_trends(burst: Annotated[list[TrendBurstId], Query(min_length=1, max_length=100)]):
        if store is None:
            raise HTTPException(404)
        return Response(
            read(store.los_trend_csv, burst),
            media_type="text/csv",
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": 'attachment; filename="rooftop-los-trends.csv"',
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/{burst}")
    def detail(burst: BurstId, response: Response):
        response.headers["Cache-Control"] = "no-store"
        if store is None:
            raise HTTPException(404)
        return read(store.detail, burst)

    @router.get("/{burst}/artifacts/{name}")
    def artifact(burst: BurstId, name: str):
        if store is None:
            raise HTTPException(404)
        kind = name.rsplit(".", 1)[-1]
        mime = {"csv": "text/csv", "json": "application/json", "png": "image/png"}
        return Response(
            read(store.artifact, burst, name),
            media_type=mime.get(kind),
            headers={"X-Content-Type-Options": "nosniff"},
        )

    @router.get("/{burst}/raw/{name}")
    def raw(burst: BurstId, name: str):
        if store is None:
            raise HTTPException(404)
        return Response(
            read(store.recording_file, burst, name),
            media_type="application/json" if name.endswith(".json") else "application/octet-stream",
            headers={"X-Content-Type-Options": "nosniff"},
        )

    return router
