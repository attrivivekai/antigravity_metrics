# Antigravity Metrics

Real-time token and context metrics dashboard for Antigravity IDE. Tracks LLM token usage, context window utilization, latency, and costs across AI agent sessions.

## Features

- **Live Dashboard** — Real-time WebSocket-powered UI with charts and activity feed
- **Token Tracking** — Input, output, cache read/write tokens per session
- **Context Window Gauge** — Visual ring showing context utilization percentage
- **Cost Estimation** — Automatic cost calculation based on model pricing
- **Persistent Storage** — SQLite-backed session and event history
- **Multi-Model Support** — GPT-4o, Claude 3.5 Sonnet, DeepSeek, Gemini, and more

## Installation

```bash
cd antigravity-metrics
pip install -e .
```

Or install dependencies only:

```bash
pip install aiohttp>=3.9.0
```

## Running the Server

Start the metrics dashboard server:

```bash
python -m antigravity_metrics.server
```

Or use the installed console script:

```bash
antigravity-metrics
```

The server starts on `http://127.0.0.1:8477` by default. It will automatically open the dashboard in your browser.

To use a custom port:

```bash
METRICS_PORT=9000 python -m antigravity_metrics.server
```

## Connecting from Antigravity IDE

Use the `TokenTracker` client in your agent code:

```python
import asyncio
from antigravity_metrics import TokenTracker

async def main():
    tracker = TokenTracker(server_url="http://127.0.0.1:8477")

    # Start a tracking session
    await tracker.start_session(
        model="claude-3.5-sonnet",
        context_window=200_000,
    )

    # After each LLM call, record usage
    await tracker.record(
        input_tokens=1500,
        output_tokens=800,
        cache_read_tokens=3000,
        context_used=25000,
        tool_name="code_generator",
        latency_ms=2500,
        cost_usd=0.032,
    )

    # End the session when done
    await tracker.end_session()

asyncio.run(main())
```

### Context Manager Style

```python
async with TokenTracker() as tracker:
    await tracker.start_session(model="gpt-4o", context_window=128000)
    await tracker.record(input_tokens=500, output_tokens=200)
    # session ends automatically
```

### TokenTracker Parameters

| Parameter | Default | Description |
|---|---|---|
| `server_url` | `http://127.0.0.1:8477` | Metrics server URL |
| `session_id` | auto-generated | Custom session identifier |
| `auto_flush` | `True` | Auto-send events to server |
| `flush_interval` | `1.0` | Seconds between flushes |

## Running the Demo

Simulate an active Antigravity session with random metrics:

```bash
# Terminal 1: Start the server
python -m antigravity_metrics.server

# Terminal 2: Run the demo
python -m antigravity_metrics.demo
```

Press `Ctrl+C` to stop the demo and see session summary.

## API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/` | Dashboard UI |
| `GET` | `/api/health` | Server health check |
| `POST` | `/api/sessions/start` | Start a new session |
| `POST` | `/api/sessions/end` | End a session |
| `GET` | `/api/sessions` | List recent sessions |
| `GET` | `/api/sessions/current` | Active sessions |
| `GET` | `/api/sessions/{id}` | Session detail |
| `POST` | `/api/events` | Record usage events |
| `GET` | `/api/costs` | Model pricing reference |
| `WS` | `/ws` | WebSocket for live updates |

## Project Structure

```
antigravity-metrics/
├── antigravity_metrics/
│   ├── __init__.py      # Package exports
│   ├── models.py        # UsageEvent & SessionMetrics dataclasses
│   ├── tracker.py       # TokenTracker client
│   ├── storage.py       # SQLite persistent storage
│   ├── server.py        # aiohttp web server
│   └── demo.py          # Simulation script
├── dashboard/
│   └── index.html       # Real-time dashboard UI
├── examples/
│   └── integration_example.py
└── pyproject.toml
```

## Data Storage

Metrics are stored in `~/.antigravity-metrics/metrics.db` (SQLite). The database persists across server restarts.

## License

MIT
