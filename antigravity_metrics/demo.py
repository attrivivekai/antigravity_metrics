#!/usr/bin/env python3
"""
Demo script: Simulates an active Antigravity IDE session sending metrics.

Run:  python -m antigravity_metrics.demo
      (requires the server to be running on port 8477)
"""

import asyncio
import random
import time

from .tracker import TokenTracker


MODELS = [
    ("claude-3.5-sonnet", 200000),
    ("gpt-4o", 128000),
    ("deepseek-v3", 128000),
    ("gemini-1.5-pro", 1000000),
]

TOOLS = ["code_generator", "refactor", "explain", "debug", "test_generator", "summarize", "search"]

COST_PER_M = {
    "claude-3.5-sonnet": (3.0, 15.0),
    "gpt-4o": (2.5, 10.0),
    "deepseek-v3": (0.27, 1.10),
    "gemini-1.5-pro": (1.25, 5.0),
}


async def simulate():
    tracker = TokenTracker()
    model, ctx_window = random.choice(MODELS)

    await tracker.start_session(model=model, context_window=ctx_window)
    print(f"Session started: {tracker.session_id} | Model: {model} | Context: {ctx_window:,}")

    context_used = 0
    call_num = 0

    try:
        while True:
            call_num += 1
            input_tokens = random.randint(200, 8000)
            output_tokens = random.randint(100, 4000)
            cache_read = random.randint(0, 5000) if call_num > 3 else 0
            cache_write = random.randint(0, 2000) if call_num <= 5 else 0
            latency = random.uniform(400, 5000)
            tool = random.choice(TOOLS)

            input_cost, output_cost = COST_PER_M.get(model, (3.0, 15.0))
            cost = (input_tokens * input_cost + output_tokens * output_cost) / 1_000_000

            context_used = min(ctx_window, context_used + input_tokens + output_tokens - cache_read)

            event = await tracker.record(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cache_read_tokens=cache_read,
                cache_write_tokens=cache_write,
                context_used=context_used,
                tool_name=tool,
                latency_ms=latency,
                cost_usd=cost,
            )

            print(
                f"  [{call_num:>3}] ↓{input_tokens:>5} ↑{output_tokens:>5} "
                f"cache:{cache_read:>5} ctx:{context_used:>7,}/{ctx_window:,} "
                f"tool:{tool:<15} {latency:>6.0f}ms ${cost:.4f}"
            )

            await asyncio.sleep(random.uniform(0.8, 3.0))

    except KeyboardInterrupt:
        await tracker.end_session()
        m = tracker.metrics
        print(f"\nSession ended: {m.session_id}")
        print(f"  Total tokens: {m.total_tokens:,}")
        print(f"  Total cost:   ${m.total_cost_usd:.4f}")
        print(f"  Calls:        {m.num_calls}")
        print(f"  Avg latency:  {m.avg_latency_ms:.0f}ms")


if __name__ == "__main__":
    asyncio.run(simulate())
