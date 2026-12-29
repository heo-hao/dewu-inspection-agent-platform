"""OCR Agent：抽取标签/鞋盒标/序列号文本，并做品类相关的关键字段比对。"""

from __future__ import annotations

from typing import Any

from inspection_agent.domain.enums import EvidenceKind
from inspection_agent.domain.models import Evidence


def _fields_from_payload(img_raw: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for key in ("text", "code", "sku", "serial", "date", "font", "factory", "size"):
        val = img_raw.get(key)
        if isinstance(val, str) and val.strip():
            out[key] = val.strip()
    return out


def build_evidence(ctx: Any) -> Evidence:
    """从图片原始元数据中的 OCR 文本汇总证据，并检查 SKU/批次一致性。"""

    fields: dict[str, dict[str, str]] = {}
    mismatches: list[str] = []
    for img in ctx.images:
        got = _fields_from_payload(img.raw)
        if got:
            fields[img.image_id] = got
        sku = got.get("sku")
        if sku and ctx.item.sku_id and sku != ctx.item.sku_id:
            mismatches.append(f"{img.image_id}: SKU {sku} != {ctx.item.sku_id}")
        date = got.get("date")
        if date and ctx.item.production_batch and ctx.item.production_batch not in date:
            mismatches.append(
                f"{img.image_id}: 生产批次 {ctx.item.production_batch} 与标签日期 {date} 不一致"
            )

    readable = len(fields)
    confidence = 1.0 if readable else 0.25
    summary = (
        f"识别到 {readable} 张图片的文本字段；字段匹配提示 {len(mismatches)} 条"
        if readable
        else "未识别到可用的 OCR 文本（可能未提供标签图）"
    )
    return Evidence(
        evidence_id=f"ev_ocr_{ctx.request_id}",
        kind=EvidenceKind.OCR,
        source="OcrAgent",
        summary=summary,
        confidence=confidence,
        payload={"fields": fields, "mismatches": mismatches},
    )
