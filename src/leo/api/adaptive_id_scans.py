"""LAN read port for completed adaptiveID scan publications."""

from typing import Annotated, Protocol

from fastapi import APIRouter, HTTPException, Path, Query, Response

_ID = r"^adaptive-id-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}$"
RunId = Annotated[str, Path(pattern=_ID)]


class AdaptiveIdScans(Protocol):
    def page(self, limit: int, before: str | None) -> dict: ...
    def detail(self, run_id: str) -> dict: ...
    def artifact(self, run_id: str, name: str) -> bytes: ...


def adaptive_id_scan_router(store: AdaptiveIdScans | None) -> APIRouter:
    router = APIRouter(prefix="/api/v1/adaptive-id-scans")

    def read(operation, *args):
        try:
            return operation(*args)
        except FileNotFoundError as exc:
            raise HTTPException(404, "AdaptiveID publication unavailable") from exc
        except (ValueError, KeyError, TypeError, OSError) as exc:
            raise HTTPException(503, "AdaptiveID publication could not be read") from exc

    @router.get("")
    def history(
        response: Response,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
        before: Annotated[str | None, Query(pattern=_ID)] = None,
    ):
        response.headers["Cache-Control"] = "no-store"
        if store is None:
            return {"items": [], "next_before": None}
        return read(store.page, limit, before)

    @router.get("/{run_id}")
    def detail(run_id: RunId, response: Response):
        response.headers["Cache-Control"] = "no-store"
        if store is None:
            raise HTTPException(404)
        return read(store.detail, run_id)

    @router.get("/{run_id}/artifacts/{name}")
    def artifact(run_id: RunId, name: str):
        if store is None:
            raise HTTPException(404)
        content = read(store.artifact, run_id, name)
        headers = {"X-Content-Type-Options": "nosniff"}
        if name.endswith(".csv"):
            headers["Content-Disposition"] = f'attachment; filename="{run_id}-{name}"'
            return Response(content, media_type="text/csv", headers=headers)
        if name in ("adaptid01-evidence.json.gz", "adaptid02-evidence.json.gz"):
            headers["Content-Disposition"] = f'attachment; filename="{run_id}-{name}"'
            return Response(content, media_type="application/gzip", headers=headers)
        return Response(content, media_type="image/png", headers=headers)

    return router
