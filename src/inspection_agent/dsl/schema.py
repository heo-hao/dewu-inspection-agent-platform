"""InspectionPlan DSL：以声明式方式描述「某品类/型号/批次需要做哪些查验步骤」。

设计目标（对应业务痛点）：
- 品类鉴别点差异大 → 按 ``applies_to`` 精确选择计划；
- 固定流程易漏检 → 必查证据（``required_evidence``）与门禁（``gates``）强制校验；
- 不写死执行顺序 → 步骤间 ``needs`` 声明依赖，由编译器生成 DAG。
"""

from __future__ import annotations

from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from inspection_agent.domain.enums import Category, ImageRole

StepKind = Literal["image_quality", "ocr", "visual_model", "retrieval", "fusion", "policy"]

# DFS 三色标记（算法内部使用，模块级常量避免函数内大写变量）
_WHITE, _GREY, _BLACK = 0, 1, 2


class PlanValidationError(ValueError):
    """DSL 非法（缺字段、悬空依赖、环、重名步骤等）。"""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("; ".join(errors))


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class PlanScope(_Strict):
    """计划适用范围：品类必填；型号/批次为空表示通配。"""

    category: Category
    model_codes: list[str] = Field(default_factory=list)
    production_batches: list[str] = Field(default_factory=list)
    factory_codes: list[str] = Field(default_factory=list)

    def matches(self, category: Category, model_code: str, batch: str, factory: str) -> bool:
        if self.category != category:
            return False
        scope_ok = not self.model_codes or model_code in self.model_codes
        batch_ok = not self.production_batches or batch in self.production_batches
        factory_ok = not self.factory_codes or factory in self.factory_codes
        return scope_ok and batch_ok and factory_ok

    def specificity(self) -> int:
        return len(self.model_codes) + len(self.production_batches) + len(self.factory_codes)


class PlanStep(_Strict):
    """一个查验原子步骤（编译后对应 DAG 节点）。"""

    id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,48}$")
    kind: StepKind
    title: str = ""
    needs: list[str] = Field(default_factory=list)
    optional: bool = False
    depends_on_evidence: list[ImageRole] = Field(default_factory=list)
    timeout_s: float | None = Field(default=None, gt=0.0, le=60.0)
    params: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _no_self_dependency(self) -> PlanStep:
        if self.id in self.needs:
            raise ValueError(f"step {self.id!r} cannot depend on itself")
        return self


class Gate(_Strict):
    """门禁：证据缺失或质量不达标时，禁止进入判定，强制转人工/补拍。"""

    id: str
    when: Literal["before_fusion", "before_decision"]
    required_evidence: list[ImageRole] = Field(default_factory=list)
    min_quality: float | None = Field(default=None, ge=0.0, le=1.0)
    on_fail: Literal["manual_review", "request_resupply"] = "manual_review"
    message: str = ""


class InspectionPlan(_Strict):
    """一份可版本化的动态查验计划。"""

    plan_id: str = Field(pattern=r"^[a-z][a-z0-9_\-]{2,48}$")
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    description: str = ""
    applies_to: PlanScope
    required_evidence: list[ImageRole] = Field(default_factory=list)
    gates: list[Gate] = Field(default_factory=list)
    steps: list[PlanStep]
    weights: dict[str, float] = Field(default_factory=dict)

    @field_validator("steps")
    @classmethod
    def _non_empty(cls, v: list[PlanStep]) -> list[PlanStep]:
        if not v:
            raise ValueError("plan must define at least one step")
        return v

    def validate_graph(self) -> list[str]:
        """返回全部结构错误（不抛异常，便于批量校验）。"""

        errors: list[str] = []
        ids = [s.id for s in self.steps]
        dupes = {i for i in ids if ids.count(i) > 1}
        if dupes:
            errors.append(f"duplicate step ids: {sorted(dupes)}")
        known = set(ids)
        for step in self.steps:
            for dep in step.needs:
                if dep not in known:
                    errors.append(f"step {step.id!r} has dangling dependency {dep!r}")
        cycle = _find_cycle({s.id: s.needs for s in self.steps})
        if cycle:
            errors.append("dependency cycle: " + " -> ".join(cycle))
        gate_ids = [g.id for g in self.gates]
        dup_gates = {g for g in gate_ids if gate_ids.count(g) > 1}
        if dup_gates:
            errors.append(f"duplicate gate ids: {sorted(dup_gates)}")
        return errors

    def step_map(self) -> dict[str, PlanStep]:
        return {s.id: s for s in self.steps}


def _find_cycle(graph: dict[str, list[str]]) -> list[str]:
    """迭代式 DFS 找环，返回环上节点序列（无环返回空列表）。"""

    color = dict.fromkeys(graph, _WHITE)
    for start in graph:
        if color[start] != _WHITE:
            continue
        stack: list[tuple[str, int]] = [(start, 0)]
        path: list[str] = []
        while stack:
            node, idx = stack.pop()
            if idx == 0:
                color[node] = _GREY
                path.append(node)
            deps = [d for d in graph.get(node, []) if d in graph]
            if idx < len(deps):
                stack.append((node, idx + 1))
                nxt = deps[idx]
                if color[nxt] == _WHITE:
                    stack.append((nxt, 0))
                elif color[nxt] == _GREY:
                    return [*path[path.index(nxt) :], nxt]
            else:
                color[node] = _BLACK
                path.pop()
    return []


def load_plan_from_text(text: str) -> InspectionPlan:
    """解析 YAML 文本并做结构校验。"""

    raw = yaml.safe_load(text)
    if not isinstance(raw, dict):
        raise PlanValidationError(["plan document must be a mapping"])
    try:
        plan = InspectionPlan.model_validate(raw)
    except Exception as exc:  # pydantic ValidationError
        raise PlanValidationError([str(exc)]) from exc
    errors = plan.validate_graph()
    if errors:
        raise PlanValidationError(errors)
    return plan


def load_plan_file(path: Any) -> InspectionPlan:
    from pathlib import Path

    return load_plan_from_text(Path(path).read_text(encoding="utf-8"))
