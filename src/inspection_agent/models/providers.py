"""视觉模型提供方抽象：本地 Fake（可复现）+ Qwen3-VL（OpenAI 兼容 HTTP）。

生产中模型调用统一经由 ``ModelProvider``，便于灰度、超时、熔断与降级。
"""

from __future__ import annotations

import hashlib
import math
import time
from typing import Any, Protocol

from inspection_agent.config import Settings
from inspection_agent.domain.enums import ImageRole, VerdictLabel
from inspection_agent.domain.models import AnomalyRegion, EvidenceImage, Item, ModelVerdict


class ModelProvider(Protocol):
    name: str

    async def judge_feature(
        self, *, item: Item, images: list[EvidenceImage], feature: str, task_id: str
    ) -> ModelVerdict: ...


def _stable_unit(*parts: object) -> float:
    """确定性 [0,1) 伪随机：同输入必得同输出，保证测试可复现。"""

    digest = hashlib.sha256("|".join(str(p) for p in parts).encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


class FakeModelProvider:
    """基于图片原始信号（异常标记）与输入哈希的确定性假模型。

    判定逻辑模拟真实模型：图片自带 ``anomaly`` 越高 → 伪造概率越高；
    质量越差 → 置信度越低（更靠近 0.5）。
    """

    name = "fake-vl"

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings

    async def judge_feature(
        self, *, item: Item, images: list[EvidenceImage], feature: str, task_id: str
    ) -> ModelVerdict:
        started = time.perf_counter()
        relevant = [i for i in images if feature in i.raw or i.role.value in feature] or images
        anomaly = max((float(i.raw.get("anomaly", 0.0)) for i in relevant), default=0.0)
        quality = min(
            (float(i.raw.get("quality", 0.9)) for i in relevant),
            default=0.9,
        )
        jitter = (_stable_unit(item.sku_id, item.item_id, feature) - 0.5) * 0.16
        p = min(0.995, max(0.005, 0.12 + anomaly * 0.8 + jitter))
        p = 0.5 + (p - 0.5) * quality
        label = (
            VerdictLabel.COUNTERFEIT
            if p >= 0.6
            else VerdictLabel.AUTHENTIC
            if p <= 0.4
            else VerdictLabel.UNCERTAIN
        )
        regions: list[AnomalyRegion] = []
        if anomaly >= 0.5 and relevant:
            regions.append(
                AnomalyRegion(
                    image_id=relevant[0].image_id,
                    feature=feature,
                    description=f"{feature} 区域异常度 {anomaly:.2f}",
                    severity=min(1.0, anomaly),
                    x=0.1,
                    y=0.1,
                    w=0.8,
                    h=0.8,
                )
            )
        return ModelVerdict(
            model_name=self.name,
            feature=feature,
            label=label,
            probability=round(p, 4),
            temperature=1.15,
            weight=1.0,
            anomaly_regions=regions,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
        )


class QwenVLProvider:
    """Qwen3-VL（OpenAI 兼容 /chat/completions）适配器，输出结构化概率。"""

    name = "qwen3-vl"

    def __init__(self, settings: Settings, client: Any | None = None) -> None:
        self._settings = settings
        self._client = client

    def _prompt(self, item: Item, feature: str) -> str:
        return (
            "你是奢侈品鉴别视觉模型。基于图片与商品元数据判别该判别点是否符合正品工艺。\n"
            f"品类: {item.category}；型号: {item.model_code or '未知'}；"
            f"批次: {item.production_batch or '未知'}；判别点: {feature}\n"
            '仅返回 JSON：{"probability": 0~1 的伪造概率, "confidence": 0~1, '
            '"reason": "简短理由", "bbox": [x,y,w,h] 或 null}'
        )

    async def judge_feature(
        self, *, item: Item, images: list[EvidenceImage], feature: str, task_id: str
    ) -> ModelVerdict:
        import json
        import time

        import httpx

        started = time.perf_counter()
        url = f"{self._settings.qwen_vl_base_url.rstrip('/')}/chat/completions"
        content: list[dict[str, Any]] = [{"type": "text", "text": self._prompt(item, feature)}]
        for img in images[:6]:
            if img.uri.startswith(("http://", "https://")):
                content.append({"type": "image_url", "image_url": {"url": img.uri}})
        payload = {
            "model": self._settings.qwen_vl_model,
            "messages": [{"role": "user", "content": content}],
            "temperature": 0,
            "response_format": {"type": "json_object"},
        }
        headers = {"Authorization": f"Bearer {self._settings.qwen_vl_api_key}"}
        client = self._client or httpx.AsyncClient(timeout=self._settings.model_timeout_s)
        resp = await client.post(url, json=payload, headers=headers)
        resp.raise_for_status()
        data = json.loads(resp.json()["choices"][0]["message"]["content"])
        p = min(0.999, max(0.001, float(data.get("probability", 0.5))))
        label = (
            VerdictLabel.COUNTERFEIT
            if p >= 0.6
            else VerdictLabel.AUTHENTIC
            if p <= 0.4
            else VerdictLabel.UNCERTAIN
        )
        return ModelVerdict(
            model_name=self.name,
            feature=feature,
            label=label,
            probability=p,
            temperature=1.2,
            weight=float(data.get("confidence", 0.8)),
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
        )


def build_provider(settings: Settings) -> ModelProvider:
    if settings.model_provider == "qwen_vl" and settings.qwen_vl_base_url:
        return QwenVLProvider(settings)
    return FakeModelProvider(settings)


def softmax_temperature(logits: list[float], temperature: float) -> list[float]:
    """数值稳定的带温度 softmax，供排序/多候选打分场景复用。"""

    t = max(temperature, 1e-6)
    m = max(logits)
    exps = [math.exp((x - m) / t) for x in logits]
    s = sum(exps)
    return [e / s for e in exps]


__all__ = [
    "FakeModelProvider",
    "ImageRole",
    "ModelProvider",
    "QwenVLProvider",
    "build_provider",
    "softmax_temperature",
]
