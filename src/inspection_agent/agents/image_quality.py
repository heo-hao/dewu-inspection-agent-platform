"""图像质量 Agent：在进入鉴别前拦截模糊 / 过暗 / 强反光 / 遮挡 / 角度异常。

发现证据不足时直接返回「补拍」结论，而不是把低质量图片硬塞给视觉模型。
"""

from __future__ import annotations

from typing import Any

from inspection_agent.domain.enums import EvidenceKind
from inspection_agent.domain.models import Evidence, EvidenceImage, utcnow

# 各质量维度的合格阈值（可被策略覆盖）
DEFAULT_THRESHOLDS: dict[str, float] = {
    "blur_score": 0.45,  # 越大越清晰
    "luminance": 0.30,  # 亮度下限
    "glare_ratio": 0.20,  # 反光占比上限
    "min_angle_ok": 20.0,  # 与正面夹角上限（度）
}


def _measure_with_pillow(img: EvidenceImage) -> dict[str, float] | None:
    """尽力从本地图片字节实测模糊/亮度；不可读时返回 None（回退到采集侧指标）。"""

    try:
        import io
        from pathlib import Path

        from PIL import Image, ImageFilter, ImageStat

        path = Path(img.uri)
        if not img.uri or not path.exists():
            return None
        with Image.open(io.BytesIO(path.read_bytes())) as im:
            gray = im.convert("L")
            blur = gray.filter(ImageFilter.GaussianBlur(2))
            stat_orig = ImageStat.Stat(gray).stddev[0]
            stat_blur = ImageStat.Stat(blur).stddev[0]
            sharpness = 1.0 - min(1.0, abs(stat_orig - stat_blur) / max(stat_orig, 1.0))
            mean = ImageStat.Stat(gray).mean[0] / 255.0
            return {"blur_score": round(sharpness, 4), "luminance": round(mean, 4)}
    except Exception:
        return None


def assess_image(img: EvidenceImage, thresholds: dict[str, float] | None = None) -> dict[str, Any]:
    """对单张图片打分并给出不合格原因列表。"""

    t = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    measured = _measure_with_pillow(img) or {}
    blur = img.blur_score if img.blur_score is not None else measured.get("blur_score", 0.8)
    lum = img.luminance if img.luminance is not None else measured.get("luminance", 0.6)
    glare = img.glare_ratio if img.glare_ratio is not None else 0.0
    angle = abs(img.angle_deg) if img.angle_deg is not None else 0.0

    issues: list[str] = []
    if blur < t["blur_score"]:
        issues.append("blur")
    if lum < t["luminance"]:
        issues.append("too_dark")
    if glare > t["glare_ratio"]:
        issues.append("glare")
    if img.occluded:
        issues.append("occluded")
    if angle > t["min_angle_ok"]:
        issues.append("bad_angle")
    if img.has_watermark:
        issues.append("watermark")
    if img.width < 600 or img.height < 600:
        issues.append("low_resolution")

    # 加权打分：无问题时分数接近 1，每项问题按严重度扣分
    score = 1.0
    for issue in issues:
        score -= {
            "blur": 0.3,
            "too_dark": 0.2,
            "glare": 0.2,
            "occluded": 0.35,
            "bad_angle": 0.15,
            "watermark": 0.1,
            "low_resolution": 0.15,
        }[issue]
    return {
        "image_id": img.image_id,
        "role": img.role.value,
        "score": round(max(0.0, score), 4),
        "issues": issues,
        "metrics": {
            "blur": round(blur, 4),
            "luminance": round(lum, 4),
            "glare": round(glare, 4),
            "angle": round(angle, 2),
        },
    }


def build_evidence(ctx: Any, thresholds: dict[str, float] | None = None) -> Evidence:
    """汇总整包图片的质量证据。"""

    results = [assess_image(img, thresholds) for img in ctx.images]
    bad = [r for r in results if r["issues"]]
    avg = sum(r["score"] for r in results) / max(len(results), 1)
    usable = [r["image_id"] for r in results if not r["issues"]]
    summary = (
        f"共 {len(results)} 张图，平均质量 {avg:.2f}，合格 {len(usable)} 张，"
        f"不合格 {len(bad)} 张"
        + (f"（问题：{', '.join(sorted({i for r in bad for i in r['issues']}))}）" if bad else "")
    )
    return Evidence(
        evidence_id=f"ev_quality_{ctx.request_id}",
        kind=EvidenceKind.IMAGE_QUALITY,
        source="ImageQualityAgent",
        summary=summary,
        confidence=1.0,
        payload={
            "images": results,
            "average_score": round(avg, 4),
            "usable": usable,
            "rejected": [r["image_id"] for r in bad],
        },
        created_at=utcnow(),
    )
