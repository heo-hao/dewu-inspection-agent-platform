"""DSL 校验与编译测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from inspection_agent.domain.enums import Category
from inspection_agent.dsl.compiler import PlanRepository, compile_plan
from inspection_agent.dsl.schema import (
    Gate,
    InspectionPlan,
    PlanScope,
    PlanStep,
    PlanValidationError,
    load_plan_from_text,
)

pytestmark = pytest.mark.unit

PLANS_DIR = Path("config/plans")


def _plan(steps: list[PlanStep], gates: list[Gate] | None = None) -> InspectionPlan:
    return InspectionPlan(
        plan_id="unit-plan",
        version="1.0.0",
        applies_to=PlanScope(category=Category.SNEAKER),
        steps=steps,
        gates=gates or [],
    )


def test_compiles_config_plans_into_layers() -> None:
    repo = PlanRepository.from_directory(PLANS_DIR)
    assert len(repo.plans) >= 2
    for plan in repo.plans:
        dag = compile_plan(plan)
        assert dag.layers[0] == ["image_quality"]
        assert dag.execution_order[0] == "image_quality"


def test_resolve_prefers_more_specific_plan() -> None:
    repo = PlanRepository.from_directory(PLANS_DIR)
    generic = repo.resolve(Category.SNEAKER)
    specific = repo.resolve(Category.SNEAKER, model_code="DZ5485-612")
    assert generic.plan_id == "sneaker-default"
    assert specific.plan_id == "sneaker-default"


def test_resolve_unknown_category_raises_lookup_error() -> None:
    repo = PlanRepository([_plan([PlanStep(id="oq", kind="ocr")])])
    with pytest.raises(LookupError, match="no inspection plan"):
        repo.resolve(Category.COSMETIC)


def test_unknown_field_is_rejected() -> None:
    with pytest.raises(PlanValidationError):
        load_plan_from_text(
            "plan_id: p1\nversion: 1.0.0\napplies_to: {category: sneaker}\n"
            "steps:\n  - {id: aa, kind: ocr}\nunexpected: 1\n"
        )


def test_empty_steps_rejected() -> None:
    with pytest.raises(PlanValidationError):
        load_plan_from_text(
            "plan_id: p1\nversion: 1.0.0\napplies_to: {category: sneaker}\nsteps: []\n"
        )


def test_duplicate_step_ids_detected() -> None:
    plan = _plan([PlanStep(id="dup", kind="ocr"), PlanStep(id="dup", kind="ocr")])
    assert any("duplicate step ids" in e for e in plan.validate_graph())


def test_dangling_dependency_detected() -> None:
    plan = _plan([PlanStep(id="aa", kind="ocr", needs=["missing"])])
    assert any("dangling dependency" in e for e in plan.validate_graph())


def test_duplicate_gate_ids_detected() -> None:
    plan = _plan(
        [PlanStep(id="aa", kind="ocr")],
        gates=[Gate(id="g", when="before_fusion"), Gate(id="g", when="before_decision")],
    )
    assert any("duplicate gate ids" in e for e in plan.validate_graph())


def test_self_dependency_rejected() -> None:
    with pytest.raises(Exception, match="cannot depend on itself"):
        PlanStep(id="aa", kind="ocr", needs=["aa"])


def test_layers_group_independent_steps() -> None:
    plan = _plan(
        [
            PlanStep(id="root", kind="image_quality"),
            PlanStep(id="left", kind="ocr", needs=["root"]),
            PlanStep(id="right", kind="visual_model", needs=["root"]),
            PlanStep(id="join", kind="fusion", needs=["left", "right"]),
        ]
    )
    dag = compile_plan(plan)
    assert dag.layers == [["root"], ["left", "right"], ["join"]]
    assert dag.dependents("root") == ["left", "right"]


def test_compile_rejects_cycle() -> None:
    plan = _plan(
        [
            PlanStep(id="aa", kind="ocr", needs=["bb"]),
            PlanStep(id="bb", kind="ocr", needs=["aa"]),
        ]
    )
    with pytest.raises(PlanValidationError, match="cycle"):
        compile_plan(plan)


def test_register_rejects_invalid_plan() -> None:
    repo = PlanRepository()
    bad = _plan([PlanStep(id="aa", kind="ocr", needs=["nope"])])
    with pytest.raises(PlanValidationError):
        repo.register(bad)
