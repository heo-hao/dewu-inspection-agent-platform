"""Human-in-the-Loop 复核队列与审计日志。

设计要点：
- 只有 ``requires_human_review`` 的结论才入队，队列有状态机：pending → claimed → resolved；
- 认领（claim）带乐观锁语义：已被他人认领的条目不可重复认领（409）；
- 每次状态迁移都写审计记录（谁、何时、做了什么、理由），供合规审计与模型反馈闭环；
- 复核裁决会回写为标注样本，用于后续模型评测与知识库更新。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime

from inspection_agent.domain.enums import Decision, ReviewStatus
from inspection_agent.domain.models import Conclusion


class ReviewConflictError(RuntimeError):
    """状态机冲突：条目已认领 / 已结案 / 不存在。"""


def _now() -> datetime:
    return datetime.now(tz=UTC)


@dataclass
class AuditEntry:
    """一条审计记录（append-only）。"""

    at: datetime
    actor: str
    action: str
    review_id: str
    detail: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "at": self.at.isoformat(),
            "actor": self.actor,
            "action": self.action,
            "review_id": self.review_id,
            "detail": self.detail,
        }


@dataclass
class ReviewItem:
    """复核条目：承载结论、证据链与 reviewer 裁决。"""

    review_id: str
    request_id: str
    item_id: str
    conclusion: Conclusion
    status: ReviewStatus = ReviewStatus.PENDING
    claimed_by: str | None = None
    claimed_at: datetime | None = None
    reviewer_decision: Decision | None = None
    reviewer_note: str = ""
    resolved_at: datetime | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "review_id": self.review_id,
            "request_id": self.request_id,
            "item_id": self.item_id,
            "status": self.status.value,
            "claimed_by": self.claimed_by,
            "reviewer_decision": (self.reviewer_decision.value if self.reviewer_decision else None),
            "reviewer_note": self.reviewer_note,
            "review_reasons": self.conclusion.review_reasons,
            "fused_probability": self.conclusion.fused_probability,
            "risk_level": self.conclusion.risk_level.value,
            "evidence_ids": self.conclusion.evidence_ids,
            "citations": [c.model_dump(mode="json") for c in self.conclusion.citations],
            "created_at": self.conclusion.generated_at.isoformat(),
        }


class ReviewQueue:
    """线程安全的复核队列 + 审计日志（内存实现，生产可替换为 MySQL/Redis）。"""

    def __init__(self, capacity: int = 10_000) -> None:
        self._items: dict[str, ReviewItem] = {}
        self._audit: list[AuditEntry] = []
        self._lock = threading.RLock()
        self._capacity = capacity
        self._seq = 0

    # ---------- 写入路径 ----------

    def enqueue(self, request_id: str, item_id: str, conclusion: Conclusion) -> ReviewItem | None:
        """仅当结论要求人工复核时入队；否则返回 None。"""

        if not conclusion.requires_human_review:
            return None
        with self._lock:
            if len(self._items) >= self._capacity:
                raise ReviewConflictError("review queue is full")
            self._seq += 1
            review_id = f"rev_{self._seq:06d}"
            item = ReviewItem(
                review_id=review_id,
                request_id=request_id,
                item_id=item_id,
                conclusion=conclusion,
            )
            self._items[review_id] = item
            self._log("system", "enqueued", review_id, "; ".join(conclusion.review_reasons)[:200])
            return item

    def claim(self, review_id: str, actor: str) -> ReviewItem:
        """认领复核：只有 pending 可认领；并发认领时后者 409。"""

        with self._lock:
            item = self._get(review_id)
            if item.status is not ReviewStatus.PENDING:
                raise ReviewConflictError(
                    f"review {review_id} is {item.status.value}, cannot claim"
                )
            item.status = ReviewStatus.CLAIMED
            item.claimed_by = actor
            item.claimed_at = _now()
            self._log(actor, "claimed", review_id)
            return item

    def resolve(
        self,
        review_id: str,
        actor: str,
        decision: Decision,
        note: str = "",
    ) -> ReviewItem:
        """给出人工资格结论：必须携带决定与理由，写审计并沉淀为反馈样本。"""

        if decision is Decision.MANUAL_REVIEW:
            raise ValueError("reviewer must give a concrete decision, not another manual_review")
        if not note.strip():
            raise ValueError("reviewer note is required for auditability")
        with self._lock:
            item = self._get(review_id)
            if item.status is ReviewStatus.RESOLVED:
                raise ReviewConflictError(f"review {review_id} already resolved")
            item.status = ReviewStatus.RESOLVED
            item.reviewer_decision = decision
            item.reviewer_note = note
            item.resolved_at = _now()
            if item.claimed_by is None:
                item.claimed_by = actor
            self._log(actor, f"resolved:{decision.value}", review_id, note[:200])
            return item

    def reject(self, review_id: str, actor: str, note: str) -> ReviewItem:
        """退回补拍/补充材料：状态置为 rejected 并回到待处理入口。"""

        if not note.strip():
            raise ValueError("reject note is required")
        with self._lock:
            item = self._get(review_id)
            if item.status is ReviewStatus.RESOLVED:
                raise ReviewConflictError(f"review {review_id} already resolved")
            item.status = ReviewStatus.REJECTED
            item.reviewer_note = note
            self._log(actor, "rejected", review_id, note[:200])
            return item

    # ---------- 读取路径 ----------

    def get(self, review_id: str) -> ReviewItem:
        with self._lock:
            return self._get(review_id)

    def list_items(self, status: ReviewStatus | None = None, limit: int = 50) -> list[ReviewItem]:
        with self._lock:
            items = list(self._items.values())
        if status is not None:
            items = [i for i in items if i.status is status]
        return items[:limit]

    def summary(self) -> dict[str, int]:
        with self._lock:
            counts: dict[str, int] = {s.value: 0 for s in ReviewStatus}
            for item in self._items.values():
                counts[item.status.value] += 1
            counts["total"] = len(self._items)
            return counts

    def audit_log(self, limit: int = 100) -> list[dict[str, str]]:
        with self._lock:
            return [e.to_dict() for e in self._audit[-limit:]]

    def feedback_samples(self) -> list[dict[str, object]]:
        """复核结论 → 标注样本（用于模型评测与知识库更新闭环）。"""

        with self._lock:
            return [
                {
                    "sample_id": i.review_id,
                    "request_id": i.request_id,
                    "item_id": i.item_id,
                    "expected": i.reviewer_decision.value,
                    "model_decision": i.conclusion.decision.value,
                    "fused_probability": i.conclusion.fused_probability,
                    "note": i.reviewer_note,
                    "resolved_at": i.resolved_at.isoformat() if i.resolved_at else None,
                }
                for i in self._items.values()
                if i.status is ReviewStatus.RESOLVED and i.reviewer_decision is not None
            ]

    # ---------- 内部 ----------

    def _get(self, review_id: str) -> ReviewItem:
        item = self._items.get(review_id)
        if item is None:
            raise ReviewConflictError(f"review {review_id} not found")
        return item

    def _log(self, actor: str, action: str, review_id: str, detail: str = "") -> None:
        self._audit.append(
            AuditEntry(at=_now(), actor=actor, action=action, review_id=review_id, detail=detail)
        )


@dataclass
class ReviewStats:
    """复核统计快照（供仪表盘与 SLA 监控）。"""

    total: int = 0
    pending: int = 0
    claimed: int = 0
    resolved: int = 0
    rejected: int = 0
    override_rate: float = 0.0
    notes: list[str] = field(default_factory=list)
