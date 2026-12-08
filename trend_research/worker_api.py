"""Local dashboard worker management; all mutations require the existing refresh token."""
from secrets import compare_digest
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request

from .managed_worker import Conflict, JobSpec, JobStore, Missing, validate_scope
from .presets import sync_regions, country_job_id
from .global_jobs import GlobalSpec, get_group, save_group, run_group

router = APIRouter(prefix="/v1/workers", tags=["workers"])


def manager(request: Request):
    return JobStore(request.app.state.store)


def authorize(request: Request, token: Annotated[str | None, Header(alias="X-Refresh-Token")] = None):
    settings = request.app.state.store.settings
    if settings.auth_password:
        return  # authenticated session and CSRF checked by API middleware
    secret = settings.dashboard_refresh_token
    if not secret:
        raise HTTPException(503, "Configure DASHBOARD_REFRESH_TOKEN on the server first")
    if not token or not compare_digest(token.encode(), secret.encode()):
        raise HTTPException(401, "Invalid refresh token")


def guarded(fn, *args):
    try:
        return fn(*args)
    except Missing as exc:
        raise HTTPException(404, str(exc)) from None
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from None


@router.get("")
def list_workers(db: Annotated[JobStore, Depends(manager)]):
    global_config = get_group(db.store)
    hidden = {x["worker_id"] for x in global_config["countries"]} if global_config else set()
    return {"workers": [job for job in db.list() if job["id"] not in hidden], "global_worker": global_config, "runner": db.status(),
            "management_enabled": bool(db.store.settings.auth_password or db.store.settings.dashboard_refresh_token)}


def protect_child(db, worker_id):
    global_config = get_group(db.store)
    if global_config and any(x["worker_id"] == worker_id for x in global_config["countries"]):
        raise HTTPException(409,"Manage country jobs through YouTube Global Trends")


@router.put("/global", dependencies=[Depends(authorize)])
def configure_global(spec: GlobalSpec, db: Annotated[JobStore, Depends(manager)]):
    return save_group(db.store,spec)


@router.post("/global/run", dependencies=[Depends(authorize)])
def queue_global(db: Annotated[JobStore, Depends(manager)], version: int = Query(ge=1)):
    return run_group(db.store,version)


@router.post("/sync-regions", dependencies=[Depends(authorize)])
def sync_catalog(db: Annotated[JobStore, Depends(manager)]):
    if not db.store.settings.api_key:
        raise HTTPException(503,"YouTube API key is not configured")
    try:
        return {"added":sync_regions(db.store)}
    except Exception:
        raise HTTPException(502,"YouTube region catalog could not be refreshed") from None


@router.post("", status_code=201, dependencies=[Depends(authorize)])
def create_worker(spec: JobSpec, db: Annotated[JobStore, Depends(manager)]):
    validate_scope(db.store.settings, spec.scope, db.store)
    return db.create(spec)


@router.put("/{worker_id}", dependencies=[Depends(authorize)])
def edit_worker(worker_id: UUID, spec: JobSpec, db: Annotated[JobStore, Depends(manager)]):
    validate_scope(db.store.settings, spec.scope)
    return guarded(db.change, str(worker_id), "edit", spec)


@router.post("/{worker_id}/actions/{action}", dependencies=[Depends(authorize)])
def worker_action(worker_id: UUID, action: Literal["enable", "pause", "run"],
                  db: Annotated[JobStore, Depends(manager)]):
    protect_child(db,str(worker_id))
    if action in ("enable", "run"):
        from .dashboard import Scope
        job = guarded(db.get, str(worker_id))
        validate_scope(db.store.settings, Scope(**job["scope"]), db.store)
    return guarded(db.change, str(worker_id), action)


@router.delete("/{worker_id}", dependencies=[Depends(authorize)])
def delete_worker(worker_id: UUID, db: Annotated[JobStore, Depends(manager)]):
    protect_child(db,str(worker_id))
    guarded(db.change, str(worker_id), "archive")
    return {"deleted": True}


@router.get("/{worker_id}/runs")
def history(worker_id: UUID, db: Annotated[JobStore, Depends(manager)], limit: int = Query(30, ge=1, le=100)):
    return guarded(db.history, str(worker_id), limit)
