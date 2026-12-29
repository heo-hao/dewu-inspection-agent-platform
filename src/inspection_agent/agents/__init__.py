"""Agent 层公共约定：统一的证据产出与执行上下文。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from inspection_agent.config import Settings
from inspection_agent.domain.models import Evidence, EvidenceImage, Item
from inspection_agent.tools.checkpoints import IdempotentExecutor


@dataclass
class AgentContext:
    """一次查验运行期的共享上下文（只传值，不持有可变全局状态）。"""

    request_id: str
    item: Item
    images: list[EvidenceImage]
    settings: Settings
    executor: IdempotentExecutor
    evidence: list[Evidence] = field(default_factory=list)
    scratch: dict[str, Any] = field(default_factory=dict)

    def images_by_role(self) -> dict[str, list[EvidenceImage]]:
        out: dict[str, list[EvidenceImage]] = {}
        for img in self.images:
            out.setdefault(img.role.value, []).append(img)
        return out

    def add(self, ev: Evidence) -> None:
        self.evidence.append(ev)
