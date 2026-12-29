"""FastAPI 接口层：鉴权（角色）→ 管线 → HITL 复核 → 指标 → 统一错误模型。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from inspection_agent.config import Settings, get_settings
from inspection_agent.domain.enums import Decision, ReviewStatus, Role
from inspection_agent.domain.models import InspectionRequest
from inspection_agent.graph.pipeline import InspectionPipeline
from inspection_agent.hitl.queue import ReviewConflictError, ReviewQueue

ROLE_RANK: dict[Role, int] = {Role.AGENT: 1, Role.REVIEWER: 2, Role.ADMIN: 3}


class ReviewClaimRequest(BaseModel):
    """认领请求体（占位字段，便于将来承载负载均衡参数）。"""

    reason: str = Field(default="", max_length=200)


class ReviewResolveRequest(BaseModel):
    """裁决请求体：必须给出具体结论与理由。"""

    decision: Decision
    note: str = Field(min_length=1, max_length=500)


class ReviewRejectRequest(BaseModel):
    """退回请求体：要求补充材料/补拍。"""

    note: str = Field(min_length=1, max_length=500)


def _resolve_role(token: str | None, key_map: dict[str, str]) -> Role:
    """把 API Key 映射为角色；未知 key 一律 401。"""

    role_str = key_map.get(token or "")
    if role_str is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid api key")
    try:
        return Role(role_str)
    except ValueError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "unknown role") from exc


def make_role_dependency(settings: Settings, min_role: Role) -> Callable[..., Role]:
    """生成"至少需要 min_role"的鉴权依赖（角色为层级模型）。"""

    key_map = settings.api_key_map()

    def dependency(
        x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    ) -> Role:
        role = _resolve_role(x_api_key, key_map)
        if ROLE_RANK[role] < ROLE_RANK[min_role]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "insufficient role")
        return role

    return dependency


def create_app(
    settings: Settings | None = None,
    queue: ReviewQueue | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(
        title="得物商品查验鉴别 Agent 平台",
        version="0.1.0",
        description="InspectionPlan DSL + LangGraph + 多模型证据融合 + HITL 复核",
    )
    pipeline = InspectionPipeline(settings)
    review_queue = queue or ReviewQueue(capacity=settings.review_queue_capacity)
    app.state.review_queue = review_queue

    require_agent = make_role_dependency(settings, Role.AGENT)
    require_reviewer = make_role_dependency(settings, Role.REVIEWER)
    require_admin = make_role_dependency(settings, Role.ADMIN)

    @app.exception_handler(ValueError)
    async def _value_error(_: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(ReviewConflictError)
    async def _conflict(_: Request, exc: ReviewConflictError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    # ---------- 运维探针 ----------

    @app.get("/healthz", tags=["ops"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "env": settings.env}

    @app.get("/readyz", tags=["ops"])
    async def readyz() -> dict[str, Any]:
        return {
            "plans": len(pipeline.repo.plans),
            "knowledge_docs": len(pipeline.kb),
            "review_queue": review_queue.summary(),
        }

    @app.get("/metrics", tags=["ops"], response_class=PlainTextResponse)
    async def metrics() -> str:
        """Prometheus 文本格式指标（零依赖实现，便于容器化部署）。"""

        s = review_queue.summary()
        lines = [
            "# HELP inspection_plans_loaded Number of loaded InspectionPlan definitions",
            "# TYPE inspection_plans_loaded gauge",
            f"inspection_plans_loaded {len(pipeline.repo.plans)}",
            "# HELP inspection_knowledge_docs Number of indexed knowledge documents",
            "# TYPE inspection_knowledge_docs gauge",
            f"inspection_knowledge_docs {len(pipeline.kb)}",
            "# HELP inspection_review_queue_total Review queue size by status",
            "# TYPE inspection_review_queue_total gauge",
        ]
        lines += [
            f'inspection_review_queue_total{{status="{k}"}} {v}'
            for k, v in s.items()
            if k != "total"
        ]
        lines += [
            "# HELP inspection_review_queue_size Total items in review queue",
            "# TYPE inspection_review_queue_size gauge",
            f"inspection_review_queue_size {s.get('total', 0)}",
        ]
        return "\n".join(lines) + "\n"

    # ---------- 查验入口 ----------

    @app.post("/api/v1/inspections", tags=["inspection"], status_code=201)
    async def create_inspection(
        payload: InspectionRequest,
        role: Role = Depends(require_agent),
    ) -> dict[str, Any]:
        result = await pipeline.run(payload)
        review = review_queue.enqueue(result.request_id, payload.item.item_id, result.conclusion)
        return {
            "request_id": result.request_id,
            "plan_id": result.plan_id,
            "submitted_by_role": role.value,
            "review_id": review.review_id if review else None,
            "conclusion": result.conclusion.model_dump(mode="json"),
        }

    # ---------- HITL 复核 ----------

    @app.get("/api/v1/reviews", tags=["review"])
    async def list_reviews(
        status_filter: ReviewStatus | None = Query(default=None, alias="status"),
        limit: int = Query(default=50, ge=1, le=200),
        _: Role = Depends(require_reviewer),
    ) -> dict[str, Any]:
        items = review_queue.list_items(status=status_filter, limit=limit)
        return {
            "items": [i.to_dict() for i in items],
            "summary": review_queue.summary(),
        }

    @app.get("/api/v1/reviews/{review_id}", tags=["review"])
    async def get_review(
        review_id: str,
        _: Role = Depends(require_reviewer),
    ) -> dict[str, Any]:
        return review_queue.get(review_id).to_dict()

    @app.post("/api/v1/reviews/{review_id}/claim", tags=["review"])
    async def claim_review(
        review_id: str,
        payload: ReviewClaimRequest,
        role: Role = Depends(require_reviewer),
    ) -> dict[str, Any]:
        item = review_queue.claim(review_id, actor=role.value)
        return item.to_dict()

    @app.post("/api/v1/reviews/{review_id}/resolve", tags=["review"])
    async def resolve_review(
        review_id: str,
        payload: ReviewResolveRequest,
        role: Role = Depends(require_reviewer),
    ) -> dict[str, Any]:
        item = review_queue.resolve(
            review_id, actor=role.value, decision=payload.decision, note=payload.note
        )
        return item.to_dict()

    @app.post("/api/v1/reviews/{review_id}/reject", tags=["review"])
    async def reject_review(
        review_id: str,
        payload: ReviewRejectRequest,
        role: Role = Depends(require_reviewer),
    ) -> dict[str, Any]:
        item = review_queue.reject(review_id, actor=role.value, note=payload.note)
        return item.to_dict()

    # ---------- 审计与反馈闭环 ----------

    @app.get("/api/v1/audit", tags=["audit"])
    async def audit_log(
        limit: int = Query(default=100, ge=1, le=500),
        _: Role = Depends(require_admin),
    ) -> dict[str, Any]:
        return {"entries": review_queue.audit_log(limit=limit)}

    @app.get("/api/v1/feedback-samples", tags=["audit"])
    async def feedback_samples(
        _: Role = Depends(require_admin),
    ) -> dict[str, Any]:
        """人工裁决沉淀的标注样本，用于模型评测与知识库更新。"""

        return {"samples": review_queue.feedback_samples()}

    return app


app = create_app()
