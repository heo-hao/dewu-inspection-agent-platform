"""核心领域模型（Pydantic v2）。

设计约束：
- 所有跨 Agent 传递的数据都必须可序列化为 JSON（可进 checkpoint）；
- 结论必须携带证据链（``evidence_ids``）与来源引用（``citations``），保证可追溯；
- 任何置信度都在 ``[0, 1]``，概率一律经 sigmoid 归一，不允许裸分数跨模块传递。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from inspection_agent.domain.enums import (
    Category,
    Decision,
    EvidenceKind,
    ImageRole,
    RiskLevel,
    VerdictLabel,
)


def utcnow() -> datetime:
    """带时区的当前时间（统一 UTC 存储，展示层本地化）。"""

    return datetime.now(tz=UTC)


class DomainModel(BaseModel):
    """统一模型基类：禁止未知字段，避免上游字段漂移被静默吞掉。"""

    model_config = ConfigDict(extra="forbid", frozen=False, str_strip_whitespace=True)


class Item(DomainModel):
    """待查验商品快照。"""

    item_id: str = Field(min_length=1, max_length=64)
    category: Category
    sku_id: str = Field(min_length=1, max_length=64)
    brand_id: str = Field(default="", max_length=64)
    model_code: str = Field(default="", max_length=64)
    production_batch: str = Field(default="", max_length=32)
    factory_code: str = Field(default="", max_length=32)
    size: str = Field(default="", max_length=16)
    declared_price_fen: int = Field(default=0, ge=0)
    claimed_authentic: bool = True


class EvidenceImage(DomainModel):
    """一张待查验图片及其采集元数据（质量指标可由信号量或解码结果得到）。"""

    image_id: str = Field(min_length=1, max_length=64)
    role: ImageRole
    uri: str = Field(default="", max_length=512)
    width: int = Field(default=1080, ge=1, le=20_000)
    height: int = Field(default=1080, ge=1, le=20_000)
    # 以下为可选采集侧指标；为空时由图像质量 Agent 用 Pillow 实测（能读到字节时）
    blur_score: float | None = Field(default=None, ge=0.0, le=1.0)
    luminance: float | None = Field(default=None, ge=0.0, le=1.0)
    glare_ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    angle_deg: float | None = Field(default=None, ge=-180.0, le=180.0)
    occluded: bool = False
    has_watermark: bool = False
    raw: dict[str, Any] = Field(default_factory=dict)

    @field_validator("uri")
    @classmethod
    def _no_script_scheme(cls, v: str) -> str:
        if v.lower().startswith(("javascript:", "data:text/html")):
            raise ValueError("image uri scheme not allowed")
        return v


class InspectionRequest(DomainModel):
    """一次查验请求（API 入口模型）。"""

    request_id: str | None = Field(default=None, max_length=64)
    item: Item
    images: list[EvidenceImage] = Field(default_factory=list, max_length=64)
    channel: str = Field(default="app", max_length=32)
    priority: int = Field(default=2, ge=1, le=3)
    requested_by: str = Field(default="agent", max_length=64)


class Evidence(DomainModel):
    """证据原子：Agent 输出的一切可引用事实。"""

    evidence_id: str
    kind: EvidenceKind
    source: str  # 产出它的 Agent / 工具名
    summary: str
    confidence: float = Field(ge=0.0, le=1.0)
    checksum: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    citations: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)


class AnomalyRegion(DomainModel):
    """异常区域定位：归一化坐标，便于前端图片叠加高亮。"""

    image_id: str
    feature: str
    description: str
    severity: float = Field(ge=0.0, le=1.0)
    x: float = Field(default=0.0, ge=0.0, le=1.0)
    y: float = Field(default=0.0, ge=0.0, le=1.0)
    w: float = Field(default=1.0, gt=0.0, le=1.0)
    h: float = Field(default=1.0, gt=0.0, le=1.0)


class ModelVerdict(DomainModel):
    """单个视觉/鉴别模型的原始输出（未融合）。"""

    model_name: str
    feature: str  # 判别点：logo / stitching / sole / label / serial ...
    label: VerdictLabel
    probability: float = Field(ge=0.0, le=1.0, description="counterfeit 概率（未校准）")
    temperature: float = Field(default=1.0, gt=0.0, le=10.0)
    weight: float = Field(default=1.0, gt=0.0, le=10.0)
    anomaly_regions: list[AnomalyRegion] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)
    latency_ms: float = Field(default=0.0, ge=0.0)

    @field_validator("label", mode="before")
    @classmethod
    def _coerce_label(cls, v: object) -> object:
        return v.value if hasattr(v, "value") else v


class Citation(DomainModel):
    """引用溯源：知识库片段 / 规则 / 样本。"""

    doc_id: str
    title: str
    snippet: str
    score: float = Field(ge=0.0, le=1.0)
    source_uri: str = ""
    kind: str = "knowledge"


class FusionResult(DomainModel):
    """多模型证据融合结果（温度校准 + 加权 Log-Odds + 冲突裁决）。"""

    fused_logit: float
    fused_probability: float = Field(ge=0.0, le=1.0)
    prior_logit: float
    calibrated_inputs: list[CalibratedInput] = Field(default_factory=list)
    decision: Decision
    conflict: bool = False
    conflict_score: float = Field(default=0.0, ge=0.0, le=1.0)
    agreement: float = Field(default=0.0, ge=0.0, le=1.0)
    margin_to_threshold: float = Field(default=0.0, ge=0.0, le=1.0)
    rationale: str = ""


class CalibratedInput(DomainModel):
    """融合输入明细，用于解释「为什么是这个结论」。"""

    model_name: str
    feature: str
    raw_probability: float = Field(ge=0.0, le=1.0)
    calibrated_probability: float = Field(ge=0.0, le=1.0)
    temperature: float = Field(gt=0.0)
    weight: float = Field(gt=0.0)
    logit_contribution: float


class Conclusion(DomainModel):
    """最终结论：必须可解释、可追溯，且可被人工复核覆盖。"""

    decision: Decision
    risk_level: RiskLevel
    confidence: float = Field(ge=0.0, le=1.0)
    fused_probability: float = Field(ge=0.0, le=1.0)
    fusion: FusionResult | None = None
    evidence_chain_completeness: float = Field(ge=0.0, le=1.0)
    requires_human_review: bool = False
    review_reasons: list[str] = Field(default_factory=list)
    explanations: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    anomaly_regions: list[AnomalyRegion] = Field(default_factory=list)
    ood_score: float = Field(default=0.0, ge=0.0, le=1.0)
    is_ood: bool = False
    model_or_policy_version: str = ""
    generated_at: datetime = Field(default_factory=utcnow)
