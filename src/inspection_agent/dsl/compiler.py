"""InspectionPlan DSL → 可执行 DAG 编译与计划仓库。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from inspection_agent.domain.enums import Category
from inspection_agent.dsl.schema import (
    InspectionPlan,
    PlanStep,
    PlanValidationError,
    load_plan_file,
)


@dataclass(frozen=True)
class CompiledDAG:
    """编译产物：分层（拓扑层）节点 + 计划元信息。"""

    plan_id: str
    version: str
    layers: list[list[str]]
    steps: dict[str, PlanStep]
    gates: tuple[str, ...] = field(default_factory=tuple)

    @property
    def execution_order(self) -> list[str]:
        return [s for layer in self.layers for s in layer]

    def dependents(self, step_id: str) -> list[str]:
        return [s.id for s in self.steps.values() if step_id in s.needs]


def compile_plan(plan: InspectionPlan) -> CompiledDAG:
    """Kahn 算法分层拓扑排序；同层节点可并发执行。"""

    errors = plan.validate_graph()
    if errors:
        raise PlanValidationError(errors)

    indegree = {s.id: len([d for d in s.needs if d in plan.step_map()]) for s in plan.steps}
    layers: list[list[str]] = []
    remaining = dict(indegree)
    ready = sorted([sid for sid, deg in remaining.items() if deg == 0])
    while ready:
        layers.append(ready)
        next_ready: list[str] = []
        for sid in ready:
            for step in plan.steps:
                if sid in step.needs:
                    remaining[step.id] -= 1
                    if remaining[step.id] == 0:
                        next_ready.append(step.id)
        ready = sorted(next_ready)
    return CompiledDAG(
        plan_id=plan.plan_id,
        version=plan.version,
        layers=layers,
        steps=plan.step_map(),
        gates=tuple(g.id for g in plan.gates),
    )


class PlanRepository:
    """按品类/型号/批次解析最匹配的计划（越具体优先级越高）。"""

    def __init__(self, plans: list[InspectionPlan] | None = None) -> None:
        self._plans: list[InspectionPlan] = list(plans or [])

    @classmethod
    def from_directory(cls, directory: Path) -> PlanRepository:
        plans = [load_plan_file(p) for p in sorted(directory.glob("*.y*ml"))]
        return cls(plans)

    def register(self, plan: InspectionPlan) -> None:
        errors = plan.validate_graph()
        if errors:
            raise PlanValidationError(errors)
        self._plans.append(plan)

    @property
    def plans(self) -> list[InspectionPlan]:
        return list(self._plans)

    def resolve(
        self,
        category: Category,
        model_code: str = "",
        production_batch: str = "",
        factory_code: str = "",
    ) -> InspectionPlan:
        """无匹配计划时抛 LookupError（上层转 422 + 人工处理）。"""

        candidates = [
            p
            for p in self._plans
            if p.applies_to.matches(category, model_code, production_batch, factory_code)
        ]
        if not candidates:
            raise LookupError(f"no inspection plan for category={category} model={model_code}")
        candidates.sort(key=lambda p: (p.applies_to.specificity(), p.version), reverse=True)
        return candidates[0]

    def compile_for(
        self,
        category: Category,
        model_code: str = "",
        production_batch: str = "",
        factory_code: str = "",
    ) -> CompiledDAG:
        return compile_plan(self.resolve(category, model_code, production_batch, factory_code))
