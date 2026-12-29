"""核心逻辑单元测试：DSL 编译、融合、OOD、管线端到端。"""

from __future__ import annotations

import pytest

from inspection_agent.domain.enums import Decision, ImageRole, VerdictLabel
from inspection_agent.domain.models import EvidenceImage, InspectionRequest, Item, ModelVerdict
from inspection_agent.dsl.compiler import PlanRepository
from inspection_agent.dsl.schema import PlanValidationError, load_plan_from_text
from inspection_agent.fusion.engine import calibrate, logistic_fuse
from inspection_agent.graph.pipeline import InspectionPipeline

pytestmark = pytest.mark.unit


def _item(category: str = "sneaker") -> Item:
    return Item(
        item_id="i-1",
        category=category,
        sku_id="SKU-1",
        model_code="DZ5485-612",
        production_batch="2025Q1",
        factory_code="XC",
    )


def _images(anomaly: float = 0.0) -> list[EvidenceImage]:
    roles = [
        ImageRole.OVERVIEW,
        ImageRole.LOGO,
        ImageRole.STITCHING,
        ImageRole.INNER_LABEL,
        ImageRole.BOX_LABEL,
    ]
    return [
        EvidenceImage(image_id=f"img-{i}", role=r, raw={"anomaly": anomaly})
        for i, r in enumerate(roles)
    ]


def test_compile_plan_is_layered() -> None:
    repo = PlanRepository.from_directory(__import__("pathlib").Path("config/plans"))
    dag = repo.compile_for("sneaker")
    assert dag.layers[0] == ["image_quality"]
    assert "fusion" in dag.execution_order
    assert dag.execution_order.index("image_quality") < dag.execution_order.index("ocr")


def test_plan_rejects_cycle() -> None:
    text = """
plan_id: bad-plan
version: 1.0.0
applies_to: {category: sneaker}
steps:
  - {id: aaa, kind: ocr, needs: [bbb]}
  - {id: bbb, kind: ocr, needs: [aaa]}
"""
    with pytest.raises(PlanValidationError, match="cycle"):
        load_plan_from_text(text)


def test_temperature_calibration_moves_toward_half() -> None:
    assert 0.5 < calibrate(0.9, 2.0) < 0.9
    assert calibrate(0.9, 0.5) > 0.9


def test_fusion_conflict_forces_manual_review() -> None:
    verdicts = [
        ModelVerdict(
            model_name="m1",
            feature="logo",
            label=VerdictLabel.COUNTERFEIT,
            probability=0.95,
            temperature=1.0,
            weight=1.0,
        ),
        ModelVerdict(
            model_name="m2",
            feature="stitch",
            label=VerdictLabel.AUTHENTIC,
            probability=0.05,
            temperature=1.0,
            weight=1.0,
        ),
    ]
    result = logistic_fuse(verdicts)
    assert result.decision is Decision.MANUAL_REVIEW
    assert result.conflict is True


def test_fusion_agreement_yields_confident_decision() -> None:
    verdicts = [
        ModelVerdict(
            model_name=f"m{i}",
            feature=f"f{i}",
            label=VerdictLabel.COUNTERFEIT,
            probability=0.97,
            temperature=1.0,
            weight=1.0,
        )
        for i in range(3)
    ]
    assert logistic_fuse(verdicts).decision is Decision.COUNTERFEIT


def test_no_verdicts_never_auto_decides() -> None:
    result = logistic_fuse([])
    assert result.decision is Decision.MANUAL_REVIEW
    assert result.rationale


async def test_pipeline_end_to_end_returns_traceable_conclusion() -> None:
    pipeline = InspectionPipeline()
    req = InspectionRequest(item=_item(), images=_images(anomaly=0.0))
    result = await pipeline.run(req)
    assert result.conclusion.evidence_ids
    assert 0.0 <= result.conclusion.confidence <= 1.0
    assert result.conclusion.model_or_policy_version.startswith("sneaker-default@")


async def test_anomalous_images_do_not_auto_authenticate() -> None:
    pipeline = InspectionPipeline()
    req = InspectionRequest(item=_item(), images=_images(anomaly=0.95))
    result = await pipeline.run(req)
    assert result.conclusion.decision in {Decision.MANUAL_REVIEW, Decision.COUNTERFEIT}
