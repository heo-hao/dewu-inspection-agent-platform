"""分布外（OOD）样本识别：新款式、特卖版本、新批次可能被误判，需进入人工复核。

方法：以已知款式画像（品类/型号/批次/材质/色系）构建统计画像，
用「特征未知度 + 嵌入距离 + 低置信度」合成 OOD 分数。

关键设计：**未知型号是主导信号**（新品最容易出现在这里），因此取
``max(未知度得分, 加权混合分)`` 而不是纯加权求和，避免被其他维度稀释。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from inspection_agent.domain.models import Item

# 未知度各子项的权重（型号 >> 批次 > 工厂），封顶 1.0
NOVELTY_MODEL = 0.85
NOVELTY_BATCH = 0.50
NOVELTY_FACTORY = 0.35
# 加权混合分中各维度权重
BLEND_UNKNOWN = 0.55
BLEND_EMBED = 0.25
BLEND_LOW_CONF = 0.20

OOD_THRESHOLD = 0.6


@dataclass
class KnownCatalog:
    """已知款式的参考画像（可从特征库/数仓离线导出）。"""

    categories: set[str] = field(default_factory=set)
    model_codes: set[str] = field(default_factory=set)
    production_batches: set[str] = field(default_factory=set)
    factory_codes: set[str] = field(default_factory=set)
    prototype_labels: list[str] = field(default_factory=list)

    @classmethod
    def default(cls) -> KnownCatalog:
        return cls(
            categories={"sneaker", "bag", "watch", "apparel", "cosmetic"},
            model_codes={"DZ5485-612", "CW2288-111", "M41416"},
            production_batches={"2024Q1", "2024Q3", "2025Q1", "2025Q2"},
            factory_codes={"XC", "LN3", "SZ01"},
        )


def _embedding_distance(item: Item, prototypes: list[str]) -> float:
    """简化版嵌入距离：由字段字符分布构造向量，取最近原型的余弦距离。"""

    if not prototypes:
        return 0.5

    def vec(text: str) -> list[float]:
        dim = 16
        out = [0.0] * dim
        for i, ch in enumerate(text):
            out[i % dim] += (ord(ch) % 17) / 17.0
        norm = math.sqrt(sum(v * v for v in out)) or 1.0
        return [v / norm for v in out]

    q = vec(f"{item.sku_id}{item.model_code}{item.factory_code}")
    best = 1.0
    for proto in prototypes:
        cos = sum(a * b for a, b in zip(q, vec(proto), strict=False))
        best = min(best, 1.0 - cos)
    return min(1.0, max(0.0, best))


def ood_score(
    item: Item,
    catalog: KnownCatalog,
    *,
    model_confidence: float | None = None,
) -> tuple[float, list[str]]:
    """返回 ``(ood_score, 触发原因列表)``；分数 >= 0.6 判为 OOD 样本。"""

    reasons: list[str] = []
    novelty = 0.0
    if catalog.model_codes and item.model_code and item.model_code not in catalog.model_codes:
        novelty += NOVELTY_MODEL
        reasons.append(f"型号 {item.model_code} 未在已知款式库")
    if (
        catalog.production_batches
        and item.production_batch
        and item.production_batch not in catalog.production_batches
    ):
        novelty += NOVELTY_BATCH
        reasons.append(f"生产批次 {item.production_batch} 为新增批次")
    if (
        catalog.factory_codes
        and item.factory_code
        and item.factory_code not in catalog.factory_codes
    ):
        novelty += NOVELTY_FACTORY
        reasons.append(f"产地工厂 {item.factory_code} 未登记")
    novelty = min(1.0, novelty)

    embed = _embedding_distance(item, catalog.prototype_labels or sorted(catalog.model_codes))

    low_conf = 0.0
    if model_confidence is not None and model_confidence < OOD_THRESHOLD:
        low_conf = (OOD_THRESHOLD - model_confidence) / OOD_THRESHOLD
        reasons.append("模型置信度偏低")

    blend = novelty * BLEND_UNKNOWN + embed * BLEND_EMBED + low_conf * BLEND_LOW_CONF
    score = min(1.0, max(novelty, blend))
    return round(max(0.0, score), 4), reasons
