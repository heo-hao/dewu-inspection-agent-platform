"""离线评测：读取标注评测集，跑管线，产出指标与回归门禁报告。

评测指标（对应业务关注的四项）：
- 准确率 accuracy
- 误杀率 false_authentic_rate（真品被误判为假）
- 漏杀率 false_counterfeit_rate（仿品被放过）
- 人工复核率 manual_review_rate（越低越好，但不得牺牲误杀率）
- 证据链完整率 evidence_chain_rate
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from inspection_agent.config import Settings
from inspection_agent.domain.enums import Decision, ImageRole
from inspection_agent.domain.models import EvidenceImage, InspectionRequest, Item
from inspection_agent.graph.pipeline import InspectionPipeline


@dataclass
class EvalSample:
    sample_id: str
    item: Item
    images: list[EvidenceImage]
    expected: Decision


@dataclass
class EvalReport:
    total: int = 0
    accuracy: float = 0.0
    manual_review_rate: float = 0.0
    false_authentic_rate: float = 0.0
    false_counterfeit_rate: float = 0.0
    evidence_chain_rate: float = 0.0
    per_sample: list[dict[str, Any]] = field(default_factory=list)

    def render(self) -> str:
        lines = [
            "## 离线评测报告",
            "",
            f"- 样本数: {self.total}",
            f"- 准确率: {self.accuracy:.3f}",
            f"- 人工复核率: {self.manual_review_rate:.3f}",
            f"- 误杀率(真→假): {self.false_authentic_rate:.3f}",
            f"- 漏杀率(假→真): {self.false_counterfeit_rate:.3f}",
            f"- 证据链完整率: {self.evidence_chain_rate:.3f}",
        ]
        return "\n".join(lines)

    def to_markdown(self) -> str:
        rows = [
            "| sample | expected | actual | confidence | evidence |",
            "| --- | --- | --- | --- | --- |",
        ]
        for row in self.per_sample:
            rows.append(
                f"| {row['sample_id']} | {row['expected']} | {row['actual']} "
                f"| {row['confidence']:.2f} | {len(row['evidence_ids'])} |"
            )
        return "\n".join([self.render(), "", *rows, ""])


def load_dataset(path: Path) -> list[EvalSample]:
    """读取 JSONL 评测集；文件不存在时返回空列表（不摧毁流程）。"""

    if not path.exists():
        return []
    samples: list[EvalSample] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        raw = json.loads(line)
        item = Item(**raw["item"])
        images = [
            EvidenceImage(
                image_id=img["image_id"],
                role=ImageRole(img["role"]),
                raw=img.get("raw", {}),
            )
            for img in raw.get("images", [])
        ]
        samples.append(
            EvalSample(
                sample_id=raw["sample_id"],
                item=item,
                images=images,
                expected=Decision(raw["expected"]),
            )
        )
    return samples


async def _run_all(
    samples: Iterable[EvalSample], pipeline: InspectionPipeline
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for sample in samples:
        result = await pipeline.run(
            InspectionRequest(
                item=sample.item, images=sample.images, request_id=f"eval-{sample.sample_id}"
            )
        )
        conc = result.conclusion
        rows.append(
            {
                "sample_id": sample.sample_id,
                "expected": sample.expected.value,
                "actual": conc.decision.value,
                "confidence": conc.confidence,
                "evidence_ids": conc.evidence_ids,
                "completeness": conc.evidence_chain_completeness,
                "requires_review": conc.requires_human_review,
            }
        )
    return rows


def compute_report(rows: list[dict[str, Any]]) -> EvalReport:
    total = len(rows)
    if total == 0:
        return EvalReport()
    decided = [r for r in rows if r["actual"] != Decision.MANUAL_REVIEW.value]
    correct = sum(1 for r in decided if r["actual"] == r["expected"])
    review = total - len(decided)
    fa = sum(
        1
        for r in decided
        if r["expected"] == Decision.AUTHENTIC.value and r["actual"] != Decision.AUTHENTIC.value
    )
    fc = sum(
        1
        for r in decided
        if r["expected"] == Decision.COUNTERFEIT.value and r["actual"] != Decision.COUNTERFEIT.value
    )
    chain_ok = sum(1 for r in rows if r["evidence_ids"])
    return EvalReport(
        total=total,
        accuracy=round(correct / max(len(decided), 1), 4),
        manual_review_rate=round(review / total, 4),
        false_authentic_rate=round(fa / max(len(decided), 1), 4),
        false_counterfeit_rate=round(fc / max(len(decided), 1), 4),
        evidence_chain_rate=round(chain_ok / total, 4),
        per_sample=rows,
    )


def run_eval(dataset: Path, *, settings: Settings | None = None) -> EvalReport:
    """同步入口：供 CLI 调用。"""

    import asyncio

    pipeline = InspectionPipeline(settings or Settings())
    samples = load_dataset(dataset)
    rows = asyncio.run(_run_all(samples, pipeline))
    return compute_report(rows)


def write_report(report: EvalReport, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report.to_markdown(), encoding="utf-8")
    return path
