"""端到端执行管线：Supervisor → DAG → 融合/门禁 → HITL 入队。"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from inspection_agent.agents import AgentContext
from inspection_agent.config import Settings
from inspection_agent.domain.models import Conclusion, InspectionRequest
from inspection_agent.dsl.compiler import PlanRepository, compile_plan
from inspection_agent.fusion import ood as ood_mod
from inspection_agent.graph import workflow as wf
from inspection_agent.kb.retriever import KnowledgeBase
from inspection_agent.models.providers import ModelProvider, build_provider
from inspection_agent.tools.checkpoints import IdempotentExecutor


@dataclass
class PipelineResult:
    request_id: str
    plan_id: str
    conclusion: Conclusion
    layers: list[list[str]]
    snapshot: dict[str, Any]


class InspectionPipeline:
    """无状态管线（可并发调用）；依赖均可注入以便测试。"""

    def __init__(
        self,
        settings: Settings | None = None,
        repo: PlanRepository | None = None,
        kb: KnowledgeBase | None = None,
        provider: ModelProvider | None = None,
        catalog: ood_mod.KnownCatalog | None = None,
    ) -> None:
        self.settings = settings or Settings()
        self.repo = repo or PlanRepository.from_directory(self.settings.plans_dir)
        self.kb = kb or KnowledgeBase.from_directory(self.settings.knowledge_dir)
        self.provider = provider or build_provider(self.settings)
        self.catalog = catalog or ood_mod.KnownCatalog.default()
        self.executor = IdempotentExecutor(max_attempts=self.settings.node_max_retries)

    async def run(self, request: InspectionRequest) -> PipelineResult:
        request_id = request.request_id or f"req_{uuid.uuid4().hex[:12]}"
        ctx = AgentContext(
            request_id=request_id,
            item=request.item,
            images=request.images,
            settings=self.settings,
            executor=self.executor,
        )
        plan = self.repo.resolve(
            request.item.category,
            request.item.model_code,
            request.item.production_batch,
            request.item.factory_code,
        )
        dag = compile_plan(plan)
        plan_label = f"{plan.plan_id}@{plan.version}"

        for layer in dag.layers:
            for step_id in layer:
                step = dag.steps[step_id]
                if step.kind == "visual_model":
                    features = step.params.get("features", ["logo_contour", "stitching_pattern"])
                    await wf.run_visual_features(
                        ctx, self.provider, list(features), plan.weights, self.settings
                    )
                elif step.kind in {"fusion", "policy"}:
                    continue  # 交由统一策略节点处理
                else:
                    wf.run_step(step_id, dag, ctx, self.kb, self.provider)

        policy = wf.make_policy_node(self.settings, self.catalog)
        policy({"plan_id": plan_label}, ctx)
        conclusion: Conclusion = ctx.scratch["conclusion"]
        conclusion.model_or_policy_version = plan_label
        return PipelineResult(
            request_id=request_id,
            plan_id=plan_label,
            conclusion=conclusion,
            layers=dag.layers,
            snapshot={"evidence": [e.model_dump(mode="json") for e in ctx.evidence]},
        )
