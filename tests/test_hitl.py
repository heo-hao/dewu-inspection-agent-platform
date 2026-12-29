"""HITL 复核队列、状态机与审计测试。"""

from __future__ import annotations

import pytest

from inspection_agent.domain.enums import Decision, ReviewStatus, RiskLevel
from inspection_agent.domain.models import Conclusion
from inspection_agent.hitl.queue import ReviewConflictError, ReviewQueue

pytestmark = pytest.mark.unit


def _conclusion(requires_review: bool, decision: Decision = Decision.MANUAL_REVIEW) -> Conclusion:
    return Conclusion(
        decision=decision,
        risk_level=RiskLevel.HIGH,
        confidence=0.55,
        fused_probability=0.52,
        requires_human_review=requires_review,
        evidence_chain_completeness=0.75,
        review_reasons=["模型冲突度 0.71 超过阈值"] if requires_review else [],
        evidence_ids=["ev_a", "ev_b"],
    )


def test_auto_conclusion_is_not_enqueued() -> None:
    queue = ReviewQueue()
    assert queue.enqueue("req-1", "item-1", _conclusion(False, Decision.AUTHENTIC)) is None
    assert queue.summary()["total"] == 0


def test_manual_review_conclusion_is_enqueued() -> None:
    queue = ReviewQueue()
    item = queue.enqueue("req-1", "item-1", _conclusion(True))
    assert item is not None
    assert item.review_id == "rev_000001"
    assert item.status is ReviewStatus.PENDING
    assert queue.summary() == {
        "pending": 1,
        "claimed": 0,
        "resolved": 0,
        "rejected": 0,
        "total": 1,
    }


def test_queue_respects_capacity() -> None:
    queue = ReviewQueue(capacity=1)
    queue.enqueue("req-1", "item-1", _conclusion(True))
    with pytest.raises(ReviewConflictError, match="queue is full"):
        queue.enqueue("req-2", "item-2", _conclusion(True))


def test_claim_transitions_and_prevents_double_claim() -> None:
    queue = ReviewQueue()
    item = queue.enqueue("req-1", "item-1", _conclusion(True))
    assert item is not None
    claimed = queue.claim(item.review_id, actor="reviewer")
    assert claimed.status is ReviewStatus.CLAIMED
    assert claimed.claimed_by == "reviewer"
    with pytest.raises(ReviewConflictError, match="cannot claim"):
        queue.claim(item.review_id, actor="another-reviewer")


def test_resolve_requires_concrete_decision_and_note() -> None:
    queue = ReviewQueue()
    item = queue.enqueue("req-1", "item-1", _conclusion(True))
    assert item is not None
    with pytest.raises(ValueError, match="concrete decision"):
        queue.resolve(item.review_id, "reviewer", Decision.MANUAL_REVIEW, "note")
    with pytest.raises(ValueError, match="note is required"):
        queue.resolve(item.review_id, "reviewer", Decision.AUTHENTIC, "   ")


def test_resolve_records_decision_and_feeds_back() -> None:
    queue = ReviewQueue()
    item = queue.enqueue("req-1", "item-1", _conclusion(True))
    assert item is not None
    resolved = queue.resolve(
        item.review_id, "reviewer", Decision.COUNTERFEIT, "走线针距异常，判定仿品"
    )
    assert resolved.status is ReviewStatus.RESOLVED
    assert resolved.reviewer_decision is Decision.COUNTERFEIT
    assert resolved.resolved_at is not None

    samples = queue.feedback_samples()
    assert len(samples) == 1
    assert samples[0]["expected"] == "counterfeit"
    assert samples[0]["model_decision"] == "manual_review"


def test_resolved_item_cannot_be_resolved_or_rejected_again() -> None:
    queue = ReviewQueue()
    item = queue.enqueue("req-1", "item-1", _conclusion(True))
    assert item is not None
    queue.resolve(item.review_id, "reviewer", Decision.AUTHENTIC, "证据充分")
    with pytest.raises(ReviewConflictError, match="already resolved"):
        queue.resolve(item.review_id, "reviewer", Decision.COUNTERFEIT, "改判")
    with pytest.raises(ReviewConflictError, match="already resolved"):
        queue.reject(item.review_id, "reviewer", "退回")


def test_reject_requires_note_and_keeps_decision_empty() -> None:
    queue = ReviewQueue()
    item = queue.enqueue("req-1", "item-1", _conclusion(True))
    assert item is not None
    with pytest.raises(ValueError, match="reject note is required"):
        queue.reject(item.review_id, "reviewer", "")
    rejected = queue.reject(item.review_id, "reviewer", "关键图缺失，需补拍鞋垫标")
    assert rejected.status is ReviewStatus.REJECTED
    assert rejected.reviewer_decision is None
    assert queue.feedback_samples() == []


def test_unknown_review_raises_conflict_error() -> None:
    queue = ReviewQueue()
    with pytest.raises(ReviewConflictError, match="not found"):
        queue.get("rev_missing")


def test_list_items_filters_by_status() -> None:
    queue = ReviewQueue()
    first = queue.enqueue("req-1", "item-1", _conclusion(True))
    queue.enqueue("req-2", "item-2", _conclusion(True))
    assert first is not None
    queue.claim(first.review_id, "reviewer")

    pending = queue.list_items(status=ReviewStatus.PENDING)
    claimed = queue.list_items(status=ReviewStatus.CLAIMED)
    assert len(pending) == 1
    assert len(claimed) == 1
    assert len(queue.list_items()) == 2
    assert len(queue.list_items(limit=1)) == 1


def test_audit_log_records_every_transition() -> None:
    queue = ReviewQueue()
    item = queue.enqueue("req-1", "item-1", _conclusion(True))
    assert item is not None
    queue.claim(item.review_id, "reviewer")
    queue.resolve(item.review_id, "reviewer", Decision.AUTHENTIC, "工艺特征一致")

    actions = [e["action"] for e in queue.audit_log()]
    assert actions == ["enqueued", "claimed", "resolved:authentic"]
    assert all(e["review_id"] == item.review_id for e in queue.audit_log())
    assert queue.audit_log(limit=1)[0]["action"] == "resolved:authentic"


def test_review_item_dict_exposes_evidence_chain() -> None:
    queue = ReviewQueue()
    item = queue.enqueue("req-1", "item-1", _conclusion(True))
    assert item is not None
    payload = item.to_dict()
    assert payload["evidence_ids"] == ["ev_a", "ev_b"]
    assert payload["status"] == "pending"
    assert payload["reviewer_decision"] is None
    assert payload["review_reasons"]
