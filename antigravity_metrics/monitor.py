#!/usr/bin/env python3
"""
Monitor for Antigravity IDE — watches logs and conversation files,
extracts usage metrics, and sends them to the metrics dashboard.

Run:  python -m antigravity_metrics.monitor
      (requires the metrics server to be running on port 8477)

The monitor detects:
  - API calls from the Antigravity extension logs
  - Conversation activity (message counts, file sizes as context proxy)
  - Active sessions and context window state
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import glob as globmod
from pathlib import Path
from typing import Optional

import aiohttp

# ─── Constants ────────────────────────────────────────────────────────────────

ANTIGRAVITY_CONFIG_DIR = Path.home() / ".config" / "Antigravity"
ANTIGRAVITY_DATA_DIR = Path.home() / ".gemini" / "antigravity"
DEFAULT_SERVER_URL = "http://127.0.0.1:8477"

# Known Gemini model context windows
MODEL_CONTEXT_WINDOWS = {
    "gemini-2.0-flash": 1_048_576,
    "gemini-1.5-pro": 1_000_000,
    "gemini-1.5-flash": 1_000_000,
    "gemini-2.5-pro": 1_048_576,
    "gemini-2.5-flash": 1_048_576,
}

# Rough token estimation: ~4 characters per token for English text
CHARS_PER_TOKEN = 4


class AntigravityMonitor:
    """
    Monitors Antigravity IDE state and sends metrics to the dashboard.

    Detection methods:
    1. Extension log watching — detects API calls and message counts
    2. Conversation file monitoring — estimates context size from file growth
    3. Process monitoring — detects active antigravity sessions
    """

    def __init__(
        self,
        server_url: str = DEFAULT_SERVER_URL,
        poll_interval: float = 3.0,
    ):
        self.server_url = server_url.rstrip("/")
        self.poll_interval = poll_interval
        self._session: Optional[aiohttp.ClientSession] = None
        self._running = False
        self._session_id: Optional[str] = None
        self._last_log_position: dict[str, int] = {}
        self._last_conv_sizes: dict[str, int] = {}
        self._total_api_calls = 0
        self._total_input_tokens = 0
        self._total_output_tokens = 0
        self._total_cache_tokens = 0
        self._context_used = 0
        self._context_window = 1_048_576  # default Gemini context
        self._model = "gemini-2.0-flash"
        self._last_event_time = 0.0

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    def _get_latest_log_dir(self) -> Optional[Path]:
        """Find the most recent antigravity log directory."""
        logs_dir = ANTIGRAVITY_CONFIG_DIR / "logs"
        if not logs_dir.exists():
            return None

        log_dirs = sorted(logs_dir.iterdir(), reverse=True)
        for d in log_dirs:
            if d.is_dir():
                return d
        return None

    def _find_extension_log(self) -> Optional[Path]:
        """Find the antigravity extension log file."""
        log_dir = self._get_latest_log_dir()
        if not log_dir:
            return None

        # Look for window1/exthost/google.antigravity/ directory
        for pattern in ["window*/exthost/google.antigravity/*.log", "window*/exthost/exthost.log"]:
            matches = sorted(log_dir.glob(pattern))
            if matches:
                return matches[-1]

        # Fallback: check main renderer log
        for pattern in ["window*/renderer.log"]:
            matches = sorted(log_dir.glob(pattern))
            if matches:
                return matches[-1]

        return None

    def _get_conversation_files(self) -> list[Path]:
        """Get all conversation protobuf files."""
        conv_dir = ANTIGRAVITY_DATA_DIR / "conversations"
        if not conv_dir.exists():
            return []
        return sorted(conv_dir.glob("*.pb"), key=lambda p: p.stat().st_mtime, reverse=True)

    def _get_implicit_files(self) -> list[Path]:
        """Get implicit session files."""
        impl_dir = ANTIGRAVITY_DATA_DIR / "implicit"
        if not impl_dir.exists():
            return []
        return sorted(impl_dir.glob("*.pb"), key=lambda p: p.stat().st_mtime, reverse=True)

    def _estimate_tokens_from_size(self, size_bytes: int) -> int:
        """Estimate token count from file size (rough approximation)."""
        return max(0, size_bytes // CHARS_PER_TOKEN)

    def _parse_log_for_api_calls(self, log_path: Path) -> list[dict]:
        """Parse extension log for API call indicators."""
        events = []
        if not log_path.exists():
            return events

        try:
            pos = self._last_log_position.get(str(log_path), 0)
            size = log_path.stat().st_size

            # If file was truncated, reset position
            if size < pos:
                pos = 0

            with open(log_path, "r", errors="replace") as f:
                f.seek(pos)
                for line in f:
                    # Detect API calls: "Requesting planner with N chat messages"
                    msg_match = re.search(r"Requesting planner with (\d+) chat messages", line)
                    if msg_match:
                        msg_count = int(msg_match.group(1))
                        events.append({
                            "type": "api_call",
                            "message_count": msg_count,
                            "timestamp": time.time(),
                        })

                    # Detect API URL calls
                    url_match = re.search(r"URL: (https://[^\s]+)", line)
                    if url_match and "cloudcode" in url_match.group(1):
                        events.append({
                            "type": "api_url",
                            "url": url_match.group(1),
                            "timestamp": time.time(),
                        })

                    # Detect errors
                    error_match = re.search(r"(?:ERROR|error).*?internal error", line, re.IGNORECASE)
                    if error_match:
                        events.append({
                            "type": "error",
                            "timestamp": time.time(),
                        })

                self._last_log_position[str(log_path)] = f.tell()
        except Exception:
            pass

        return events

    def _check_conversation_activity(self) -> dict:
        """Check conversation files for activity changes."""
        result = {
            "new_activity": False,
            "estimated_context": 0,
            "num_conversations": 0,
        }

        conv_files = self._get_conversation_files()
        impl_files = self._get_implicit_files()
        all_files = conv_files[:10] + impl_files[:5]  # limit to recent files

        result["num_conversations"] = len(conv_files) + len(impl_files)

        total_size = 0
        for f in all_files:
            try:
                size = f.stat().st_size
                total_size += size
                last_size = self._last_conv_sizes.get(str(f), 0)
                if size > last_size:
                    result["new_activity"] = True
                self._last_conv_sizes[str(f)] = size
            except Exception:
                pass

        result["estimated_context"] = self._estimate_tokens_from_size(total_size)
        return result

    def _is_antigravity_running(self) -> bool:
        """Check if antigravity process is running."""
        try:
            import subprocess
            result = subprocess.run(
                ["pgrep", "-f", "antigravity"],
                capture_output=True,
                timeout=2,
            )
            return result.returncode == 0
        except Exception:
            # Fallback: check for the lock file
            lock_file = ANTIGRAVITY_CONFIG_DIR / "code.lock"
            if lock_file.exists():
                try:
                    mtime = lock_file.stat().st_mtime
                    return (time.time() - mtime) < 300  # active if modified in last 5 min
                except Exception:
                    pass
            return False

    async def _send_session_start(self):
        """Send session start event to dashboard."""
        if self._session_id:
            return

        self._session_id = f"monitor-{int(time.time())}"
        try:
            http = await self._get_session()
            await http.post(
                f"{self.server_url}/api/sessions/start",
                json={
                    "session_id": self._session_id,
                    "model": self._model,
                    "context_window": self._context_window,
                },
                timeout=aiohttp.ClientTimeout(total=3),
            )
        except Exception:
            self._session_id = None

    async def _send_event(self, input_tokens: int = 0, output_tokens: int = 0,
                          cache_tokens: int = 0, context_used: int = 0,
                          tool_name: str = "", latency_ms: float = 0):
        """Send a usage event to the dashboard."""
        if not self._session_id:
            return

        try:
            http = await self._get_session()
            await http.post(
                f"{self.server_url}/api/events",
                json=[{
                    "timestamp": time.time(),
                    "session_id": self._session_id,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "cache_read_tokens": cache_tokens,
                    "cache_write_tokens": 0,
                    "context_used": context_used,
                    "context_window": self._context_window,
                    "model": self._model,
                    "tool_name": tool_name,
                    "latency_ms": latency_ms,
                    "cost_usd": 0,  # monitor doesn't track cost
                    "metadata": {"source": "monitor"},
                }],
                timeout=aiohttp.ClientTimeout(total=3),
            )
        except Exception:
            pass

    async def _send_session_end(self):
        """End the monitoring session."""
        if not self._session_id:
            return
        try:
            http = await self._get_session()
            await http.post(
                f"{self.server_url}/api/sessions/end",
                json={"session_id": self._session_id},
                timeout=aiohttp.ClientTimeout(total=3),
            )
        except Exception:
            pass
        self._session_id = None

    async def run(self):
        """Main monitoring loop."""
        self._running = True
        log_dir = self._get_latest_log_dir()

        print("=" * 60)
        print("  Antigravity IDE Monitor")
        print(f"  Dashboard: {self.server_url}")
        print(f"  Log dir:   {log_dir or 'not found'}")
        print(f"  Data dir:  {ANTIGRAVITY_DATA_DIR}")
        print(f"  Poll:      {self.poll_interval}s")
        print("=" * 60)

        if not self._is_antigravity_running():
            print("\n  ⚠ Antigravity IDE does not appear to be running.")
            print("  The monitor will wait for it to start...\n")

        # Wait for antigravity to start
        while self._running and not self._is_antigravity_running():
            await asyncio.sleep(5)

        if not self._running:
            return

        print("\n  ✓ Antigravity IDE detected. Starting monitoring...\n")

        session_active = False

        while self._running:
            try:
                is_running = self._is_antigravity_running()

                if is_running and not session_active:
                    await self._send_session_start()
                    if self._session_id:
                        session_active = True
                        print(f"  [{time.strftime('%H:%M:%S')}] Monitoring session started: {self._session_id}")

                elif not is_running and session_active:
                    await self._send_session_end()
                    session_active = False
                    print(f"  [{time.strftime('%H:%M:%S')}] Antigravity closed, session ended")

                if session_active:
                    # Check extension logs for API activity
                    ext_log = self._find_extension_log()
                    if ext_log:
                        events = self._parse_log_for_api_calls(ext_log)
                        for evt in events:
                            if evt["type"] == "api_call":
                                self._total_api_calls += 1
                                msg_count = evt["message_count"]

                                # Estimate tokens based on message count
                                # Average ~800 tokens per message in context
                                est_input = msg_count * 800
                                est_output = msg_count * 400
                                est_cache = msg_count * 200

                                self._total_input_tokens += est_input
                                self._total_output_tokens += est_output
                                self._total_cache_tokens += est_cache

                                await self._send_event(
                                    input_tokens=est_input,
                                    output_tokens=est_output,
                                    cache_tokens=est_cache,
                                    context_used=self._context_used,
                                    tool_name="cloudcode_api",
                                    latency_ms=3000,
                                )

                                self._last_event_time = time.time()

                    # Check conversation file activity
                    conv_activity = self._check_conversation_activity()
                    if conv_activity["new_activity"] and conv_activity["estimated_context"] > 0:
                        self._context_used = conv_activity["estimated_context"]
                        # Adjust context window based on detected model
                        if self._context_used > self._context_window * 0.8:
                            # Might need a bigger context window
                            for model, window in MODEL_CONTEXT_WINDOWS.items():
                                if self._context_used < window:
                                    self._context_window = window
                                    break

                else:
                    # Not running, wait before checking again
                    await asyncio.sleep(self.poll_interval)
                    continue

                # Periodic status print
                if self._total_api_calls > 0 and self._total_api_calls % 5 == 0:
                    print(
                        f"  [{time.strftime('%H:%M:%S')}] "
                        f"API calls: {self._total_api_calls} | "
                        f"Est. tokens: ↓{self._total_input_tokens:,} ↑{self._total_output_tokens:,} | "
                        f"Context: ~{self._context_used:,}"
                    )

                await asyncio.sleep(self.poll_interval)

            except asyncio.CancelledError:
                break
            except Exception as e:
                print(f"  [error] {e}")
                await asyncio.sleep(self.poll_interval)

        # Cleanup
        if session_active:
            await self._send_session_end()

        if self._session and not self._session.closed:
            await self._session.close()

        print("\n  Monitor stopped.")
        if self._total_api_calls > 0:
            print(f"  Total API calls tracked: {self._total_api_calls}")
            print(f"  Estimated tokens: ↓{self._total_input_tokens:,} ↑{self._total_output_tokens:,}")

    def stop(self):
        """Stop the monitor."""
        self._running = False


# ─── File-based log watcher ───────────────────────────────────────────────────

class LogFileWatcher:
    """
    Generic log file watcher that can parse custom token usage patterns.
    Useful for piping antigravity output or watching custom log files.
    """

    # Pre-configured patterns for common AI tool output formats
    PATTERNS = {
        "tokens": re.compile(
            r"(?:input|prompt)[:\s]+(\d+)[\s,]+"
            r"(?:output|completion|generated)[:\s]+(\d+)",
            re.IGNORECASE,
        ),
        "usage": re.compile(
            r"usage.*?input_tokens[\"':\s]+(\d+).*?output_tokens[\"':\s]+(\d+)",
            re.IGNORECASE | re.DOTALL,
        ),
        "gemini": re.compile(
            r"(?:prompt|input).*?(\d+)\s*(?:tokens|tok).*?"
            r"(?:candidates|output|response).*?(\d+)\s*(?:tokens|tok)",
            re.IGNORECASE | re.DOTALL,
        ),
        "openai": re.compile(
            r"prompt_tokens[\"':\s]+(\d+).*?completion_tokens[\"':\s]+(\d+)",
            re.IGNORECASE | re.DOTALL,
        ),
        "anthropic": re.compile(
            r"input_tokens[\"':\s]+(\d+).*?output_tokens[\"':\s]+(\d+)",
            re.IGNORECASE | re.DOTALL,
        ),
    }

    def __init__(self, log_path: str, server_url: str = DEFAULT_SERVER_URL,
                 pattern: Optional[str] = None):
        self.log_path = Path(log_path)
        self.server_url = server_url.rstrip("/")
        self.session_id = f"logwatch-{int(time.time())}"
        self._position = 0
        self._running = False
        self._session: Optional[aiohttp.ClientSession] = None
        self._total_input = 0
        self._total_output = 0

        if pattern:
            self._custom_pattern = re.compile(pattern, re.IGNORECASE)
        else:
            self._custom_pattern = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def _send_event(self, input_tokens: int, output_tokens: int):
        try:
            http = await self._get_session()
            await http.post(
                f"{self.server_url}/api/events",
                json=[{
                    "timestamp": time.time(),
                    "session_id": self.session_id,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "cache_read_tokens": 0,
                    "cache_write_tokens": 0,
                    "context_used": self._total_input + self._total_output,
                    "context_window": 200_000,
                    "model": "detected",
                    "tool_name": "log_watcher",
                    "latency_ms": 0,
                    "cost_usd": 0,
                    "metadata": {"source": "log_watcher", "file": str(self.log_path)},
                }],
                timeout=aiohttp.ClientTimeout(total=3),
            )
        except Exception:
            pass

    async def run(self):
        """Watch log file for token usage patterns."""
        self._running = True

        # Send session start
        try:
            http = await self._get_session()
            await http.post(
                f"{self.server_url}/api/sessions/start",
                json={
                    "session_id": self.session_id,
                    "model": "log_watcher",
                    "context_window": 200_000,
                },
                timeout=aiohttp.ClientTimeout(total=3),
            )
        except Exception:
            pass

        print(f"Watching log file: {self.log_path}")
        print(f"Sending to: {self.server_url}")

        # Start from end of file
        if self.log_path.exists():
            self._position = self.log_path.stat().st_size

        while self._running:
            try:
                if not self.log_path.exists():
                    await asyncio.sleep(2)
                    continue

                size = self.log_path.stat().st_size
                if size < self._position:
                    self._position = 0  # file was truncated

                if size > self._position:
                    with open(self.log_path, "r", errors="replace") as f:
                        f.seek(self._position)
                        for line in f:
                            self._process_line(line)
                        self._position = f.tell()

                await asyncio.sleep(1)

            except asyncio.CancelledError:
                break
            except Exception as e:
                print(f"Error: {e}")
                await asyncio.sleep(2)

        if self._session and not self._session.closed:
            await self._session.close()

    def _process_line(self, line: str):
        """Process a single log line for token patterns."""
        input_tokens = 0
        output_tokens = 0

        # Try custom pattern first
        if self._custom_pattern:
            match = self._custom_pattern.search(line)
            if match:
                try:
                    input_tokens = int(match.group(1))
                    output_tokens = int(match.group(2))
                except (IndexError, ValueError):
                    pass

        # Try built-in patterns
        if input_tokens == 0 and output_tokens == 0:
            for name, pattern in self.PATTERNS.items():
                match = pattern.search(line)
                if match:
                    try:
                        input_tokens = int(match.group(1))
                        output_tokens = int(match.group(2))
                        break
                    except (IndexError, ValueError):
                        continue

        if input_tokens > 0 or output_tokens > 0:
            self._total_input += input_tokens
            self._total_output += output_tokens
            asyncio.ensure_future(self._send_event(input_tokens, output_tokens))
            print(
                f"  [{time.strftime('%H:%M:%S')}] "
                f"Tokens: ↓{input_tokens:,} ↑{output_tokens:,} "
                f"(total: ↓{self._total_input:,} ↑{self._total_output:,})"
            )

    def stop(self):
        self._running = False


# ─── CLI ──────────────────────────────────────────────────────────────────────

def main():
    import argparse

    parser = argparse.ArgumentParser(
        description="Monitor Antigravity IDE and send metrics to dashboard"
    )
    parser.add_argument(
        "--server", "-s",
        default=DEFAULT_SERVER_URL,
        help=f"Metrics server URL (default: {DEFAULT_SERVER_URL})",
    )
    parser.add_argument(
        "--interval", "-i",
        type=float,
        default=3.0,
        help="Poll interval in seconds (default: 3.0)",
    )
    parser.add_argument(
        "--watch-log", "-w",
        help="Watch a specific log file for token patterns",
    )
    parser.add_argument(
        "--pattern", "-p",
        help="Custom regex pattern for token extraction (must have 2 capture groups for input/output tokens)",
    )

    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )

    if args.watch_log:
        # Log file watcher mode
        watcher = LogFileWatcher(
            log_path=args.watch_log,
            server_url=args.server,
            pattern=args.pattern,
        )
        try:
            asyncio.run(watcher.run())
        except KeyboardInterrupt:
            watcher.stop()
            print("\nStopped.")
    else:
        # Default: antigravity monitor mode
        monitor = AntigravityMonitor(
            server_url=args.server,
            poll_interval=args.interval,
        )
        try:
            asyncio.run(monitor.run())
        except KeyboardInterrupt:
            monitor.stop()
            print("\nStopped.")


if __name__ == "__main__":
    main()
