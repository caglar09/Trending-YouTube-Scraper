from contextlib import asynccontextmanager, suppress
import asyncio
import time
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request

from .analysis import ApprovalRequired, derived, latest
from .config import load_settings
from .storage import Store
from .dashboard import router as dashboard_router
from .worker_api import router as worker_router
from .intelligence_api import router as intelligence_router
from .research_api import router as research_router
from .mcp_tokens import router as mcp_tokens_router, mcp_enabled, bearer_identity
from .auth import router as auth_router, authenticated, COOKIE, CSRF_HEADER, CSRF_VALUE, LoginLimiter
from .presets import seed
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, Response
from .export import Filters, csv_data
from .mcp_server import build_server
from .activity import activity_scope,record,prune_activity
from .activity_api import router as activity_router


def create_app(settings=None):
    @asynccontextmanager
    async def lifespan(app):
        resolved = settings or load_settings()
        # Production and CLI uvicorn startup must fail closed; explicit injected
        # settings retain compatibility with offline API tests / embedded integrations.
        if settings is None and (not resolved.auth_user or len(resolved.auth_password) < 12):
            raise RuntimeError("Set WEB_AUTH_USER and WEB_AUTH_PASSWORD (at least 12 characters)")
        app.state.store = Store(resolved)
        app.state.login_limiter = LoginLimiter()
        try:
            await run_in_threadpool(seed, app.state.store)
            await run_in_threadpool(prune_activity, app.state.store)
            async def cleanup_logs():
                while True:
                    await asyncio.sleep(60)
                    try:await run_in_threadpool(prune_activity,app.state.store)
                    except Exception:
                        import logging
                        logging.getLogger(__name__).warning("Activity cleanup failed")
            cleanup=asyncio.create_task(cleanup_logs())
            server = build_server(app.state.store, remote=True)
            app.state.mcp_app = server.streamable_http_app()
            try:
                async with server.session_manager.run():
                    yield
            finally:
                cleanup.cancel()
                with suppress(asyncio.CancelledError):await cleanup
        finally:
            app.state.store.close()

    app = FastAPI(title="YouTube Trend Research", version="0.1.0", lifespan=lifespan,
                  description="Research API with authenticated dashboard sessions. Sources remain separate.")

    @app.middleware("http")
    async def protect_api(request: Request, call_next):
        store = request.app.state.store
        path = request.url.path
        if not path.startswith("/v1/"):
            return await call_next(request)
        start=time.monotonic()
        actor_id,actor_name="anonymous","Unauthenticated"
        status=500
        try:
            if store.settings.auth_password and not path.startswith("/v1/auth/"):
                if not await run_in_threadpool(authenticated,store,request.cookies.get(COOKIE)):
                    status=401
                    return JSONResponse({"detail":"Sign in required"},status_code=401,headers={"Cache-Control":"no-store"})
                actor_id,actor_name="dashboard-admin",store.settings.auth_user
                if request.method not in ("GET","HEAD","OPTIONS") and (
                    request.headers.get(CSRF_HEADER)!=CSRF_VALUE or request.headers.get("sec-fetch-site")=="cross-site"):
                    status=403
                    return JSONResponse({"detail":"Cross-site request denied"},status_code=403)
            elif store.settings.auth_password and await run_in_threadpool(authenticated,store,request.cookies.get(COOKIE)):
                actor_id,actor_name="dashboard-admin",store.settings.auth_user
            elif not store.settings.auth_password:
                actor_id,actor_name="embedded","Unauthenticated embedded API"
            with activity_scope(store,actor_id,actor_name) as ctx:
                request.state.activity_id=ctx["correlation_id"]
                response=await call_next(request)
            status=response.status_code
            if path=="/v1/auth/login" and status==200:
                actor_id,actor_name="dashboard-admin",store.settings.auth_user
            response.headers["Cache-Control"]="no-store"
            return response
        finally:
            # Do not log the Logs page polling itself or session polling.
            if path not in ("/v1/logs","/v1/auth/session"):
                route=request.scope.get("route")
                operation=getattr(route,"path",None) or ("/v1/auth/login" if path=="/v1/auth/login" else "unmatched_or_denied")
                with activity_scope(store,actor_id,actor_name,getattr(request.state,"activity_id",None)):
                    await run_in_threadpool(lambda:record("api",request.method+" "+operation,
                        "success" if status<400 else "blocked" if status in (401,403,429) else "error",
                        start=start,http_status=status,details=dict(request.query_params)))

    @app.get("/health")
    def health(request: Request):
        store = request.app.state.store
        with store.engine.connect() as c:
            from sqlalchemy import text
            c.execute(text("SELECT 1"))
        return {"status": "ok", "derived_metrics_enabled": store.settings.derived_approved}

    @app.get("/v1/scopes")
    def scopes(request: Request):
        return request.app.state.store.scopes()

    @app.get("/v1/runs")
    def runs(request: Request, limit: int = Query(20, ge=1, le=100)):
        return request.app.state.store.latest_runs(limit)

    @app.get("/v1/youtube/videos")
    def videos(request: Request, region: str = Query("US", pattern="^[A-Za-z]{2}$"),
               kind: Literal["chart", "keyword"] = "chart", category: str = "0",
               keyword: str = Query("", max_length=500), limit: int = Query(50, ge=1, le=250)):
        return latest(request.app.state.store, "youtube", region, kind, category, keyword, limit)

    @app.get("/v1/google/trends")
    def trends(request: Request, region: str = Query("US", pattern="^[A-Za-z]{2}$"),
               limit: int = Query(50, ge=1, le=250)):
        return latest(request.app.state.store, "google_trends", region, "trending", limit=limit)

    @app.get("/v1/youtube/analytics")
    def analytics(request: Request, region: str = Query("US", pattern="^[A-Za-z]{2}$"),
                  kind: Literal["chart", "keyword"] = "chart", category: str = "0",
                  keyword: str = Query("", max_length=500), limit: int = Query(50, ge=1, le=250),
                  sort: Literal["velocity", "engagement"] = "velocity",
                  min_velocity: float | None = Query(None, ge=0),
                  max_subscribers: int | None = Query(None, ge=0)):
        try:
            return derived(request.app.state.store, region, kind, category, keyword, limit,
                           sort, min_velocity, max_subscribers)
        except ApprovalRequired as exc:
            raise HTTPException(403, str(exc)) from None

    from pydantic import Field
    class ExportQuery(Filters):
        limit: int = Field(10000,ge=1,le=10000)
        offset: int = Field(0,ge=0,le=1000000)

    @app.get("/v1/export/csv")
    def export_csv(request: Request, filters: ExportQuery = Query()):
        result=csv_data(request.app.state.store,filters,filters.limit,filters.offset)
        return Response("\ufeff"+result["csv"],media_type="text/csv",
            headers={"Content-Disposition":'attachment; filename="trends.csv"',
                     "X-Row-Count":str(result["row_count"]),
                     "X-Next-Offset":"" if result["next_offset"] is None else str(result["next_offset"])})

    class MCPGateway:
        async def __call__(self, scope, receive, send):
            headers=dict(scope.get("headers",[]))
            store=app.state.store
            auth=headers.get(b"authorization",b"")
            start=time.monotonic()
            status=500
            identity=None
            async def track_send(message):
                nonlocal status
                if message["type"]=="http.response.start":status=message["status"]
                await send(message)
            if headers.get(b"origin"):
                response=JSONResponse({"detail":"Browser origin denied"},status_code=403)
            elif not auth and not await run_in_threadpool(mcp_enabled,store):
                response=JSONResponse({"detail":"MCP disabled"},status_code=503)
            elif not (identity:=await run_in_threadpool(bearer_identity,store,auth)):
                response=JSONResponse({"detail":"Invalid MCP credentials"},status_code=401,headers={"WWW-Authenticate":"Bearer"})
            else:
                response=None
            with activity_scope(store,identity["id"] if identity else "anonymous",identity["name"] if identity else "Unauthenticated"):
                try:
                    if response is not None:
                        await response(scope,receive,track_send)
                    else:
                        inner={**scope,"path":"/","raw_path":b"/","root_path":""}
                        await app.state.mcp_app(inner,receive,track_send)
                finally:
                    await run_in_threadpool(lambda:record("mcp",scope.get("method","POST")+" /mcp",
                        "success" if status<400 else "blocked" if status in (401,403,429,503) else "error",
                        start=start,http_status=status))

    app.mount("/mcp", MCPGateway())
    app.include_router(auth_router)
    app.include_router(dashboard_router)
    app.include_router(worker_router)
    app.include_router(intelligence_router)
    app.include_router(research_router)
    app.include_router(mcp_tokens_router)
    app.include_router(activity_router)
    return app


app = create_app()
