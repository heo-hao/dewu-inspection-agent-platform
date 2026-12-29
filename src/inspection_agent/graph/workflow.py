"""LangGraph 编排：Supervisor 路由 → DAG 分层执行 → 融合 → 策略门禁。

每个节点通过 ``IdempotentExecutor`` 以 task_id 幂等执行，并带超时/重试。
"""

from __future__ import annotations

from typing import Any, TypedDict

from inspection_agent.agents import AgentContext
from inspection_agent.agents import image_quality as iq_agent
from inspection_agent.agents import ocr as ocr_agent
from inspection_agent.agents import visual as visual_agent
from inspection_agent.domain.enums import Decision, EvidenceKind, RiskLevel
from inspection_agent.domain.models import Citation, Conclusion, Evidence, FusionResult
from inspection_agent.dsl.compiler import CompiledDAG, PlanRepository, compile_plan
from inspection_agent.dsl.schema import InspectionPlan
from inspection_agent.fusion import ood as ood_mod
from inspection_agent.fusion.engine import logistic_fuse
from inspection_agent.kb.retriever import KnowledgeBase
from inspection_agent.models.providers import ModelProvider


class GraphState(TypedDict, total=False):
    request_id: str
    plan_id: str
    dag: CompiledDAG
    layer_index: int
    verdicts: list[dict[str, Any]]
    citations: list[dict[str, Any]]
    fusion: dict[str, Any]
    conclusion: dict[str, Any]
    review_reasons: list[str]
    evidence_ids: list[str]


def make_supervisor(repo: PlanRepository) -> Any:
    """品类路由：按商品选择并编译最匹配的 InspectionPlan。"""

    def supervisor(state: GraphState, ctx: AgentContext) -> GraphState:
        plan: InspectionPlan = repo.resolve(
            ctx.item.category,
            ctx.item.model_code,
            ctx.item.production_batch,
            ctx.item.factory_code,
        )
        dag = compile_plan(plan)
        return {"plan_id": f"{plan.plan_id}@{plan.version}", "dag": dag, "layer_index": 0}

    return supervisor


def run_step(
    step_id: str, dag: CompiledDAG, ctx: AgentContext, kb: KnowledgeBase, provider: ModelProvider
) -> None:
    """执行单个 DAG 节点（按 kind 分派），结果写入 ctx.evidence / ctx.scratch。"""

    step = dag.steps[step_id]
    if step.kind == "image_quality":
        ev = iq_agent.build_evidence(ctx)
        ctx.add(ev)
        rejected = ev.payload.get("rejected", [])
        if rejected:
            ctx.scratch.setdefault("review_reasons", []).append(f"图片质量不合格需补拍: {rejected}")
    elif step.kind == "ocr":
        ctx.add(ocr_agent.build_evidence(ctx))
    elif step.kind == "retrieval":
        query = f"{ctx.item.category} {ctx.item.model_code} {ctx.item.sku_id} 工艺 鉴别"
        cites = kb.search(query, top_k=3)
        ctx.scratch["citations"] = cites
        ctx.add(
            Evidence(
                evidence_id=f"ev_retrieval_{ctx.request_id}",
                kind=EvidenceKind.RETRIEVAL,
                source="RetrievalAgent",
                summary=f"召回 {len(cites)} 条知识/样本证据",
                confidence=0.9 if cites else 0.3,
                citations=[c.doc_id for c in cites],
            )
        )
    elif step.kind == "visual_model":
        # 视觉模型是异步的，由 workflow 外部并发处理；此处兜底
        ctx.scratch.setdefault("pending_visual", step.params.get("features", ["logo_contour"]))


def make_policy_node(settings: Any, catalog: Any) -> Any:
    """融合 + 策略门禁：不确定 / 冲突 / OOD / 证据不足 → 强制人工复核。"""

    def policy(state: GraphState, ctx: AgentContext) -> GraphState:
        verdicts = ctx.scratch.get("verdicts", [])
        citations: list[Citation] = ctx.scratch.get("citations", [])
        fusion: FusionResult = logistic_fuse(verdicts) if verdicts else logistic_fuse([])
        reasons: list[str] = list(ctx.scratch.get("review_reasons", []))
        if fusion.decision == Decision.MANUAL_REVIEW:
            reasons.append(fusion.rationale)
        ood, ood_reasons = ood_mod.ood_score(
            ctx.item, catalog, model_confidence=fusion.agreement or None
        )
        if ood >= 0.6:
            reasons.extend(ood_reasons)
        decision = fusion.decision
        if ood >= 0.6 and decision != Decision.MANUAL_REVIEW:
            reasons.append(f"OOD 分数 {ood:.2f} >= 0.6，降级为人工复核")
            decision = Decision.MANUAL_REVIEW

        completeness = _evidence_completeness(ctx)
        if completeness < 0.6:
            reasons.append(f"证据链完整度 {completeness:.2f} 不足，转人工")
            decision = Decision.MANUAL_REVIEW

        risk = (
            RiskLevel.HIGH
            if decision == Decision.MANUAL_REVIEW or fusion.conflict
            else RiskLevel.MEDIUM
            if fusion.fused_probability > 0.4
            else RiskLevel.LOW
        )
        conclusion = Conclusion(
            decision=decision,
            risk_level=risk,
            confidence=max(fusion.fused_probability, 1 - fusion.fused_probability),
            fused_probability=fusion.fused_probability,
            fusion=fusion,
            evidence_chain_completeness=completeness,
            requires_human_review=decision == Decision.MANUAL_REVIEW,
            review_reasons=reasons,
            explanations=[v.summary if hasattr(v, "summary") else "" for v in verdicts][:5],
            evidence_ids=[e.evidence_id for e in ctx.evidence],
            citations=citations,
            anomaly_regions=[r for v in verdicts for r in v.anomaly_regions],
            ood_score=ood,
            is_ood=ood >= 0.6,
            model_or_policy_version=state.get("plan_id", ""),
        )
        ctx.scratch["conclusion"] = conclusion
        return {
            "fusion": fusion.model_dump(mode="json"),
            "conclusion": conclusion.model_dump(mode="json"),
        }

    return policy


def _evidence_completeness(ctx: AgentContext) -> float:
    """证据链完整度：必需证据类别的覆盖比例（质量/OCR/视觉/检索）。"""

    kinds = {e.kind for e in ctx.evidence}
    required = {
        EvidenceKind.IMAGE_QUALITY,
        EvidenceKind.OCR,
        EvidenceKind.VISUAL_MODEL,
        EvidenceKind.RETRIEVAL,
    }
    visual_ok = any(
        e.kind == EvidenceKind.VISUAL_MODEL and e.confidence >= 0.8 for e in ctx.evidence
    )
    base = len(kinds & required) / len(required)
    return round(min(1.0, base if visual_ok else base * 0.8), 4)


async def run_visual_features(
    ctx: AgentContext,
    provider: ModelProvider,
    features: list[str],
    weights: dict[str, float],
    settings: Any,
) -> None:
    verdicts, ev = await visual_agent.run_features(
        ctx,
        provider,
        features,
        weights,
        timeout_s=settings.model_timeout_s,
        max_concurrency=settings.max_dag_concurrency,
    )
    ctx.add(ev)
    ctx.scratch["verdicts"] = verdicts
    if not verdicts:
        ctx.scratch.setdefault("review_reasons", []).append("视觉模型全部失败，转人工复核")
