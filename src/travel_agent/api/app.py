from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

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
from travel_agent.services.checkpoint import open_checkpointer
from travel_agent.services.events import NodeEventSink
from travel_agent.services.runner import GraphFactory, TripRunner
from travel_agent.services.store import TripStore
from travel_agent.services.store_factory import create_trip_store
from travel_agent.services.trip_service import (
    RunConflictError,
    TripNotFoundError,
    TripService,
)
from travel_agent.services.llm import LLMClient, OllamaClient, create_llm_client
from travel_agent.tools.amap_poi import build_poi_provider
from travel_agent.tools.weather import OpenMeteoWeatherProvider


def _error_payload(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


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
        if factory is not None:
            checkpoint_status = "ok" if checkpointer is not None else "not_configured"
        if factory is None:
            llm = create_llm_client(resolved_settings)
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
        try:
            yield
        finally:
            runner.close()
            resolved_store.close()
            if checkpoint_context is not None:
                checkpoint_context.__exit__(None, None, None)
            if isinstance(llm, OllamaClient):
                llm.close()
            if weather is not None:
                weather.close()
            close_poi = getattr(poi, "close", None)
            if callable(close_poi):
                close_poi()

    app = FastAPI(
        title="智能旅行助手 API",
        version="0.3.0",
        description="W3 服务化闭环：行程创建、对话修改、SSE 进度与数据持久化。",
        lifespan=lifespan,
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

    @app.get("/health", response_model=HealthResponse)
    def health(
        request: Request,
        service: TripService = Depends(get_service),
    ) -> HealthResponse:
        payload = service.health()
        return HealthResponse(
            status=payload["status"],
            database=payload["database"],
            checkpoint=request.app.state.checkpoint_status,
            llm_configured=True,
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
