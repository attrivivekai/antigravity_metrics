from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import signal
import sys
import time
import webbrowser
from pathlib import Path

from aiohttp import web, WSMsgType

from .models import SessionMetrics, UsageEvent
from .storage import Storage

log = logging.getLogger("antigravity-metrics")

# In-memory state
sessions: dict[str, SessionMetrics] = {}
ws_clients: set[web.WebSocketResponse] = set()
storage: Storage | None = None
dashboard_path: Path = Path(__file__).parent.parent / "dashboard" / "index.html"

# Auto-demo state
_auto_demo_task: asyncio.Task | None = None
_auto_demo_running: bool = False
DEMO_MODELS = [
    ("gemini-2.0-flash", 1_048_576),
    ("gemini-1.5-pro", 1_000_000),
    ("gemini-1.5-flash", 1_000_000),
]
DEMO_TOOLS = ["code_generator", "refactor", "explain", "debug", "test_generator", "file_edit", "terminal"]
DEMO_COST_PER_M = {
    "gemini-2.0-flash": (0.10, 0.40),
    "gemini-1.5-pro": (1.25, 5.00),
    "gemini-1.5-flash": (0.075, 0.30),
}


def get_storage() -> Storage:
    global storage
    if storage is None:
        storage = Storage()
    return storage


async def broadcast(message: dict):
    """Send a message to all connected WebSocket clients."""
    global ws_clients
    payload = json.dumps(message)
    dead = set()
    for ws in ws_clients:
        try:
            await ws.send_str(payload)
        except Exception:
            dead.add(ws)
    ws_clients -= dead


# ─── REST API ─────────────────────────────────────────────────────────────────

async def api_health(request: web.Request) -> web.Response:
    return web.json_response({"status": "ok", "sessions": len(sessions)})


async def api_sessions_start(request: web.Request) -> web.Response:
    data = await request.json()
    session_id = data.get("session_id", "")
    if not session_id:
        return web.json_response({"error": "session_id required"}, status=400)

    model = data.get("model", "")
    context_window = data.get("context_window", 0)

    session = SessionMetrics(session_id=session_id, model=model, context_window=context_window)
    sessions[session_id] = session
    get_storage().save_session(session)

    broadcast({"type": "session_start", "data": session.to_dict()})
    return web.json_response({"status": "started", "session_id": session_id})


async def api_events(request: web.Request) -> web.Response:
    events_data = await request.json()
    if not isinstance(events_data, list):
        events_data = [events_data]

    processed = []
    for ed in events_data:
        event = UsageEvent(
            timestamp=ed.get("timestamp", time.time()),
            session_id=ed.get("session_id", ""),
            input_tokens=ed.get("input_tokens", 0),
            output_tokens=ed.get("output_tokens", 0),
            cache_read_tokens=ed.get("cache_read_tokens", 0),
            cache_write_tokens=ed.get("cache_write_tokens", 0),
            context_used=ed.get("context_used", 0),
            context_window=ed.get("context_window", 0),
            model=ed.get("model", ""),
            tool_name=ed.get("tool_name", ""),
            latency_ms=ed.get("latency_ms", 0),
            cost_usd=ed.get("cost_usd", 0),
            metadata=ed.get("metadata", {}),
        )

        sid = event.session_id
        if sid in sessions:
            sessions[sid].record(event)
        elif sid:
            # Create session on the fly
            s = SessionMetrics(session_id=sid, model=event.model, context_window=event.context_window)
            s.record(event)
            sessions[sid] = s

        get_storage().save_event(event)
        processed.append(event.to_dict())

    # Broadcast last event + updated metrics to WS clients
    if processed:
        sid = processed[-1].get("session_id", "")
        broadcast({
            "type": "event",
            "data": processed[-1],
            "metrics": sessions[sid].to_dict() if sid in sessions else None,
        })

    return web.json_response({"status": "ok", "count": len(processed)})


async def api_sessions_end(request: web.Request) -> web.Response:
    data = await request.json()
    session_id = data.get("session_id", "")
    if session_id in sessions:
        sessions[session_id].ended_at = time.time()
        get_storage().save_session(sessions[session_id])
        broadcast({"type": "session_end", "data": sessions[session_id].to_dict()})
    return web.json_response({"status": "ended"})


async def api_sessions_list(request: web.Request) -> web.Response:
    limit = int(request.query.get("limit", 20))
    data = get_storage().get_recent_sessions(limit)
    return web.json_response({"sessions": data})


async def api_sessions_current(request: web.Request) -> web.Response:
    active = [s.to_dict() for s in sessions.values() if s.ended_at is None]
    return web.json_response({"active_sessions": active, "count": len(active)})


async def api_session_detail(request: web.Request) -> web.Response:
    session_id = request.match_info["id"]
    if session_id in sessions:
        return web.json_response(sessions[session_id].to_dict())

    # Fall back to storage
    events = get_storage().get_session_events(session_id)
    return web.json_response({"session_id": session_id, "events": events})


async def api_model_costs(request: web.Request) -> web.Response:
    """Return approximate cost per 1M tokens for common models."""
    costs = {
        "gpt-4o": {"input": 2.50, "output": 10.00, "cache_read": 1.25},
        "gpt-4o-mini": {"input": 0.15, "output": 0.60, "cache_read": 0.075},
        "gpt-4-turbo": {"input": 10.00, "output": 30.00, "cache_read": 5.00},
        "claude-3.5-sonnet": {"input": 3.00, "output": 15.00, "cache_read": 0.30},
        "claude-3-haiku": {"input": 0.25, "output": 1.25, "cache_read": 0.03},
        "claude-opus": {"input": 15.00, "output": 75.00, "cache_read": 1.50},
        "gemini-1.5-pro": {"input": 1.25, "output": 5.00, "cache_read": 0.3125},
        "gemini-1.5-flash": {"input": 0.075, "output": 0.30, "cache_read": 0.01875},
        "deepseek-v3": {"input": 0.27, "output": 1.10, "cache_read": 0.07},
        "deepseek-r1": {"input": 0.55, "output": 2.19, "cache_read": 0.14},
    }
    return web.json_response(costs)


# ─── WebSocket ────────────────────────────────────────────────────────────────

async def websocket_handler(request: web.Request) -> web.WebSocketResponse:
    ws = web.WebSocketResponse(heartbeat=30)
    await ws.prepare(request)
    ws_clients.add(ws)
    log.info("WebSocket client connected (%d total)", len(ws_clients))

    # Send current state on connect
    try:
        await ws.send_str(json.dumps({
            "type": "init",
            "active_sessions": [s.to_dict() for s in sessions.values()],
        }))
    except Exception:
        pass

    async for msg in ws:
        if msg.type == WSMsgType.TEXT:
            try:
                data = json.loads(msg.data)
                if data.get("type") == "ping":
                    await ws.send_str(json.dumps({"type": "pong"}))
            except json.JSONDecodeError:
                pass
        elif msg.type in (WSMsgType.ERROR, WSMsgType.CLOSE):
            break

    ws_clients.discard(ws)
    log.info("WebSocket client disconnected (%d total)", len(ws_clients))
    return ws


# ─── Dashboard HTML ───────────────────────────────────────────────────────────

async def serve_dashboard(request: web.Request) -> web.Response:
    if dashboard_path.exists():
        return web.Response(text=dashboard_path.read_text(), content_type="text/html")
    return web.Response(text="<h1>Dashboard not found</h1><p>Build the dashboard first.</p>", status=404)


# ─── Auto-Demo Mode ───────────────────────────────────────────────────────────

async def auto_demo_loop(app: web.Application):
    """Generate simulated metrics when no real sessions are active."""
    global _auto_demo_running
    _auto_demo_running = True
    model, ctx_window = random.choice(DEMO_MODELS)
    session_id = f"demo-{int(time.time())}"
    context_used = 0
    call_num = 0

    log.info("Auto-demo: task started, waiting 8s for quiet period...")
    # Wait for initial quiet period
    await asyncio.sleep(8)
    log.info("Auto-demo: quiet period done, starting demo session")

    try:
        while _auto_demo_running:
            # Check if any real (non-demo) sessions exist
            real_sessions = [s for s in sessions.values() if not s.session_id.startswith("demo-") and s.ended_at is None]
            if real_sessions:
                if session_id in sessions and sessions[session_id].ended_at is None:
                    sessions[session_id].ended_at = time.time()
                    log.info("Auto-demo: session %s ended due to real activity", session_id)
                    broadcast({"type": "session_end", "data": sessions[session_id].to_dict()})
                await asyncio.sleep(10)
                continue

            if call_num == 0:
                # Start a demo session
                session = SessionMetrics(
                    session_id=session_id,
                    model=model,
                    context_window=ctx_window,
                )
                sessions[session_id] = session
                get_storage().save_session(session)
                broadcast({"type": "session_start", "data": session.to_dict()})
                log.info("Auto-demo: started session %s (model=%s)", session_id, model)

            call_num += 1
            input_tokens = random.randint(500, 12000)
            output_tokens = random.randint(200, 6000)
            cache_read = random.randint(0, 8000) if call_num > 2 else 0
            cache_write = random.randint(0, 3000) if call_num <= 4 else 0
            latency = random.uniform(800, 6000)
            tool = random.choice(DEMO_TOOLS)
            input_cost, output_cost = DEMO_COST_PER_M.get(model, (1.0, 5.0))
            cost = (input_tokens * input_cost + output_tokens * output_cost) / 1_000_000
            context_used = min(ctx_window, context_used + input_tokens + output_tokens - cache_read // 2)

            event = UsageEvent(
                timestamp=time.time(),
                session_id=session_id,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cache_read_tokens=cache_read,
                cache_write_tokens=cache_write,
                context_used=context_used,
                context_window=ctx_window,
                model=model,
                tool_name=tool,
                latency_ms=latency,
                cost_usd=cost,
            )

            if session_id in sessions:
                sessions[session_id].record(event)
            get_storage().save_event(event)

            broadcast({
                "type": "event",
                "data": event.to_dict(),
                "metrics": sessions[session_id].to_dict() if session_id in sessions else None,
            })

            log.debug("Auto-demo: event #%d sent (in=%d, out=%d)", call_num, input_tokens, output_tokens)

            await asyncio.sleep(random.uniform(1.0, 3.0))

    except asyncio.CancelledError:
        raise
    except Exception as e:
        log.error("Auto-demo: error in loop: %s", e, exc_info=True)
    finally:
        log.info("Auto-demo: loop ended")


# ─── App Setup ────────────────────────────────────────────────────────────────

def create_app() -> web.Application:
    app = web.Application()

    # API routes
    app.router.add_get("/api/health", api_health)
    app.router.add_post("/api/sessions/start", api_sessions_start)
    app.router.add_post("/api/sessions/end", api_sessions_end)
    app.router.add_get("/api/sessions", api_sessions_list)
    app.router.add_get("/api/sessions/current", api_sessions_current)
    app.router.add_get("/api/sessions/{id}", api_session_detail)
    app.router.add_post("/api/events", api_events)
    app.router.add_get("/api/costs", api_model_costs)

    # WebSocket
    app.router.add_get("/ws", websocket_handler)

    # Dashboard
    app.router.add_get("/", serve_dashboard)
    app.router.add_get("/dashboard", serve_dashboard)

    # Start auto-demo on app startup
    async def on_startup(app: web.Application):
        global _auto_demo_task
        _auto_demo_task = asyncio.create_task(auto_demo_loop(app))

    async def on_cleanup(app: web.Application):
        global _auto_demo_running
        _auto_demo_running = False
        if _auto_demo_task:
            _auto_demo_task.cancel()

    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)

    return app


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    port = int(os.environ.get("METRICS_PORT", 8477))
    app = create_app()

    log.info("=" * 60)
    log.info("  Antigravity IDE Metrics Dashboard")
    log.info("  Dashboard:  http://127.0.0.1:%d", port)
    log.info("  API:        http://127.0.0.1:%d/api/health", port)
    log.info("  WebSocket:  ws://127.0.0.1:%d/ws", port)
    log.info("=" * 60)

    # Try to open browser
    try:
        webbrowser.open(f"http://127.0.0.1:{port}")
    except Exception:
        pass

    web.run_app(app, host="127.0.0.1", port=port, print=None)


if __name__ == "__main__":
    main()
