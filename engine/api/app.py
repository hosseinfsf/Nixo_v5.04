"""FastAPI v1 API with authentication and WebSocket event stream."""
from __future__ import annotations

import json
import logging
from typing import Any, Optional

from fastapi import Depends, FastAPI, HTTPException, WebSocket, WebSocketDisconnect, status
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from engine.api.status import build_status
from engine.core.clock import now_unix
from engine.core.errors import NixoError
from engine.security import AuthManager, SecretStore

log = logging.getLogger("nixo.engine.api")

security = HTTPBearer(auto_error=False)


def create_app(
    auth_manager: AuthManager,
    secret_store: SecretStore,
    event_bus=None,
    supervisor=None,
    engine: Any | None = None,
) -> FastAPI:
    app = FastAPI(title="Nixo Command Center API", version="v1")

    # Allow engine to be injected after creation for flexibility
    _engine: Any | None = engine

    def _get_engine() -> Any | None:
        return _engine

    def set_engine(eng: Any) -> None:
        nonlocal _engine
        _engine = eng

    app.state.set_engine = set_engine  # type: ignore[attr-defined]

    async def get_current_session(
        credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
    ):
        if credentials is None or credentials.scheme != "Bearer":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token"
            )
        session = auth_manager.validate_access(credentials.credentials)
        if session is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired token",
            )
        return session

    @app.get("/api/v1/health")
    async def health():
        svc_health = {}
        if supervisor is not None:
            try:
                h = supervisor.health()
                if not hasattr(h, "__await__"):
                    svc_health = h
                else:
                    svc_health = {}
            except Exception:
                svc_health = {}
        elif _engine is not None:
            try:
                svc_health = _engine.supervisor.health()
                if hasattr(svc_health, "__await__"):
                    svc_health = {}
            except Exception:
                svc_health = {}
        return {"status": "ok", "time": now_unix(), "services": svc_health}

    @app.get("/api/v1/status")
    async def api_status(session=Depends(get_current_session)):
        # Read-only, no side effects, no order_send path exposed
        return build_status(_get_engine())

    @app.get("/ui", response_class=HTMLResponse)
    async def ui_index():
        """Minimal local UI shell (read-only). Opened in a browser on localhost."""
        return HTMLResponse(
            content="""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Nixo Command Center (local, read-only)</title>
  <style>
    body { font-family: system-ui, sans-serif; max-width: 900px; margin: 2rem auto; padding: 0 1rem; background: #111; color: #eee; }
    h1 { font-size: 1.25rem; }
    .card { border: 1px solid #333; border-radius: 8px; padding: 1rem; margin: 1rem 0; background: #1a1a1a; }
    label { display: block; margin-top: 0.5rem; font-size: 0.85rem; color: #aaa; }
    input { width: 100%; padding: 0.5rem; margin-top: 0.25rem; box-sizing: border-box; background: #222; color: #eee; border: 1px solid #444; border-radius: 4px; }
    button { margin-top: 1rem; padding: 0.5rem 1rem; cursor: pointer; }
    pre { white-space: pre-wrap; word-break: break-word; background: #0a0a0a; padding: 1rem; border-radius: 6px; overflow-x: auto; }
    .muted { color: #888; font-size: 0.85rem; }
  </style>
</head>
<body>
  <h1>Nixo Command Center — Local UI (read-only)</h1>
  <p class="muted">DRY-RUN, no order_send. Use your API bearer token. Do not expose this server publicly.</p>
  <div class="card">
    <label for="token">Bearer token</label>
    <input id="token" type="password" placeholder="Paste access token" autocomplete="off" />
    <label for="api">API base (default: http://127.0.0.1:8000)</label>
    <input id="api" type="text" value="http://127.0.0.1:8000" />
    <button id="btn">Load status</button>
  </div>
  <div class="card">
    <h2 style="font-size:1rem;">Status</h2>
    <pre id="out">{ "hint": "Click Load status after entering token." }</pre>
  </div>
  <script>
    document.getElementById('btn').addEventListener('click', async () => {
      const token = document.getElementById('token').value.trim();
      const base = document.getElementById('api').value.trim().replace(/\\/$/, '');
      const out = document.getElementById('out');
      if (!token) { out.textContent = JSON.stringify({ error: "token required" }, null, 2); return; }
      try {
        const res = await fetch(base + '/api/v1/status', {
          headers: { 'Authorization': 'Bearer ' + token }
        });
        const text = await res.text();
        let body;
        try { body = JSON.parse(text); } catch { body = { raw: text }; }
        out.textContent = JSON.stringify({ status: res.status, body }, null, 2);
      } catch (e) {
        out.textContent = JSON.stringify({ error: String(e) }, null, 2);
      }
    });
  </script>
</body>
</html>"""
        )

    @app.websocket("/api/v1/stream")
    async def stream(websocket: WebSocket):
        await websocket.accept()
        try:
            while True:
                data = await websocket.receive_text()
                try:
                    msg = json.loads(data)
                    if msg.get("type") == "ping":
                        await websocket.send_json({"type": "pong", "time": now_unix()})
                except json.JSONDecodeError:
                    await websocket.send_json({"type": "error", "message": "invalid json"})
        except WebSocketDisconnect:
            pass

    @app.exception_handler(NixoError)
    async def nixo_error_handler(request, exc: NixoError):
        return HTTPException(status_code=400, detail=exc.to_dict())

    return app
