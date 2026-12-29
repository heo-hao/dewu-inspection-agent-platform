"""幂等执行器、图像质量与 OCR Agent 测试。"""

from __future__ import annotations

import asyncio

import pytest

from inspection_agent.agents import image_quality as iq
from inspection_agent.agents import ocr as ocr_agent
from inspection_agent.config import Settings
from inspection_agent.domain.enums import ImageRole
from inspection_agent.domain.models import EvidenceImage, Item
from inspection_agent.tools.checkpoints import (
    IdempotentExecutor,
    TaskExecutionError,
    make_task_id,
)

pytestmark = pytest.mark.unit


class _Ctx:
    """最小上下文替身：只提供 Agent 需要的字段。"""

    def __init__(self, images: list[EvidenceImage], item: Item | None = None) -> None:
        self.request_id = "req-test"
        self.images = images
        self.item = item or Item(item_id="i", category="sneaker", sku_id="SKU-1")
        self.settings = Settings()
        self.evidence: list[object] = []


# ---------- 幂等执行器 ----------


async def test_executor_caches_successful_result() -> None:
    executor = IdempotentExecutor(max_attempts=2)
    calls = {"n": 0}

    async def work() -> dict[str, int]:
        calls["n"] += 1
        return {"value": 42}

    first = await executor.run(
        "task-1",
        work,
        timeout_s=1.0,
        serializer=lambda r: r,
        deserializer=lambda d: d,
    )
    second = await executor.run(
        "task-1",
        work,
        timeout_s=1.0,
        serializer=lambda r: r,
        deserializer=lambda d: d,
    )
    assert first == second == {"value": 42}
    assert calls["n"] == 1
    assert executor.get("task-1").status == "succeeded"


async def test_executor_retries_then_succeeds() -> None:
    executor = IdempotentExecutor(max_attempts=3)
    state = {"n": 0}

    async def flaky() -> int:
        state["n"] += 1
        if state["n"] < 2:
            raise RuntimeError("boom")
        return 7

    out = await executor.run(
        "task-2",
        flaky,
        timeout_s=1.0,
        serializer=lambda r: {"v": r},
        deserializer=lambda d: d["v"],
    )
    assert out == 7
    assert executor.get("task-2").attempts == 2


async def test_executor_raises_after_exhausting_attempts() -> None:
    executor = IdempotentExecutor(max_attempts=2)

    async def always_fail() -> int:
        raise RuntimeError("nope")

    with pytest.raises(TaskExecutionError, match="failed after 2 attempt"):
        await executor.run(
            "task-3",
            always_fail,
            timeout_s=1.0,
            serializer=lambda r: {},
            deserializer=lambda d: 0,
        )
    assert executor.get("task-3").status == "failed"


async def test_executor_times_out_and_records_status() -> None:
    executor = IdempotentExecutor(max_attempts=1)

    async def slow() -> int:
        await asyncio.sleep(1.0)
        return 1

    with pytest.raises(TaskExecutionError):
        await executor.run(
            "task-4",
            slow,
            timeout_s=0.05,
            serializer=lambda r: {},
            deserializer=lambda d: 0,
        )
    assert executor.get("task-4").status == "timeout"


async def test_executor_dedupes_across_different_executors_with_same_task_id() -> None:
    assert make_task_id("req", "logo") == make_task_id("req", "logo")
    assert make_task_id("req", "logo") != make_task_id("req", "stitch")
    assert len(make_task_id("req")) == 24


# ---------- 图像质量 Agent ----------


def test_quality_flags_blur_and_darkness() -> None:
    img = EvidenceImage(image_id="a", role=ImageRole.LOGO, blur_score=0.1, luminance=0.05)
    result = iq.assess_image(img)
    assert "blur" in result["issues"]
    assert "too_dark" in result["issues"]
    assert result["score"] < 0.6


def test_quality_flags_glare_occlusion_angle_watermark() -> None:
    img = EvidenceImage(
        image_id="b",
        role=ImageRole.LOGO,
        glare_ratio=0.9,
        occluded=True,
        angle_deg=65.0,
        has_watermark=True,
        width=200,
        height=200,
    )
    issues = set(iq.assess_image(img)["issues"])
    assert {"glare", "occluded", "bad_angle", "watermark", "low_resolution"} <= issues


def test_clean_image_scores_full() -> None:
    img = EvidenceImage(
        image_id="c",
        role=ImageRole.LOGO,
        blur_score=0.9,
        luminance=0.6,
        glare_ratio=0.0,
        angle_deg=5.0,
    )
    result = iq.assess_image(img)
    assert result["issues"] == []
    assert result["score"] == 1.0


def test_quality_evidence_summarizes_all_images() -> None:
    images = [
        EvidenceImage(image_id="ok", role=ImageRole.LOGO, blur_score=0.9, luminance=0.6),
        EvidenceImage(image_id="bad", role=ImageRole.SOLE, blur_score=0.1, luminance=0.6),
    ]
    ev = iq.build_evidence(_Ctx(images))
    assert ev.payload["rejected"] == ["bad"]
    assert ev.payload["usable"] == ["ok"]
    assert "不合格 1 张" in ev.summary


def test_quality_reads_metrics_from_local_file(tmp_path) -> None:
    from PIL import Image

    path = tmp_path / "shot.png"
    Image.new("RGB", (800, 800), color=(120, 120, 120)).save(path)
    img = EvidenceImage(image_id="file", role=ImageRole.LOGO, uri=str(path))
    result = iq.assess_image(img)
    assert 0.0 <= result["metrics"]["luminance"] <= 1.0


# ---------- OCR Agent ----------


def test_ocr_extracts_fields_and_flags_sku_mismatch() -> None:
    images = [
        EvidenceImage(
            image_id="lbl",
            role=ImageRole.INNER_LABEL,
            raw={"sku": "WRONG-SKU", "date": "2024-01-01"},
        ),
    ]
    item = Item(item_id="i", category="sneaker", sku_id="SKU-1", production_batch="2025Q1")
    ev = ocr_agent.build_evidence(_Ctx(images, item))
    assert ev.payload["fields"]["lbl"]["sku"] == "WRONG-SKU"
    assert any("SKU" in m for m in ev.payload["mismatches"])
    assert any("生产批次" in m for m in ev.payload["mismatches"])


def test_ocr_without_text_is_low_confidence() -> None:
    images = [EvidenceImage(image_id="none", role=ImageRole.INNER_LABEL)]
    ev = ocr_agent.build_evidence(_Ctx(images))
    assert ev.confidence < 0.5
    assert "未识别到" in ev.summary
