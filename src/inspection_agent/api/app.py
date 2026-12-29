"""FastAPI 接口层：鉴权（角色）→ 管线 → 统一错误模型。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse

from inspection_agent.config import Settings, get_settings
from inspection_agent.domain.enums import Role
from inspection_agent.domain.models import InspectionRequest
from inspection_agent.graph.pipeline import InspectionPipeline

ROLE_RANK: dict[Role, int] = {Role.AGENT: 1, Role.REVIEWER: 2, Role.ADMIN: 3}


def _resolve_role(token: str | None, key_map: dict[str, str]) -> Role:
    """把 API Key 映射为角色；未知 key 一律 401。"""

    role_str = key_map.get(token or "")
    if role_str is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid api key")
    try:
        return Role(role_str)
    except ValueError as exc:  # 配置里写了非法角色名
        raise HTTPException(status.HTTP_403_FORBIDDEN, "unknown role") from exc


def make_role_dependency(settings: Settings, min_role: Role) -> Callable[..., Role]:
    """生成"至少需要 min_role"的鉴权依赖。"""

    key_map = settings.api_key_map()

    def dependency(x_api_key: str | None = Header(default=None, alias="X-API-Key")) -> Role:
        role = _resolve_role(x_api_key, key_map)
        if ROLE_RANK[role] < ROLE_RANK[min_role]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "insufficient role")
        return role

    return dependency


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(
        title="得物商品查验鉴别 Agent 平台",
        version="0.1.0",
        description="InspectionPlan DSL + LangGraph + 多模型证据融合 + HITL 复核",
    )
    pipeline = InspectionPipeline(settings)
    require_agent = make_role_dependency(settings, Role.AGENT)

    @app.exception_handler(ValueError)
    async def _value_error(_: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.get("/healthz", tags=["ops"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "env": settings.env}

    @app.get("/readyz", tags=["ops"])
    async def readyz() -> dict[str, Any]:
        return {"plans": len(pipeline.repo.plans), "knowledge_docs": len(pipeline.kb)}

    @app.post("/api/v1/inspections", tags=["inspection"], status_code=201)
    async def create_inspection(
        payload: InspectionRequest,
        role: Role = Depends(require_agent),
    ) -> dict[str, Any]:
        result = await pipeline.run(payload)
        return {
            "request_id": result.request_id,
            "plan_id": result.plan_id,
            "submitted_by_role": role.value,
            "conclusion": result.conclusion.model_dump(mode="json"),
        }

    return app


app = create_app()
