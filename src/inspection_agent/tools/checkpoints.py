"""幂等检查点：以 ``task_id`` 为键记录每个工具调用的结果，失败重试时可复用。

对应技术点「Agent 稳定性与评测」：工具调用通过 task_id 实现幂等等。
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, TypeVar

T = TypeVar("T")


@dataclass
class TaskRecord:
    task_id: str
    status: str
    attempts: int
    payload: dict[str, Any] = field(default_factory=dict)
    updated_at: float = field(default_factory=time.time)


def make_task_id(*parts: object) -> str:
    """稳定 task_id：相同输入 → 相同 id（跨进程/重启一致）。"""

    raw = json.dumps([str(p) for p in parts], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


class IdempotentExecutor:
    """带幂等缓存、超时与重试的执行器（线程安全）。

    - ``task_id`` 命中 ``succeeded`` → 直接返回缓存结果，不重复调用模型/工具；
    - 超时 → 更新为 ``timeout`` 并按策略重试，始终失败则抛出 ``TaskTimeoutError``；
    - 所有尝试都写入审计记录，供评测与排障使用。
    """

    def __init__(self, max_attempts: int = 2) -> None:
        self._max_attempts = max(1, max_attempts)
        self._records: dict[str, TaskRecord] = {}
        self._lock = threading.RLock()

    @property
    def records(self) -> dict[str, TaskRecord]:
        with self._lock:
            return dict(self._records)

    def get(self, task_id: str) -> TaskRecord | None:
        with self._lock:
            return self._records.get(task_id)

    async def run(
        self,
        task_id: str,
        fn: Callable[[], Awaitable[T]],
        *,
        timeout_s: float,
        serializer: Callable[[T], dict[str, Any]],
        deserializer: Callable[[dict[str, Any]], T],
    ) -> T:
        import asyncio

        with self._lock:
            rec = self._records.get(task_id)
            if rec is not None and rec.status == "succeeded":
                return deserializer(rec.payload)

        last_error: Exception | None = None
        attempts = 0
        while attempts < self._max_attempts:
            attempts += 1
            self._record(task_id, "running", attempts)
            try:
                result = await asyncio.wait_for(fn(), timeout=timeout_s)
                payload = serializer(result)
                self._record(task_id, "succeeded", attempts, payload)
                return result
            except TimeoutError as exc:
                last_error = exc
                self._record(task_id, "timeout", attempts)
            except Exception as exc:
                last_error = exc
                self._record(task_id, "failed", attempts)
        raise TaskExecutionError(
            f"task {task_id} failed after {attempts} attempt(s): {last_error!r}"
        ) from last_error

    def _record(
        self, task_id: str, status: str, attempts: int, payload: dict[str, Any] | None = None
    ) -> None:
        with self._lock:
            self._records[task_id] = TaskRecord(
                task_id=task_id,
                status=status,
                attempts=attempts,
                payload=payload or {},
            )


class TaskExecutionError(RuntimeError):
    """任务在重试后仍失败（含超时）。"""
