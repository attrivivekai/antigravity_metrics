# Antigravity Metrics Tool - Usage & Debugging Guide

This tool allows you to track context size, token usage, and other useful metrics for the Antigravity IDE. It consists of a **Metrics Server** (with a dashboard) and a **Monitor** that watches Antigravity logs and activity.

## 🚀 Quick Start

### 1. Environment Setup
The project uses a Python virtual environment to avoid system-wide package conflicts.

```bash
# Navigate to the project directory
cd /home/vivek/antigravity-metrics

# Create and activate virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install the project in editable mode
pip install -e .
```

### 2. Run the Metrics Server
The server hosts the dashboard and collects metrics.

```bash
# In one terminal:
source .venv/bin/activate
antigravity-metrics
# Or: python3 -m antigravity_metrics.server
```
*The dashboard will be available at http://127.0.0.1:8477*

### 3. Run the Monitor
The monitor tracks Antigravity's activity and sends it to the server.

```bash
# In another terminal:
source .venv/bin/activate
antigravity-monitor
# Or: python3 -m antigravity_metrics.monitor
```

---

## 🛠️ Components

### Antigravity Monitor (`antigravity_metrics.monitor`)
- Watches `~/.config/Antigravity/logs/` for API call traces.
- Monitors `~/.gemini/antigravity/conversations/` to estimate context window size.
- Detects when the Antigravity process is running.

### Metrics Server (`antigravity_metrics.server`)
- Provides a REST API for receiving metrics.
- Provides a WebSocket API for real-time dashboard updates.
- Serves a built-in dashboard UI.

---

## 🔍 Troubleshooting & Common Errors

### Error: `logging module does not exist`
**Cause:** A missing `import logging` statement in `monitor.py`.
**Fix:** This has been fixed in the latest code. Always ensure `import logging` is present when using the `logging` module.

### Error: `externally-managed-environment`
**Cause:** Modern Linux distributions (like yours) prevent using `pip install` globally to avoid breaking system packages (PEP 668).
**Fix:** Always use a virtual environment:
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install <package>
```

### Error: `Multiple top-level packages discovered`
**Cause:** `setuptools` getting confused by having both `antigravity_metrics` and `dashboard` in the root.
**Fix:** The `pyproject.toml` has been updated to explicitly include only `antigravity_metrics`.

### Monitor doesn't see Antigravity
- Ensure you have used Antigravity recently so that logs are generated.
- Check if `~/.config/Antigravity/logs/` exists.

---

## 📈 Dashboard Features
- **Real-time Token Usage:** Track input, output, and cache tokens.
- **Context Window Monitoring:** See how close you are to the model's limit.
- **Session History:** Review metrics from previous coding sessions.
- **Auto-Demo Mode:** If Antigravity isn't running, the server generates simulated metrics to show off the dashboard features.
