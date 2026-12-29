"""鉴别 Agent：按计划声明的判别点并发调用视觉模型，产出模型原始判别证据。"""

from __future__ import annotations

import asyncio
from typing import Any

from inspection_agent.domain.enums import EvidenceKind
from inspection_agent.domain.models import Evidence, ModelVerdict


async def run_features(
    ctx: Any,
    provider: Any,
    features: list[str],
    weights: dict[str, float],
    *,
    timeout_s: float,
    max_concurrency: int = 4,
) -> tuple[list[ModelVerdict], Evidence]:
    """并发调用各判别点模型；单点超时/失败不影响其他判别点。"""

    sem = asyncio.Semaphore(max_concurrency)

    async def one(feature: str) -> ModelVerdict | None:
        async with sem:
            try:
                v: ModelVerdict = await asyncio.wait_for(
                    provider.judge_feature(
                        item=ctx.item,
                        images=ctx.images,
                        feature=feature,
                        task_id=f"{ctx.request_id}:{feature}",
                    ),
                    timeout=timeout_s,
                )
                v.weight = weights.get(feature, v.weight)
                return v
            except (TimeoutError, Exception):
                return None

    results = await asyncio.gather(*(one(f) for f in features))
    verdicts = [v for v in results if v is not None]
    failed = len(features) - len(verdicts)
    summary = f"判别点 {len(verdicts)}/{len(features)} 返回有效判别" + (
        f"，{failed} 个超时/失败（已降级跳过）" if failed else ""
    )
    ev = Evidence(
        evidence_id=f"ev_visual_{ctx.request_id}",
        kind=EvidenceKind.VISUAL_MODEL,
        source="VisualModelAgent",
        summary=summary,
        confidence=1.0 if not failed else max(0.3, len(verdicts) / max(len(features), 1)),
        payload={
            "verdicts": [v.model_dump(mode="json") for v in verdicts],
            "failed_features": [f for f in features if all(v.feature != f for v in verdicts)],
        },
    )
    return verdicts, ev
