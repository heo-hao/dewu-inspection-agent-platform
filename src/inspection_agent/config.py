"""运行时配置（12-factor：全部可由环境变量覆盖）。"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """应用级配置。默认值即可在本地零依赖启动（Fake 模型 + 内存存储）。"""

    model_config = SettingsConfigDict(
        env_prefix="INSPECTION_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: str = "local"
    log_level: str = "INFO"
    app_name: str = "dewu-inspection-agent-platform"

    # 配置资产（DSL / 知识库 / 策略 / 评测集）
    plans_dir: Path = Field(default=REPO_ROOT / "config" / "plans")
    knowledge_dir: Path = Field(default=REPO_ROOT / "config" / "knowledge")
    policy_file: Path = Field(default=REPO_ROOT / "config" / "policy.yaml")
    eval_dataset: Path = Field(default=REPO_ROOT / "config" / "eval" / "labeled_samples.jsonl")

    # 模型侧
    model_provider: str = "fake"  # fake | qwen_vl
    qwen_vl_base_url: str = ""
    qwen_vl_api_key: str = ""
    qwen_vl_model: str = "qwen3-vl-plus"
    model_timeout_s: float = 8.0
    model_max_retries: int = 2

    # 编排侧
    node_timeout_s: float = 4.0
    node_max_retries: int = 2
    max_dag_concurrency: int = 4

    # HITL
    review_queue_capacity: int = 10_000

    # 安全
    api_keys: str = "agent-local:agent,reviewer-local:reviewer,admin-local:admin"

    # 观测
    otel_exporter: str = "none"

    def api_key_map(self) -> dict[str, str]:
        """解析 ``token:role`` 列表。"""

        mapping: dict[str, str] = {}
        for pair in self.api_keys.split(","):
            pair = pair.strip()
            if not pair or ":" not in pair:
                continue
            token, role = pair.split(":", 1)
            mapping[token.strip()] = role.strip()
        return mapping


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """进程级缓存的配置单例。"""

    return Settings()
