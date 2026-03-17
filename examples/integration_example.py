#!/usr/bin/env python3
"""
Example: How to integrate TokenTracker into your Antigravity IDE agent.

This shows the minimal API you need to track token usage at runtime.
"""

import asyncio
from antigravity_metrics import TokenTracker


async def agent_workflow():
    tracker = TokenTracker(server_url="http://127.0.0.1:8477")

    # Start session with model info
    await tracker.start_session(
        model="claude-3.5-sonnet",
        context_window=200_000,
        metadata={"project": "my-app", "agent": "code-reviewer"},
    )

    try:
        # Simulate agent calls — replace with your actual LLM calls
        for i in range(5):
            # Your LLM call here
            # response = await llm.generate(prompt)
            # usage = response.usage

            # Track it:
            await tracker.record(
                input_tokens=1500 + i * 200,
                output_tokens=800 + i * 100,
                cache_read_tokens=3000,
                context_used=25000 + i * 3000,
                tool_name="code_generator",
                latency_ms=2500,
                cost_usd=0.032,
            )

            await asyncio.sleep(1)

    finally:
        await tracker.end_session()


if __name__ == "__main__":
    asyncio.run(agent_workflow())
