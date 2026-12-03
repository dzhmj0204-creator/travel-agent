from __future__ import annotations

import asyncio
import json
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from travel_agent.api.middleware import AuthGateMiddleware, SecurityHeadersMiddleware
from travel_agent.api.schemas import (
    CreateTripRequest,
    HealthResponse,
    PlanVersionItem,
    SendMessageRequest,
    TripCreatedResponse,
    TripListItem,
)
from travel_agent.config import Settings, get_settings
from travel_agent.graph.builder import build_trip_graph
from travel_agent.services.auth import (
    LoginThrottle,
    is_valid_password_hash,
    safe_next_path,
    verify_password,
)
from travel_agent.services.checkpoint import open_checkpointer
from travel_agent.services.events import NodeEventSink
from travel_agent.services.llm import (
    LLMClient,
    LLMConfigurationError,
    UnavailableLLMClient,
    create_llm_client,
)
from travel_agent.services.runner import GraphFactory, TripRunner
from travel_agent.services.store import TripStore
from travel_agent.services.store_factory import create_trip_store
from travel_agent.services.trip_service import (
    RunConflictError,
    TripNotFoundError,
    TripService,
)
from travel_agent.tools.amap_poi import build_poi_provider
from travel_agent.tools.weather import OpenMeteoWeatherProvider


def _error_payload(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


async def _read_login_fields(request: Request) -> tuple[dict[str, str], bool]:
    """Return (fields, is_form). JSON is used by the page; form is the no-JS fallback."""

    content_type = request.headers.get("content-type", "").lower()
    if "application/json" in content_type:
        try:
            payload = await request.json()
        except Exception:  # noqa: BLE001 - 非法 JSON 交给登录失败处理
            return {}, False
        if not isinstance(payload, dict):
            return {}, False
        return {
            "username": str(payload.get("username", "")),
            "password": str(payload.get("password", "")),
            "next": str(payload.get("next", "")),
        }, False

    body = await request.body()
    if len(body) > 8192:
        return {}, True
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return {}, True
    parsed = parse_qs(text, keep_blank_values=True)
    return {
        "username": (parsed.get("username") or [""])[-1],
        "password": (parsed.get("password") or [""])[-1],
        "next": (parsed.get("next") or [""])[-1],
    }, True


def _client_key(request: Request, username: str) -> str:
    host = request.client.host if request.client else "unknown"
    return f"{host}:{username.lower()}"


def _build_default_graph_factory(
    settings: Settings,
    *,
    llm: LLMClient,
    weather: OpenMeteoWeatherProvider,
    poi: Any,
    checkpointer: Any = None,
) -> GraphFactory:
    def factory(sink: NodeEventSink, metrics: Any) -> Any:
        return build_trip_graph(
            llm,
            weather=weather,
            poi=poi,
            max_attempts=settings.llm_max_attempts,
            max_plan_attempts=settings.llm_max_attempts,
            metrics=metrics,
            sink=sink,
            checkpointer=checkpointer,
        )

    return factory


def create_app(
    *,
    settings: Settings | None = None,
    store: TripStore | None = None,
    graph_factory: GraphFactory | None = None,
    checkpointer: Any = None,
) -> FastAPI:
    """创建可注入依赖的 FastAPI 应用，便于测试替换模型与存储。"""

    resolved_settings = settings or get_settings()
    if resolved_settings.auth_enabled:
        if resolved_settings.auth_status != "ok":
            raise RuntimeError(
                "登录鉴权已启用但配置不完整："
                f"{resolved_settings.auth_status}。"
                "请运行 scripts/setup_auth.ps1 生成密码哈希与会话密钥。"
            )
        if len(resolved_settings.session_secret.strip()) < 32:
            raise RuntimeError("SESSION_SECRET 至少需要 32 个字符")
        if not is_valid_password_hash(resolved_settings.auth_password_hash):
            raise RuntimeError(
                "AUTH_PASSWORD_HASH 格式无效，请运行 scripts/setup_auth.ps1 重新生成"
            )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        nonlocal checkpointer
        resolved_store = store or create_trip_store(resolved_settings)
        llm: LLMClient | None = None
        weather: OpenMeteoWeatherProvider | None = None
        poi: Any = None
        factory = graph_factory
        checkpoint_context = None
        checkpoint_status = "not_configured"
        llm_status = "injected" if factory is not None else "ok"
        if factory is not None:
            checkpoint_status = "ok" if checkpointer is not None else "not_configured"
        if factory is None:
            try:
                llm = create_llm_client(resolved_settings)
            except LLMConfigurationError as exc:
                llm = UnavailableLLMClient(str(exc))
                llm_status = f"error: {exc}"
            else:
                if not resolved_settings.llm_configured:
                    llm_status = "error: 云端模型缺少 LLM_API_KEY"
            weather = OpenMeteoWeatherProvider()
            poi = build_poi_provider(resolved_settings.amap_api_key)
            if checkpointer is not None:
                checkpoint_status = "ok"
            else:
                try:
                    checkpoint_context = open_checkpointer(
                        resolved_settings.checkpoint_path
                    )
                    checkpointer = checkpoint_context.__enter__()
                    checkpoint_status = "ok"
                except Exception as exc:  # noqa: BLE001 - 健康检查要暴露真实原因
                    checkpoint_status = f"error: {exc}"
            factory = _build_default_graph_factory(
                resolved_settings,
                llm=llm,
                weather=weather,
                poi=poi,
                checkpointer=checkpointer,
            )

        runner = TripRunner(
            store=resolved_store,
            graph_factory=factory,
            max_workers=resolved_settings.max_concurrent_runs,
        )
        service = TripService(
            store=resolved_store,
            runner=runner,
            max_message_length=resolved_settings.max_message_length,
        )
        service.mark_stale_on_startup()
        app.state.settings = resolved_settings
        app.state.store = resolved_store
        app.state.runner = runner
        app.state.service = service
        app.state.checkpointer = checkpointer
        app.state.checkpoint_status = checkpoint_status
        app.state.llm_status = llm_status
        try:
            yield
        finally:
            runner.close()
            resolved_store.close()
            if checkpoint_context is not None:
                checkpoint_context.__exit__(None, None, None)
            close_llm = getattr(llm, "close", None)
            if callable(close_llm):
                close_llm()
            if weather is not None:
                weather.close()
            close_poi = getattr(poi, "close", None)
            if callable(close_poi):
                close_poi()

    app = FastAPI(
        title="智能旅行助手 API",
        version="0.4.0",
        description=(
            "W4 安全闭环：登录鉴权、HTTPS、云端模型，"
            "以及行程创建、对话修改、SSE 进度与数据持久化。"
        ),
        lifespan=lifespan,
    )
    app.state.login_throttle = LoginThrottle(
        max_failures=resolved_settings.login_max_failures,
        window_seconds=resolved_settings.login_window_seconds,
        lock_seconds=resolved_settings.login_lock_seconds,
    )
    if resolved_settings.auth_configured:
        app.add_middleware(
            AuthGateMiddleware,
            username=resolved_settings.auth_username,
        )
        app.add_middleware(
            SessionMiddleware,
            secret_key=resolved_settings.session_secret,
            session_cookie=resolved_settings.session_cookie_name,
            max_age=resolved_settings.session_max_age_seconds,
            same_site="lax",
            https_only=resolved_settings.cookie_secure,
        )
    app.add_middleware(
        SecurityHeadersMiddleware,
        https_enabled=resolved_settings.https_enabled,
    )
    web_dir = resolved_settings.web_dir
    if web_dir.exists():
        app.mount(
            "/static",
            StaticFiles(directory=str(web_dir), check_dir=False),
            name="static",
        )

    def get_service(request: Request) -> TripService:
        return request.app.state.service

    @app.exception_handler(TripNotFoundError)
    async def handle_not_found(
        request: Request,
        exc: TripNotFoundError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=404,
            content=_error_payload("TRIP_NOT_FOUND", "行程不存在"),
        )

    @app.exception_handler(RunConflictError)
    async def handle_conflict(
        request: Request,
        exc: RunConflictError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content=_error_payload("RUN_CONFLICT", str(exc)),
        )

    @app.exception_handler(ValueError)
    async def handle_value_error(
        request: Request,
        exc: ValueError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=_error_payload("INVALID_INPUT", str(exc)),
        )

    @app.get("/login", include_in_schema=False)
    def login_page(request: Request) -> Any:
        if not resolved_settings.auth_configured:
            return RedirectResponse(url="/", status_code=303)
        session = request.session
        if session.get("user") == resolved_settings.auth_username:
            return RedirectResponse(url="/", status_code=303)
        login_path = web_dir / "login.html"
        if not login_path.exists():
            return JSONResponse(
                status_code=503,
                content=_error_payload("LOGIN_NOT_READY", "登录页资源尚未生成"),
            )
        return FileResponse(login_path)

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def web_manifest() -> Any:
        manifest_path = web_dir / "manifest.webmanifest"
        if not manifest_path.exists():
            return JSONResponse(
                status_code=404,
                content=_error_payload("MANIFEST_NOT_FOUND", "应用清单不存在"),
            )
        return FileResponse(
            manifest_path,
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/sw.js", include_in_schema=False)
    def service_worker() -> Any:
        worker_path = web_dir / "sw.js"
        if not worker_path.exists():
            return JSONResponse(
                status_code=404,
                content=_error_payload("SERVICE_WORKER_NOT_FOUND", "离线脚本不存在"),
            )
        return FileResponse(
            worker_path,
            media_type="application/javascript",
            headers={
                "Cache-Control": "no-cache",
                "Service-Worker-Allowed": "/",
            },
        )

    @app.post("/auth/login", include_in_schema=False)
    async def login(request: Request) -> Any:
        if not resolved_settings.auth_configured:
            return JSONResponse(
                status_code=400,
                content=_error_payload("AUTH_DISABLED", "登录鉴权未启用"),
            )
        fields, is_form = await _read_login_fields(request)
        username = fields["username"].strip()
        password = fields["password"]
        throttle: LoginThrottle = request.app.state.login_throttle
        key = _client_key(request, username)
        retry_after = throttle.retry_after(key)
        if retry_after > 0:
            seconds = max(1, int(retry_after) + 1)
            return JSONResponse(
                status_code=429,
                content=_error_payload(
                    "TOO_MANY_ATTEMPTS",
                    f"登录尝试过多，请 {seconds} 秒后再试",
                ),
                headers={"Retry-After": str(seconds)},
            )

        if len(username) > 64 or len(password) > 256:
            throttle.record_failure(key)
            return JSONResponse(
                status_code=401,
                content=_error_payload("INVALID_CREDENTIALS", "用户名或密码不正确"),
            )

        password_ok = verify_password(
            password,
            resolved_settings.auth_password_hash,
        )
        valid = password_ok and secrets.compare_digest(
            username.encode("utf-8"),
            resolved_settings.auth_username.encode("utf-8"),
        )
        if not valid:
            throttle.record_failure(key)
            if is_form:
                return RedirectResponse(url="/login?error=invalid", status_code=303)
            return JSONResponse(
                status_code=401,
                content=_error_payload("INVALID_CREDENTIALS", "用户名或密码不正确"),
            )

        throttle.reset(key)
        request.session.clear()
        request.session["user"] = username
        request.session["auth_at"] = int(time.time())
        destination = safe_next_path(fields["next"])
        if is_form:
            return RedirectResponse(url=destination, status_code=303)
        return JSONResponse(content={"ok": True, "next": destination})

    @app.post("/auth/logout", include_in_schema=False)
    async def logout(request: Request) -> Any:
        if resolved_settings.auth_configured:
            request.session.clear()
        if "text/html" in request.headers.get("accept", ""):
            return RedirectResponse(url="/login", status_code=303)
        return Response(status_code=204)

    @app.get("/health", response_model=HealthResponse)
    def health(
        request: Request,
        service: TripService = Depends(get_service),
    ) -> HealthResponse:
        payload = service.health()
        llm_status = getattr(request.app.state, "llm_status", "unknown")
        healthy = payload["database"] == "ok" and llm_status in {"ok", "injected"}
        return HealthResponse(
            status="ok" if healthy else "degraded",
            database=payload["database"],
            checkpoint=request.app.state.checkpoint_status,
            llm_configured=resolved_settings.llm_configured,
            auth=resolved_settings.auth_status,
            tls="enabled" if resolved_settings.https_enabled else "disabled",
            llm=llm_status,
            llm_label=resolved_settings.llm_label,
        )

    @app.get("/", include_in_schema=False)
    def index() -> Any:
        index_path = web_dir / "index.html"
        if not index_path.exists():
            return JSONResponse(
                status_code=503,
                content=_error_payload("WEB_NOT_READY", "网页资源尚未生成"),
            )
        return FileResponse(index_path)

    @app.post(
        "/trips",
        response_model=TripCreatedResponse,
        status_code=202,
    )
    def create_trip(
        payload: CreateTripRequest,
        service: TripService = Depends(get_service),
    ) -> TripCreatedResponse:
        trip, run = service.create_trip(payload.text)
        return TripCreatedResponse(trip_id=trip.id, run_id=run.id)

    @app.post(
        "/trips/{trip_id}/messages",
        response_model=TripCreatedResponse,
        status_code=202,
    )
    def send_message(
        trip_id: str,
        payload: SendMessageRequest,
        service: TripService = Depends(get_service),
    ) -> TripCreatedResponse:
        trip, run = service.send_message(trip_id, payload.text)
        return TripCreatedResponse(trip_id=trip.id, run_id=run.id)

    @app.post(
        "/trips/{trip_id}/resume",
        response_model=TripCreatedResponse,
        status_code=202,
    )
    def resume(
        trip_id: str,
        service: TripService = Depends(get_service),
    ) -> TripCreatedResponse:
        trip, run = service.resume(trip_id)
        return TripCreatedResponse(trip_id=trip.id, run_id=run.id)

    @app.get("/trips", response_model=list[TripListItem])
    def list_trips(
        limit: int = Query(default=20, ge=1, le=50),
        service: TripService = Depends(get_service),
    ) -> list[TripListItem]:
        return [TripListItem(**item) for item in service.list_trips(limit=limit)]

    @app.get("/trips/{trip_id}")
    def get_trip(
        trip_id: str,
        service: TripService = Depends(get_service),
    ) -> dict[str, Any]:
        return service.snapshot(trip_id)

    @app.get(
        "/trips/{trip_id}/plans",
        response_model=list[PlanVersionItem],
    )
    def list_plans(
        trip_id: str,
        service: TripService = Depends(get_service),
    ) -> list[PlanVersionItem]:
        return [PlanVersionItem(**item) for item in service.list_plans(trip_id)]

    @app.get("/trips/{trip_id}/events")
    async def events(
        trip_id: str,
        request: Request,
        run_id: str | None = Query(default=None),
        service: TripService = Depends(get_service),
    ) -> StreamingResponse:
        service.require_trip(trip_id)
        if run_id is None:
            snapshot = service.snapshot(trip_id)
            active = snapshot.get("active_run_id")
            last_run = snapshot.get("last_run") or {}
            run_id = active or last_run.get("id")
        if not run_id:
            raise HTTPException(
                status_code=404,
                detail=_error_payload("RUN_NOT_FOUND", "没有可订阅的运行"),
            )
        channel = service.runner.channels.get(run_id)
        if channel is None:
            raise HTTPException(
                status_code=404,
                detail=_error_payload("RUN_NOT_FOUND", "运行事件已过期，请刷新行程"),
            )

        last_id_header = request.headers.get("last-event-id", "0")
        try:
            last_id = int(last_id_header)
        except ValueError:
            last_id = 0
        channel.subscribe()
        heartbeat = resolved_settings.sse_heartbeat_seconds

        async def stream() -> AsyncIterator[str]:
            nonlocal last_id
            try:
                while True:
                    pending, closed = await asyncio.to_thread(
                        channel.wait_after,
                        last_id,
                        heartbeat,
                    )
                    if pending:
                        for event in pending:
                            last_id = event.id
                            yield event.to_sse()
                    else:
                        yield ": keep-alive\n\n"
                    if await request.is_disconnected():
                        break
                    if closed and not pending:
                        break
            finally:
                channel.unsubscribe()

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return app


app = create_app()
