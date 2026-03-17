from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any, Callable, Optional

import aiohttp

from .models import SessionMetrics, UsageEvent


class TokenTracker:
    """
    Client for sending metrics to the Antigravity Metrics dashboard.

    Usage from your Antigravity IDE agent:
        tracker = TokenTracker()
        await tracker.start_session(model="gpt-4o", context_window=128000)

        # After each LLM call:
        await tracker.record(
            input_tokens=1500,
            output_tokens=800,
            context_used=12000,
            model="gpt-4o",
            tool_name="code_generator",
            latency_ms=3200,
        )

        await tracker.end_session()
    """

    def __init__(
        self,
        server_url: str = "http://127.0.0.1:8477",
        session_id: Optional[str] = None,
        auto_flush: bool = True,
        flush_interval: float = 1.0,
    ):
        self.server_url = server_url.rstrip("/")
        self.session_id = session_id or uuid.uuid4().hex[:12]
        self.auto_flush = auto_flush
        self.flush_interval = flush_interval
        self._local_metrics = SessionMetrics(session_id=self.session_id)
        self._pending: list[UsageEvent] = []
        self._flush_task: Optional[asyncio.Task] = None
        self._session: Optional[aiohttp.ClientSession] = None
        self._started = False

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def start_session(
        self,
        model: str = "",
        context_window: int = 0,
        metadata: Optional[dict] = None,
    ):
        """Initialize a new tracking session."""
        self._local_metrics = SessionMetrics(session_id=self.session_id)
        self._local_metrics.model = model
        self._local_metrics.context_window = context_window

        self._started = True
        if self.auto_flush:
            self._flush_task = asyncio.create_task(self._auto_flush_loop())

        try:
            session = await self._get_session()
            await session.post(
                f"{self.server_url}/api/sessions/start",
                json={
                    "session_id": self.session_id,
                    "model": model,
                    "context_window": context_window,
                    "metadata": metadata or {},
                },
                timeout=aiohttp.ClientTimeout(total=2),
            )
        except Exception:
            pass  # Non-blocking: works even if server is down

    async def record(
        self,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cache_read_tokens: int = 0,
        cache_write_tokens: int = 0,
        context_used: int = 0,
        context_window: int = 0,
        model: str = "",
        tool_name: str = "",
        latency_ms: float = 0.0,
        cost_usd: float = 0.0,
        metadata: Optional[dict] = None,
    ) -> UsageEvent:
        """Record a single token usage event."""
        event = UsageEvent(
            timestamp=time.time(),
            session_id=self.session_id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_read_tokens=cache_read_tokens,
            cache_write_tokens=cache_write_tokens,
            context_used=context_used,
            context_window=context_window or self._local_metrics.context_window,
            model=model or self._local_metrics.model,
            tool_name=tool_name,
            latency_ms=latency_ms,
            cost_usd=cost_usd,
            metadata=metadata or {},
        )

        self._local_metrics.record(event)
        self._pending.append(event)
        return event

    async def _auto_flush_loop(self):
        while self._started:
            await asyncio.sleep(self.flush_interval)
            await self.flush()

    async def flush(self):
        """Send pending events to the server."""
        if not self._pending:
            return
        events = self._pending.copy()
        self._pending.clear()

        try:
            session = await self._get_session()
            await session.post(
                f"{self.server_url}/api/events",
                json=[e.to_dict() for e in events],
                timeout=aiohttp.ClientTimeout(total=2),
            )
        except Exception:
            # Re-queue failed events (with a limit to prevent memory issues)
            self._pending = events[-100:] + self._pending

    async def end_session(self):
        """End the tracking session."""
        self._started = False
        if self._flush_task:
            self._flush_task.cancel()
            try:
                await self._flush_task
            except asyncio.CancelledError:
                pass

        self._local_metrics.ended_at = time.time()
        await self.flush()

        try:
            session = await self._get_session()
            await session.post(
                f"{self.server_url}/api/sessions/end",
                json=self._local_metrics.to_dict(),
                timeout=aiohttp.ClientTimeout(total=2),
            )
        except Exception:
            pass

        if self._session and not self._session.closed:
            await self._session.close()

    @property
    def metrics(self) -> SessionMetrics:
        return self._local_metrics

    def get_snapshot(self) -> dict:
        """Get current metrics snapshot (sync, no network)."""
        return self._local_metrics.to_dict()

    async def __aenter__(self) -> "TokenTracker":
        return self

    async def __aexit__(self, *args):
        await self.end_session()
