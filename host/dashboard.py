"""Live monitoring dashboard for VaaniCore (optional - requires fastapi/uvicorn)."""
from __future__ import annotations
import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Optional
from collections import deque
from pathlib import Path

# Optional dependencies - dashboard is optional
try:
    from fastapi import FastAPI, WebSocket, WebSocketDisconnect
    from fastapi.staticfiles import StaticFiles
    from fastapi.responses import HTMLResponse, FileResponse
    from fastapi.middleware.cors import CORSMiddleware
    import uvicorn
    FASTAPI_AVAILABLE = True
except ImportError:
    FASTAPI_AVAILABLE = False
    FastAPI = None
    WebSocket = None
    WebSocketDisconnect = None
    StaticFiles = None
    HTMLResponse = None
    FileResponse = None
    CORSMiddleware = None
    uvicorn = None

import logging

logger = logging.getLogger(__name__)


@dataclass
class TelemetryPoint:
    """Single telemetry data point."""
    timestamp: float
    source: str  # "device" or "host"
    metric: str
    value: float
    unit: str = ""


class ConnectionManager:
    """Manages WebSocket connections."""
    
    def __init__(self):
        self.active_connections: list = []
    
    async def connect(self, websocket):
        await websocket.accept()
        self.active_connections.append(websocket)
        logger.info("Client connected. Total: %d", len(self.active_connections))
    
    def disconnect(self, websocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
        logger.info("Client disconnected. Total: %d", len(self.active_connections))
    
    async def broadcast(self, message: dict):
        """Broadcast message to all connected clients."""
        disconnected = []
        for connection in self.active_connections:
            try:
                await connection.send_json(message)
            except Exception:
                disconnected.append(connection)
        
        for conn in disconnected:
            if conn in self.active_connections:
                self.active_connections.remove(conn)


class TelemetryCollector:
    """Collects and aggregates telemetry from device and host."""
    
    def __init__(self, max_history: int = 1000):
        self.max_history = max_history
        self.device_metrics: deque = deque(maxlen=max_history)
        self.host_metrics: deque = deque(maxlen=max_history)
        self.event_log: deque = deque(maxlen=500)
    
    def add_device_metric(self, metric: str, value: float, unit: str = ""):
        self.device_metrics.append({
            "timestamp": time.time(), "source": "device", 
            "metric": metric, "value": value, "unit": unit
        })
    
    def add_host_metric(self, metric: str, value: float, unit: str = ""):
        self.host_metrics.append({
            "timestamp": time.time(), "source": "host", 
            "metric": metric, "value": value, "unit": unit
        })
    
    def log_event(self, event: dict):
        self.event_log.append({
            "timestamp": time.time(),
            **event
        })
    
    def get_recent_metrics(self, source: str = "device", limit: int = 100):
        metrics = self.device_metrics if source == "device" else self.host_metrics
        return [
            {"timestamp": m["timestamp"], "metric": m["metric"], "value": m["value"], "unit": m["unit"]}
            for m in list(metrics)[-limit:]
        ]
    
    def get_events(self, limit: int = 50):
        return list(self.event_log)[-limit:]


if FASTAPI_AVAILABLE:
    from fastapi import FastAPI, WebSocket, WebSocketDisconnect
    from fastapi.staticfiles import StaticFiles
    from fastapi.responses import HTMLResponse, FileResponse
    from fastapi.middleware.cors import CORSMiddleware
    import uvicorn

    app = FastAPI(title="VaaniCore Dashboard", version="1.0.0")

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    static_dir = Path(__file__).parent / "dashboard_static"
    if static_dir.exists():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    manager = ConnectionManager()
    telemetry = TelemetryCollector(max_history=1000)

    DASHBOARD_HTML = """
    <!DOCTYPE html>
    <html>
    <head>
        <title>VaaniCore Dashboard</title>
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <style>
            body { font-family: system-ui, sans-serif; margin: 0; padding: 20px; background: #1a1a2e; color: #eee; }
            .container { max-width: 1200px; margin: 0 auto; }
            h1 { color: #00d9ff; }
            .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 20px; }
            .card { background: #16213e; border-radius: 8px; padding: 20px; border: 1px solid #0f3460; }
            .card h3 { margin-top: 0; color: #00d9ff; border-bottom: 1px solid #0f3460; padding-bottom: 10px; }
            .metric { display: flex; justify-content: space-between; padding: 8px 0; border-bottom: 1px solid #0f3460; }
            .metric:last-child { border-bottom: none; }
            .metric-label { color: #aaa; }
            .metric-value { font-weight: bold; color: #00d9ff; }
            .status-ok { color: #00ff88; }
            .status-warn { color: #ffaa00; }
            .status-error { color: #ff4444; }
            .log-entry { font-family: monospace; font-size: 12px; padding: 4px 0; border-bottom: 1px solid #0f3460; }
            .log-device { color: #00d9ff; }
            .log-host { color: #00ff88; }
            .log-error { color: #ff4444; }
        </style>
    </head>
    <body>
        <div class="container">
            <h1>VaaniCore Dashboard</h1>
            <div class="grid">
                <div class="card">
                    <h3>Device Status</h3>
                    <div class="metric"><span class="metric-label">Connection</span><span class="metric-value status-ok" id="device-connection">Disconnected</span></div>
                    <div class="metric"><span class="metric-label">Audio Level</span><span class="metric-value" id="audio-level">0 dB</span></div>
                    <div class="metric"><span class="metric-label">Inference Latency</span><span class="metric-value" id="inference-latency">0 ms</span></div>
                    <div class="metric"><span class="metric-label">Queue Depth</span><span class="metric-value" id="queue-depth">0</span></div>
                </div>
                <div class="card">
                    <h3>Host Status</h3>
                    <div class="metric"><span class="metric-label">CPU Usage</span><span class="metric-value" id="cpu-usage">0%</span></div>
                    <div class="metric"><span class="metric-label">Memory</span><span class="metric-value" id="mem-usage">0 MB</span></div>
                    <div class="metric"><span class="metric-label">LLM Latency</span><span class="metric-value" id="llm-latency">0 ms</span></div>
                    <div class="metric"><span class="metric-label">Active Tasks</span><span class="metric-value" id="active-tasks">0</span></div>
                </div>
                <div class="card">
                    <h3>Protocol</h3>
                    <div class="metric"><span class="metric-label">Frames Sent</span><span class="metric-value" id="frames-sent">0</span></div>
                    <div class="metric"><span class="metric-label">Frames Received</span><span class="metric-value" id="frames-recv">0</span></div>
                    <div class="metric"><span class="metric-label">CRC Errors</span><span class="metric-value" id="crc-errors">0</span></div>
                    <div class="metric"><span class="metric-label">Retries</span><span class="metric-value" id="retries">0</span></div>
                </div>
                <div class="card">
                    <h3>Recent Events</h3>
                    <div id="event-log"></div>
                </div>
            </div>
        </div>
    <script>
        const ws = new WebSocket(`ws://${location.host}/ws`);
        ws.onmessage = (event) => {
            const data = JSON.parse(event.data);
            updateDashboard(data);
        };
        
        function updateDashboard(data) {
            if (data.type === 'metrics') {
                updateMetrics(data.payload);
            } else if (data.type === 'event') {
                addEvent(data.payload);
            } else if (data.type === 'status') {
                document.getElementById('device-connection').textContent = data.payload.connected ? 'Connected' : 'Disconnected';
                document.getElementById('device-connection').className = data.payload.connected ? 'metric-value status-ok' : 'metric-value status-error';
            }
        }
        
        function updateMetrics(payload) {
            if (payload.device) {
                Object.entries(payload.device).forEach(([key, value]) => {
                    const el = document.getElementById(key.replace(/_/g, '-'));
                    if (el) el.textContent = value;
                }
            }
            if (payload.host) {
                Object.entries(payload.host).forEach(([key, value]) => {
                    const el = document.getElementById(key.replace(/_/g, '-'));
                    if (el) el.textContent = value;
                }
            }
        }
        
        function addEvent(event) {
            const log = document.getElementById('event-log');
            const entry = document.createElement('div');
            entry.className = 'log-entry log-' + (event.source || 'host');
            entry.textContent = `[${new Date(event.timestamp * 1000).toLocaleTimeString()}] ${event.source}: ${event.action} - ${event.summary || JSON.stringify(event.result || {})}`;
            log.insertBefore(entry, log.firstChild);
            if (log.children.length > 50) log.removeChild(log.lastChild);
        }
        
        ws.onclose = () => setTimeout(() => location.reload(), 5000);
    </script>
</body>
</html>
    """

    app = FastAPI(title="VaaniCore Dashboard", version="1.0.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    static_dir = Path(__file__).parent / "dashboard_static"
    if static_dir.exists():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    manager = ConnectionManager()
    telemetry = TelemetryCollector(max_history=1000)

    @app.get("/", response_class=HTMLResponse)
    async def dashboard():
        return HTMLResponse(DASHBOARD_HTML)

    @app.get("/api/health")
    async def health_check():
        import shutil
        from host.host_agent import discover_port
        return {
            "status": "healthy",
            "ngspice_available": shutil.which("ngspice") is not None,
            "projects": ["amplifier", "filter", "regulator"],
            "serial_port": discover_port()
        }

    @app.get("/api/metrics")
    async def get_metrics():
        return {
            "device": {
                m["metric"]: {"value": m["value"], "unit": m["unit"], "timestamp": m["timestamp"]}
                for m in telemetry.device_metrics
            },
            "host": {
                m["metric"]: {"value": m["value"], "unit": m["unit"], "timestamp": m["timestamp"]}
                for m in telemetry.host_metrics
            }
        }

    @app.get("/api/events")
    async def get_events(limit: int = 50):
        return {"events": telemetry.get_events(limit)}

    @app.get("/api/tasks")
    async def get_tasks():
        from host.memory import get_global_memory
        tasks = get_global_memory().get_incomplete_tasks()
        return {"tasks": [t for t in tasks]}

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket):
        await manager.connect(websocket)
        try:
            await websocket.send_json({
                "type": "status",
                "payload": {"connected": True}
            })
            await websocket.send_json({
                "type": "metrics",
                "payload": {
                    "device": {
                        m["metric"]: {"value": m["value"], "unit": m["unit"], "timestamp": m["timestamp"]}
                        for m in telemetry.device_metrics
                    },
                    "host": {
                        m["metric"]: {"value": m["value"], "unit": m["unit"], "timestamp": m["timestamp"]}
                        for m in telemetry.host_metrics
                    }
                }
            })
            
            while True:
                data = await websocket.receive_text()
        except Exception:
            manager.disconnect(websocket)

    async def broadcast_metrics():
        while True:
            await asyncio.sleep(2)
            if manager.active_connections:
                await manager.broadcast({
                    "type": "metrics",
                    "payload": {
                        "device": {
                            m["metric"]: {"value": m["value"], "unit": m["unit"], "timestamp": m["timestamp"]}
                            for m in telemetry.device_metrics
                        },
                        "host": {
                            m["metric"]: {"value": m["value"], "unit": m["unit"], "timestamp": m["timestamp"]}
                            for m in telemetry.host_metrics
                        }
                    }
                })

    @app.on_event("startup")
    async def startup_event():
        asyncio.create_task(broadcast_metrics())
        logger.info("Dashboard started")

    def run_dashboard(host: str = "0.0.0.0", port: int = 8080):
        uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    if FASTAPI_AVAILABLE:
        uvicorn.run("host.dashboard:app", host="0.0.0.0", port=8080, log_level="info")
    else:
        print("FastAPI not available. Install with: pip install fastapi uvicorn")
        print("Dashboard unavailable. Core VaaniCore functionality remains available.")