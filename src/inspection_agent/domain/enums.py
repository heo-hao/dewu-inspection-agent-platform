"""领域枚举：全平台共享的封闭词表，禁止在业务代码中散落字符串字面量。"""

from __future__ import annotations

from enum import StrEnum


class Category(StrEnum):
    """查验品类。不同品类走不同的 InspectionPlan。"""

    SNEAKER = "sneaker"  # 鞋类
    BAG = "bag"  # 箱包
    WATCH = "watch"  # 腕表
    APPAREL = "apparel"  # 服饰
    COSMETIC = "cosmetic"  # 美妆


class ImageRole(StrEnum):
    """图片角色：DSL 以角色而非文件名描述「需要哪些关键图片」。"""

    OVERVIEW = "overview"
    LOGO = "logo"
    STITCHING = "stitching"
    SOLE = "sole"
    INNER_LABEL = "inner_label"
    BOX_LABEL = "box_label"
    SERIAL = "serial"
    HOLOGRAM = "hologram"
    PACKING = "packing"
    RECEIPT = "receipt"


class EvidenceKind(StrEnum):
    """证据来源类型，用于证据链完整性与溯源。"""

    IMAGE_QUALITY = "image_quality"
    OCR = "ocr"
    VISUAL_MODEL = "visual_model"
    RETRIEVAL = "retrieval"
    KNOWLEDGE = "knowledge"
    POLICY = "policy"
    BATCH_LINEAGE = "batch_lineage"


class VerdictLabel(StrEnum):
    """单模型的原始判别标签。"""

    AUTHENTIC = "authentic"
    COUNTERFEIT = "counterfeit"
    UNCERTAIN = "uncertain"


class Decision(StrEnum):
    """最终结论；MANUAL_REVIEW 表示证据不足/冲突，必须转人工而不是硬判。"""

    AUTHENTIC = "authentic"
    COUNTERFEIT = "counterfeit"
    MANUAL_REVIEW = "manual_review"


class RiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class TaskStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMEOUT = "timeout"
    SKIPPED = "skipped"


class ReviewStatus(StrEnum):
    PENDING = "pending"
    CLAIMED = "claimed"
    RESOLVED = "resolved"
    REJECTED = "rejected"  # 复核人退回补充材料


class Role(StrEnum):
    AGENT = "agent"  # 自动查验链路（可提交任务、读结论）
    REVIEWER = "reviewer"  # 人工复核员（可认领/裁决）
    ADMIN = "admin"  # 管理员（可发布计划、查看审计与评测）
