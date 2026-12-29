"""融合算法、OOD 识别与检索测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from inspection_agent.domain.enums import Decision, VerdictLabel
from inspection_agent.domain.models import Item, ModelVerdict
from inspection_agent.fusion.engine import (
    calibrate,
    label_of,
    logistic_fuse,
    logit,
    sigmoid,
)
from inspection_agent.fusion.ood import KnownCatalog, ood_score
from inspection_agent.kb.retriever import KnowledgeBase, tokenize
from inspection_agent.models.providers import softmax_temperature

pytestmark = pytest.mark.unit


def _verdict(feature: str, p: float, weight: float = 1.0, temp: float = 1.0) -> ModelVerdict:
    label = (
        VerdictLabel.COUNTERFEIT
        if p >= 0.6
        else VerdictLabel.AUTHENTIC
        if p <= 0.4
        else VerdictLabel.UNCERTAIN
    )
    return ModelVerdict(
        model_name="m",
        feature=feature,
        label=label,
        probability=p,
        temperature=temp,
        weight=weight,
    )


def test_sigmoid_logit_roundtrip() -> None:
    for p in (0.01, 0.25, 0.5, 0.9, 0.99):
        assert sigmoid(logit(p)) == pytest.approx(p, abs=1e-6)


def test_calibrate_flattens_when_temperature_above_one() -> None:
    assert calibrate(0.9, 2.0) < 0.9
    assert calibrate(0.9, 0.5) > 0.9
    with pytest.raises(ValueError, match="temperature must be positive"):
        calibrate(0.9, 0.0)


def test_weight_controls_influence() -> None:
    strong = [_verdict("a", 0.95, 3.0), _verdict("b", 0.05, 0.5)]
    weak = [_verdict("a", 0.95, 0.5), _verdict("b", 0.05, 3.0)]
    assert logistic_fuse(strong).fused_probability > logistic_fuse(weak).fused_probability


def test_prior_shifts_fused_probability() -> None:
    v = [_verdict("a", 0.6)]
    low = logistic_fuse(v, prior_probability=0.3).fused_probability
    high = logistic_fuse(v, prior_probability=0.7).fused_probability
    assert low < high


def test_single_verdict_has_no_conflict() -> None:
    result = logistic_fuse([_verdict("a", 0.99)])
    assert result.conflict is False
    assert result.conflict_score == 0.0
    assert result.agreement == 1.0


def test_conflicting_verdicts_force_manual_review() -> None:
    result = logistic_fuse([_verdict("a", 0.97), _verdict("b", 0.03)])
    assert result.conflict is True
    assert result.decision is Decision.MANUAL_REVIEW


def test_uncertain_zone_forces_manual_review() -> None:
    result = logistic_fuse([_verdict("a", 0.5), _verdict("b", 0.52)])
    assert result.decision is Decision.MANUAL_REVIEW


def test_margin_gate_blocks_decision() -> None:
    result = logistic_fuse([_verdict("a", 0.86), _verdict("b", 0.86)], min_margin=0.5)
    assert result.decision is Decision.MANUAL_REVIEW


def test_no_verdicts_never_auto_decides() -> None:
    result = logistic_fuse([])
    assert result.decision is Decision.MANUAL_REVIEW
    assert "无可用模型证据" in result.rationale


def test_calibrated_inputs_explain_contributions() -> None:
    result = logistic_fuse([_verdict("a", 0.8, 2.0, 1.5)])
    assert result.calibrated_inputs[0].logit_contribution == pytest.approx(
        2.0 * logit(calibrate(0.8, 1.5))
    )


def test_label_of_thresholds() -> None:
    assert label_of(0.9) is VerdictLabel.COUNTERFEIT
    assert label_of(0.5) is VerdictLabel.UNCERTAIN
    assert label_of(0.1) is VerdictLabel.AUTHENTIC


def test_ood_flags_unknown_model_and_batch(sneaker: Item) -> None:
    catalog = KnownCatalog.default()
    score, reasons = ood_score(sneaker, catalog)
    assert score == pytest.approx(0.0, abs=0.35)
    assert isinstance(reasons, list)


def test_ood_high_for_unseen_model(sneaker: Item) -> None:
    catalog = KnownCatalog.default()
    unseen = sneaker.model_copy(update={"model_code": "NEW-9999"})
    score, reasons = ood_score(unseen, catalog)
    assert score >= 0.6
    assert any("未在已知款式库" in r for r in reasons)


def test_ood_low_confidence_raises_score(sneaker: Item) -> None:
    catalog = KnownCatalog.default()
    base, _ = ood_score(sneaker, catalog)
    low, reasons = ood_score(sneaker, catalog, model_confidence=0.2)
    assert low > base
    assert any("置信度偏低" in r for r in reasons)


def test_ood_with_empty_catalog_is_stable(sneaker: Item) -> None:
    score, _ = ood_score(sneaker, KnownCatalog())
    assert 0.0 <= score <= 1.0


def test_tokenize_mixed_chinese_english() -> None:
    assert tokenize("Logo 轮廓 stitching") == ["logo", "轮", "廓", "stitching"]


def test_knowledge_base_recalls_relevant_doc() -> None:
    kb = KnowledgeBase.from_directory(Path("config/knowledge"))
    assert len(kb) >= 3
    hits = kb.search("中底走线 车线 针距 仿品", top_k=2)
    assert hits
    assert hits[0].doc_id == "sneaker-stitching"
    assert 0.0 <= hits[0].score <= 1.0


def test_knowledge_base_empty_returns_no_citation() -> None:
    assert KnowledgeBase().search("anything") == []


def test_knowledge_base_handles_missing_directory(tmp_path: Path) -> None:
    assert len(KnowledgeBase.from_directory(tmp_path / "nope")) == 0


def test_softmax_temperature_normalizes() -> None:
    probs = softmax_temperature([1.0, 2.0, 3.0], 1.0)
    assert sum(probs) == pytest.approx(1.0)
    sharper = softmax_temperature([1.0, 2.0, 3.0], 0.5)
    assert max(sharper) > max(probs)
