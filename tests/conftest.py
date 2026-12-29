"""测试公共夹具：统一构造商品、图片与请求，避免各测试重复样板。"""

from __future__ import annotations

import pytest

from inspection_agent.domain.enums import ImageRole
from inspection_agent.domain.models import EvidenceImage, Item

SNEAKER_ROLES = [
    ImageRole.OVERVIEW,
    ImageRole.LOGO,
    ImageRole.STITCHING,
    ImageRole.INNER_LABEL,
    ImageRole.BOX_LABEL,
]


@pytest.fixture
def sneaker() -> Item:
    return Item(
        item_id="i-1",
        category="sneaker",
        sku_id="SKU-1",
        model_code="DZ5485-612",
        production_batch="2025Q1",
        factory_code="XC",
    )


def make_images(anomaly: float = 0.0, quality: float | None = None) -> list[EvidenceImage]:
    """构造 5 张关键图；anomaly 越高越像仿品，quality 越低模型越不确定。"""

    raw: dict[str, float] = {"anomaly": anomaly}
    if quality is not None:
        raw["quality"] = quality
    return [
        EvidenceImage(image_id=f"img-{i}", role=role, raw=dict(raw))
        for i, role in enumerate(SNEAKER_ROLES)
    ]
