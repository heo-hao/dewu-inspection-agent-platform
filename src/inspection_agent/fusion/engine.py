"""多模型证据融合：温度校准 + 加权 Log-Odds + 冲突检测 + 决策门禁。

数学约定：
- 单模型输出 ``p = P(counterfeit | x)``（未校准）；
- 温度校准：``logit_cal = logit(p) / T``，``p_cal = sigmoid(logit_cal)``；
  ``T > 1`` 表示该模型过度自信，需要"压平"分布；
- 融合：``L = L_prior + Σ w_i * logit_cal_i``，``L_prior = logit(prior)``；
- 冲突检测：以加权有效票数计算两派（≥0.5 与 <0.5）的概率质量，
  ``conflict_score = 1 - |mass_fake - mass_real| / max(mass_fake, mass_real)``…

实际采用归一化熵：``H = -Σ q log q / log n``，``conflict_score = H * (1 - agreement)`` 的
组合；更直观且可复现的实现见 ``_conflict_score``。
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from inspection_agent.domain.enums import Decision, VerdictLabel
from inspection_agent.domain.models import CalibratedInput, FusionResult, ModelVerdict

EPS = 1e-6


def sigmoid(x: float) -> float:
    if x >= 0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)


def logit(p: float) -> float:
    p = min(max(p, EPS), 1.0 - EPS)
    return math.log(p / (1.0 - p))


def clamp_prob(p: float) -> float:
    return min(max(p, EPS), 1.0 - EPS)


def calibrate(p: float, temperature: float) -> float:
    """温度缩放校准：T>1 压低置信度，T<1 放大置信度。"""

    if temperature <= 0:
        raise ValueError("temperature must be positive")
    return sigmoid(logit(p) / temperature)


def logistic_fuse(
    verdicts: Sequence[ModelVerdict],
    *,
    prior_probability: float = 0.5,
    agree_threshold: float = 0.6,
    conflict_threshold: float = 0.35,
    decision_high: float = 0.85,
    decision_low: float = 0.15,
    min_margin: float = 0.0,
) -> FusionResult:
    """将多模型原始判别融合为单一结论（含冲突检测与不确定态）。"""

    prior_logit = logit(prior_probability)
    inputs: list[CalibratedInput] = []
    total = prior_logit
    for v in verdicts:
        raw = clamp_prob(v.probability)
        cal = calibrate(raw, v.temperature)
        contrib = v.weight * logit(cal)
        total += contrib
        inputs.append(
            CalibratedInput(
                model_name=v.model_name,
                feature=v.feature,
                raw_probability=raw,
                calibrated_probability=cal,
                temperature=v.temperature,
                weight=v.weight,
                logit_contribution=contrib,
            )
        )
    fused_prob = sigmoid(total)
    agreement = _agreement(inputs)
    conflict_score = _conflict_score(inputs, agreement)
    conflict = conflict_score >= conflict_threshold

    decision = _decide(
        fused_prob,
        agreement=agreement,
        conflict=conflict,
        decision_high=decision_high,
        decision_low=decision_low,
        min_margin=min_margin,
        agree_threshold=agree_threshold,
        has_inputs=bool(inputs),
    )
    margin = max(fused_prob - decision_high, decision_low - fused_prob, 0.0)
    rationale = _rationale(decision, fused_prob, agreement, conflict_score, len(inputs))
    return FusionResult(
        fused_logit=total,
        fused_probability=fused_prob,
        prior_logit=prior_logit,
        calibrated_inputs=inputs,
        decision=decision,
        conflict=conflict,
        conflict_score=conflict_score,
        agreement=agreement,
        margin_to_threshold=margin,
        rationale=rationale,
    )


def _agreement(inputs: Sequence[CalibratedInput]) -> float:
    """加权一致度：多数派权重占比，映射到 [0,1]。"""

    if not inputs:
        return 0.0
    w_fake = sum(i.weight for i in inputs if i.calibrated_probability >= 0.5)
    w_real = sum(i.weight for i in inputs if i.calibrated_probability < 0.5)
    total_w = w_fake + w_real
    if total_w == 0:
        return 0.0
    dominant = max(w_fake, w_real)
    return dominant / total_w


def _conflict_score(inputs: Sequence[CalibratedInput], agreement: float) -> float:
    """冲突度 = 分布熵（归一化） * (1 - 一致度修正)，仅当至少 2 个模型时可非零。"""

    if len(inputs) < 2:
        return 0.0
    weights = [i.weight for i in inputs]
    total_w = sum(weights) or 1.0
    q = [w / total_w for w in weights]
    entropy = -sum(qi * math.log(qi + EPS) for qi in q) / math.log(len(inputs))
    # 两派概率质量差越小，冲突越大
    w_fake = sum(i.weight for i in inputs if i.calibrated_probability >= 0.5)
    balance = 1.0 - abs(2 * w_fake / total_w - 1.0)
    return min(1.0, max(0.0, 0.5 * balance * (1.0 + (1.0 - agreement)) + 0.5 * entropy * balance))


def _decide(
    p: float,
    *,
    agreement: float,
    conflict: bool,
    decision_high: float,
    decision_low: float,
    min_margin: float,
    agree_threshold: float,
    has_inputs: bool,
) -> Decision:
    if not has_inputs or conflict or agreement < agree_threshold:
        return Decision.MANUAL_REVIEW
    if p >= decision_high and (p - decision_high) >= min_margin:
        return Decision.COUNTERFEIT
    if p <= decision_low and (decision_low - p) >= min_margin:
        return Decision.AUTHENTIC
    return Decision.MANUAL_REVIEW


def _rationale(decision: Decision, p: float, agreement: float, conflict: float, n: int) -> str:
    if n == 0:
        return "无可用模型证据，强制转人工复核"
    head = f"融合伪造概率 {p:.3f}，加权一致度 {agreement:.2f}，冲突度 {conflict:.2f}"
    tail = {
        Decision.COUNTERFEIT: "，判定为存疑（高置信）",
        Decision.AUTHENTIC: "，判定为正品（高置信）",
        Decision.MANUAL_REVIEW: "，落在不确定区间或存在冲突，转人工复核",
    }[decision]
    return head + tail


def label_of(p: float) -> VerdictLabel:
    """便捷函数：把概率转成三态标签。"""

    if p >= 0.7:
        return VerdictLabel.COUNTERFEIT
    if p <= 0.3:
        return VerdictLabel.AUTHENTIC
    return VerdictLabel.UNCERTAIN
