from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field, asdict
from typing import Optional


@dataclass
class UsageEvent:
    """A single token usage event from an AI agent call."""
    timestamp: float
    session_id: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    context_window: int = 0
    context_used: int = 0
    model: str = ""
    tool_name: str = ""
    latency_ms: float = 0.0
    cost_usd: float = 0.0
    metadata: dict = field(default_factory=dict)

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    @property
    def context_utilization(self) -> float:
        if self.context_window == 0:
            return 0.0
        return (self.context_used / self.context_window) * 100

    @property
    def cache_total(self) -> int:
        return self.cache_read_tokens + self.cache_write_tokens

    def to_dict(self) -> dict:
        d = asdict(self)
        d["total_tokens"] = self.total_tokens
        d["context_utilization"] = round(self.context_utilization, 2)
        d["cache_total"] = self.cache_total
        return d


@dataclass
class SessionMetrics:
    """Aggregated metrics for a tracking session."""
    session_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    started_at: float = field(default_factory=time.time)
    ended_at: Optional[float] = None

    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_cache_read: int = 0
    total_cache_write: int = 0
    total_cost_usd: float = 0.0
    total_latency_ms: float = 0.0

    num_calls: int = 0
    max_context_used: int = 0
    context_window: int = 0
    model: str = ""

    # Per-minute tracking
    _events: list = field(default_factory=list, repr=False)

    @property
    def total_tokens(self) -> int:
        return self.total_input_tokens + self.total_output_tokens

    @property
    def avg_tokens_per_call(self) -> float:
        if self.num_calls == 0:
            return 0.0
        return self.total_tokens / self.num_calls

    @property
    def avg_latency_ms(self) -> float:
        if self.num_calls == 0:
            return 0.0
        return self.total_latency_ms / self.num_calls

    @property
    def context_utilization(self) -> float:
        if self.context_window == 0:
            return 0.0
        return (self.max_context_used / self.context_window) * 100

    def record(self, event: UsageEvent):
        self.total_input_tokens += event.input_tokens
        self.total_output_tokens += event.output_tokens
        self.total_cache_read += event.cache_read_tokens
        self.total_cache_write += event.cache_write_tokens
        self.total_cost_usd += event.cost_usd
        self.total_latency_ms += event.latency_ms
        self.num_calls += 1
        self.max_context_used = max(self.max_context_used, event.context_used)
        if event.context_window > 0:
            self.context_window = event.context_window
        if event.model:
            self.model = event.model
        self._events.append(event)

    def tokens_last_60s(self, now: Optional[float] = None) -> int:
        now = now or time.time()
        cutoff = now - 60.0
        return sum(e.total_tokens for e in self._events if e.timestamp >= cutoff)

    def tokens_last_minute_buckets(self, buckets: int = 60, now: Optional[float] = None) -> list[int]:
        """Return per-second token counts for the last N seconds."""
        now = now or time.time()
        result = [0] * buckets
        for e in self._events:
            idx = buckets - 1 - int(now - e.timestamp)
            if 0 <= idx < buckets:
                result[idx] += e.total_tokens
        return result

    def to_dict(self) -> dict:
        return {
            "session_id": self.session_id,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "total_input_tokens": self.total_input_tokens,
            "total_output_tokens": self.total_output_tokens,
            "total_cache_read": self.total_cache_read,
            "total_cache_write": self.total_cache_write,
            "total_tokens": self.total_tokens,
            "total_cost_usd": round(self.total_cost_usd, 6),
            "total_latency_ms": round(self.total_latency_ms, 2),
            "num_calls": self.num_calls,
            "avg_tokens_per_call": round(self.avg_tokens_per_call, 1),
            "avg_latency_ms": round(self.avg_latency_ms, 2),
            "max_context_used": self.max_context_used,
            "context_window": self.context_window,
            "context_utilization": round(self.context_utilization, 2),
            "model": self.model,
        }
