"""FastAPI v1 API with authentication and WebSocket event stream."""
from __future__ import annotations

import json
import logging
from typing import Any, Optional

from fastapi import Depends, FastAPI, HTTPException, WebSocket, WebSocketDisconnect, status
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from engine.ai import generate_suggestion, get_ai_status
from engine.api.status import build_status
from engine.core.clock import now_unix
from engine.core.errors import NixoError
from engine.diagnostics import collect_diagnostics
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
        payload = {"status": "ok", "time": now_unix(), "services": svc_health}
        # Non-sensitive execution summary (no credentials, no tokens)
        if _engine is not None:
            try:
                payload["mode"] = _engine.config.get("engine.mode")
                payload["effective_mode"] = getattr(_engine, "execution_mode", None)
                payload["mt5_enabled"] = bool(_engine.config.get("mt5.enabled"))
                payload["signal_processing"] = bool(
                    _engine.config.get("engine.signal_processing_enabled")
                )
                adapter = getattr(_engine, "adapter", None)
                payload["order_send_enabled"] = bool(
                    getattr(adapter, "order_send_enabled", False)
                )
                provider = getattr(_engine, "telegram_provider", None)
                payload["telegram_configured"] = bool(
                    getattr(provider, "configured", False)
                )
                startup = getattr(_engine, "startup", {}) or {}
                payload["startup_blocked"] = startup.get("blocked")
            except Exception:
                pass
        return payload

    @app.get("/api/v1/status")
    async def api_status(session=Depends(get_current_session)):
        # Read-only, no side effects, no order_send path exposed
        return build_status(_get_engine())

    @app.get("/api/v1/diagnostics")
    async def api_diagnostics(recent_limit: int = 20, session=Depends(get_current_session)):
        # Read-only, redacted diagnostics snapshot. No order_send, no trading actions.
        recent_limit = max(1, min(int(recent_limit), 100))
        eng = _get_engine()
        db_path = None
        if eng is not None:
            try:
                db_path = getattr(eng, "db_path", None)
            except Exception:
                db_path = None
        return collect_diagnostics(engine=eng, db_path=db_path, recent_limit=recent_limit)

    @app.get("/api/v1/ai/status")
    async def api_ai_status(session=Depends(get_current_session)):
        # Read-only AI Center status (suggest-only, disabled by default, no network/trading).
        return get_ai_status(_get_engine())

    @app.post("/api/v1/ai/suggest")
    async def api_ai_suggest(payload: Optional[dict] = None, session=Depends(get_current_session)):
        # Suggest-only scaffold: local deterministic suggestion, no network/LLM/MT5/Telethon, no trading.
        p = payload or {}
        task = str(p.get("task") or "general")[:200]
        context = p.get("context") if isinstance(p.get("context"), dict) else {}
        # Never accept/execute actions; ignore any action/order fields.
        return generate_suggestion(task=task, context=context, engine=_get_engine())

    @app.get("/api/v1/ai/calls")
    async def api_ai_calls(limit: int = 50, offset: int = 0, session=Depends(get_current_session)):
        repos = _require_engine_repos()
        limit = max(1, min(int(limit), 200))
        offset = max(0, int(offset))
        items = repos.list_ai_calls(limit=limit, offset=offset) if hasattr(repos, "list_ai_calls") else []
        for item in items:
            val = item.get("output_json")
            if isinstance(val, str):
                try:
                    item["output_json"] = json.loads(val)
                except Exception:
                    pass
        return {"items": items, "count": len(items), "limit": limit, "offset": offset}

    def _require_engine_repos():
        eng = _get_engine()
        if eng is None or not hasattr(eng, "repos"):
            raise HTTPException(status_code=503, detail="Engine data store not available")
        return eng.repos

    @app.get("/api/v1/sources")
    async def api_sources(session=Depends(get_current_session)):
        repos = _require_engine_repos()
        items = repos.list_sources()
        # Normalize JSON/text fields for UI convenience
        for item in items:
            for key in ("allowed_symbols", "config_json"):
                val = item.get(key)
                if isinstance(val, str):
                    try:
                        item[key] = json.loads(val)
                    except Exception:
                        pass
        return {"items": items, "count": len(items)}

    @app.get("/api/v1/signals")
    async def api_signals(
        status: Optional[str] = None, limit: int = 100, offset: int = 0, session=Depends(get_current_session)
    ):
        repos = _require_engine_repos()
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        items = repos.list_signals(status=status, limit=limit, offset=offset)
        for item in items:
            val = item.get("filled_fields")
            if isinstance(val, str):
                try:
                    item["filled_fields"] = json.loads(val)
                except Exception:
                    pass
        return {"items": items, "count": len(items), "limit": limit, "offset": offset}

    @app.get("/api/v1/signal-decisions")
    async def api_signal_decisions(
        decision: Optional[str] = None, limit: int = 100, offset: int = 0, session=Depends(get_current_session)
    ):
        repos = _require_engine_repos()
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        items = repos.list_signal_decisions(decision=decision, limit=limit, offset=offset)
        for item in items:
            for key in ("filled_fields", "signal_json"):
                val = item.get(key)
                if isinstance(val, str):
                    try:
                        item[key] = json.loads(val)
                    except Exception:
                        pass
        return {"items": items, "count": len(items), "limit": limit, "offset": offset}

    @app.get("/api/v1/roulette")
    async def api_roulette(session=Depends(get_current_session)):
        # Read-only snapshot: per-source states from DB plus config/trigger hints if engine exposes them.
        eng = _get_engine()
        repos = _require_engine_repos()
        states = repos.list_roulette_states()
        trigger = None
        config = None
        if eng is not None:
            rm = getattr(eng, "roulette_manager", None)
            if rm is not None:
                try:
                    config = getattr(rm, "config", None)
                    if config is not None and hasattr(config, "__dict__"):
                        config = dict(config.__dict__)
                    trig = getattr(rm, "account_trigger", None)
                    if trig is not None and hasattr(trig, "__dict__"):
                        trigger = dict(trig.__dict__)
                except Exception:
                    pass
            if config is None and hasattr(eng, "config"):
                try:
                    cfg = eng.config
                    config = {
                        "mode": cfg.get("engine.mode"),
                        "base_risk_pct": cfg.get("trading.base_risk_pct"),
                    }
                except Exception:
                    config = None
        if config is None and hasattr(eng, "roulette_manager") and getattr(eng, "roulette_manager") is None:
            config = None
        return {
            "config": config,
            "account_trigger": trigger,
            "states": {"items": states, "count": len(states)},
            "read_only": True,
            "order_send": False,
        }

    @app.get("/api/v1/roulette-states")
    async def api_roulette_states(session=Depends(get_current_session)):
        repos = _require_engine_repos()
        items = repos.list_roulette_states()
        return {"items": items, "count": len(items)}

    @app.get("/api/v1/limits")
    async def api_limits(session=Depends(get_current_session)):
        # Read-only snapshot of limits config/health; no trading side effects.
        eng = _get_engine()
        payload = {"read_only": True, "order_send": False, "available": False}
        if eng is not None:
            lm = getattr(eng, "limit_manager", None)
            if lm is not None:
                try:
                    payload["available"] = True
                    cfg = getattr(lm, "config", None)
                    payload["config"] = dict(cfg.__dict__) if cfg is not None and hasattr(cfg, "__dict__") else None
                    payload["health"] = lm.health() if hasattr(lm, "health") else None
                except Exception:
                    payload["available"] = False
            if hasattr(eng, "config"):
                try:
                    cfg = eng.config
                    payload.setdefault("settings", {})
                    payload["settings"] = {
                        "max_open_positions": cfg.get("trading.max_open_positions"),
                        "max_open_risk_pct": cfg.get("trading.max_open_risk_pct"),
                        "max_daily_loss_pct": cfg.get("trading.max_daily_loss_pct"),
                    }
                except Exception:
                    pass
        return payload

    @app.get("/api/v1/orders")
    async def api_orders(
        signal_id: Optional[str] = None, limit: int = 100, offset: int = 0, session=Depends(get_current_session)
    ):
        repos = _require_engine_repos()
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        items = repos.list_orders(signal_id=signal_id, limit=limit, offset=offset)
        return {"items": items, "count": len(items), "limit": limit, "offset": offset}

    @app.get("/api/v1/order-sets")
    async def api_order_sets(
        status: Optional[str] = None, limit: int = 100, offset: int = 0, session=Depends(get_current_session)
    ):
        repos = _require_engine_repos()
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        items = repos.list_order_sets(status=status, limit=limit, offset=offset)
        return {"items": items, "count": len(items), "limit": limit, "offset": offset}

    @app.get("/api/v1/order-sets/{order_set_id}/sub-orders")
    async def api_order_set_sub_orders(order_set_id: str, session=Depends(get_current_session)):
        repos = _require_engine_repos()
        items = repos.list_sub_orders_by_set(order_set_id)
        return {"items": items, "count": len(items), "order_set_id": order_set_id}

    @app.get("/api/v1/positions")
    async def api_positions(limit: int = 100, offset: int = 0, session=Depends(get_current_session)):
        repos = _require_engine_repos()
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        items = repos.list_positions_ref(limit=limit, offset=offset)
        return {"items": items, "count": len(items), "limit": limit, "offset": offset}

    @app.get("/api/v1/audit-log")
    async def api_audit_log(
        limit: int = 100,
        offset: int = 0,
        action: Optional[str] = None,
        actor_id: Optional[str] = None,
        session=Depends(get_current_session),
    ):
        repos = _require_engine_repos()
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        items = repos.list_audit_log(limit=limit, offset=offset, action=action, actor_id=actor_id)
        for item in items:
            val = item.get("details_json")
            if isinstance(val, str):
                try:
                    item["details_json"] = json.loads(val)
                except Exception:
                    pass
        return {"items": items, "count": len(items), "limit": limit, "offset": offset, "action": action, "actor_id": actor_id}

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
    body { font-family: system-ui, sans-serif; max-width: 1100px; margin: 1.5rem auto; padding: 0 1rem; background: #111; color: #eee; }
    h1 { font-size: 1.2rem; margin-bottom: 0.25rem; }
    .card { border: 1px solid #333; border-radius: 8px; padding: 1rem; margin: 0.75rem 0; background: #1a1a1a; }
    label { display: block; margin-top: 0.5rem; font-size: 0.85rem; color: #aaa; }
    input { width: 100%; padding: 0.5rem; margin-top: 0.25rem; box-sizing: border-box; background: #222; color: #eee; border: 1px solid #444; border-radius: 4px; }
    button { margin: 0.25rem 0.25rem 0 0; padding: 0.45rem 0.8rem; cursor: pointer; background:#2a2a2a; color:#eee; border:1px solid #444; border-radius:4px; }
    button:hover { background:#333; }
    pre { white-space: pre-wrap; word-break: break-word; background: #0a0a0a; padding: 1rem; border-radius: 6px; overflow-x: auto; max-height: 60vh; }
    .muted { color: #888; font-size: 0.85rem; }
    .row { display:flex; flex-wrap:wrap; gap:0.25rem; margin-top:0.5rem; }
    table { width:100%; border-collapse: collapse; margin-top:0.5rem; font-size:0.85rem; }
    th, td { border:1px solid #333; padding:0.35rem 0.45rem; text-align:left; vertical-align:top; }
    th { background:#222; position:sticky; top:0; }
    .table-wrap { max-height: 40vh; overflow:auto; border:1px solid #333; border-radius:6px; margin-bottom:0.5rem; }
  </style>
</head>
<body>
  <h1>Nixo Command Center — Local UI (read-only)</h1>
  <p class="muted">DRY-RUN, no order_send, no trading controls. Use your API bearer token. Bind localhost only; do not expose publicly.</p>
  <div class="card">
    <label for="token">Bearer token</label>
    <input id="token" type="password" placeholder="Paste access token" autocomplete="off" />
    <label for="api">API base</label>
    <input id="api" type="text" value="http://127.0.0.1:8000" />
    <label for="qstatus">Filter status/decision (optional)</label>
    <input id="qstatus" type="text" placeholder="e.g. received, accept, reject, pending" />
    <label for="qaction">Audit action filter (optional)</label>
    <input id="qaction" type="text" placeholder="e.g. test_action" />
    <label for="qactor">Audit actor filter (optional)</label>
    <input id="qactor" type="text" placeholder="e.g. owner" />
    <label for="qlimit">Limit</label>
    <input id="qlimit" type="number" value="50" min="1" max="500" />
    <label for="qoffset">Offset</label>
    <input id="qoffset" type="number" value="0" min="0" />
    <div class="row">
      <button data-path="/api/v1/status">Status</button>
      <button data-path="/api/v1/sources">Sources</button>
      <button data-path="/api/v1/signals">Signals</button>
      <button data-path="/api/v1/signal-decisions">Decisions</button>
      <button data-path="/api/v1/orders">Orders</button>
      <button data-path="/api/v1/order-sets">Order sets</button>
      <button data-path="/api/v1/positions">Positions (ref)</button>
      <button data-path="/api/v1/roulette">Roulette</button>
      <button data-path="/api/v1/roulette-states">Roulette states</button>
      <button data-path="/api/v1/limits">Limits</button>
      <button data-path="/api/v1/audit-log">Audit log</button>
      <button data-path="/api/v1/health" data-public="1">Health (public)</button>
    </div>
  </div>
  <div class="card">
    <h2 style="font-size:1rem; margin:0 0 0.5rem 0;">Response <span id="path" class="muted"></span></h2>
    <div id="tableWrap" class="table-wrap" style="display:none;"></div>
    <pre id="out">{ "hint": "Select a view. Token required except Health." }</pre>
  </div>
  <script>
    let lastPath = '/api/v1/status';
    let lastPublic = false;
    function withParams(basePath) {
      const q = document.getElementById('qstatus').value.trim();
      const action = document.getElementById('qaction').value.trim();
      const actor = document.getElementById('qactor').value.trim();
      const limit = document.getElementById('qlimit').value.trim() || '50';
      const offset = document.getElementById('qoffset').value.trim() || '0';
      const url = new URL(basePath, 'http://x');
      if (!url.searchParams.has('limit')) url.searchParams.set('limit', limit);
      if (offset && offset !== '0') url.searchParams.set('offset', offset);
      if (q) {
        if (basePath.startsWith('/api/v1/signals')) url.searchParams.set('status', q);
        else if (basePath.startsWith('/api/v1/signal-decisions')) url.searchParams.set('decision', q);
        else if (basePath.startsWith('/api/v1/order-sets')) url.searchParams.set('status', q);
      }
      if (basePath.startsWith('/api/v1/audit-log')) {
        if (action) url.searchParams.set('action', action);
        if (actor) url.searchParams.set('actor_id', actor);
      }
      return url.pathname + (url.search || '');
    }
    function escapeHtml(v) {
      return String(v).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
    }
    function renderTable(body) {
      const wrap = document.getElementById('tableWrap');
      let items = null;
      if (body && Array.isArray(body.items)) items = body.items;
      else if (body && body.states && Array.isArray(body.states.items)) items = body.states.items;
      if (!items || !items.length) { wrap.style.display='none'; wrap.innerHTML=''; return; }
      const cols = [];
      items.slice(0, 50).forEach(it => { if (it && typeof it === 'object') Object.keys(it).forEach(k => { if (!cols.includes(k)) cols.push(k); }); });
      const showCols = cols.slice(0, 12);
      let html = '<table><thead><tr>' + showCols.map(c=>'<th>'+escapeHtml(c)+'</th>').join('') + '</tr></thead><tbody>';
      items.slice(0, 50).forEach(it => {
        html += '<tr>' + showCols.map(c => {
          let v = it ? it[c] : '';
          if (v && typeof v === 'object') { try { v = JSON.stringify(v); } catch(e){ v = String(v); } }
          if (v === null || v === undefined) v = '';
          let s = String(v);
          if (s.length > 120) s = s.slice(0,117)+'...';
          return '<td>'+escapeHtml(s)+'</td>';
        }).join('') + '</tr>';
      });
      html += '</tbody></table>';
      wrap.innerHTML = html;
      wrap.style.display = 'block';
    }
    async function load(path, isPublic) {
      lastPath = path; lastPublic = !!isPublic;
      const token = document.getElementById('token').value.trim();
      const base = document.getElementById('api').value.trim().replace(/\\/$/, '');
      const out = document.getElementById('out');
      const pathEl = document.getElementById('path');
      const pageInfo = document.getElementById('pageInfo');
      const finalPath = isPublic ? path : withParams(path);
      pathEl.textContent = finalPath;
      if (!isPublic && !token) { out.textContent = JSON.stringify({ error: "token required" }, null, 2); return; }
      try {
        const headers = {};
        if (!isPublic) headers['Authorization'] = 'Bearer ' + token;
        const res = await fetch(base + finalPath, { headers });
        const text = await res.text();
        let body;
        try { body = JSON.parse(text); } catch { body = { raw: text }; }
        out.textContent = JSON.stringify({ status: res.status, body }, null, 2);
        renderTable(body);
        const lim = body && body.limit ? body.limit : (parseInt(document.getElementById('qlimit').value || '50', 10));
        const off = body && typeof body.offset !== 'undefined' ? body.offset : (parseInt(document.getElementById('qoffset').value || '0', 10));
        const cnt = body && typeof body.count !== 'undefined' ? body.count : null;
        pageInfo.textContent = (cnt !== null) ? ('count=' + cnt + ' limit=' + lim + ' offset=' + off) : '';
      } catch (e) {
        out.textContent = JSON.stringify({ error: String(e) }, null, 2);
      }
    }
    document.querySelectorAll('button[data-path]').forEach(btn => {
      btn.addEventListener('click', () => load(btn.dataset.path, btn.dataset.public === '1'));
    });
    document.getElementById('prevBtn').addEventListener('click', () => {
      const limit = Math.max(1, parseInt(document.getElementById('qlimit').value || '50', 10));
      const off = Math.max(0, parseInt(document.getElementById('qoffset').value || '0', 10) - limit);
      document.getElementById('qoffset').value = String(off);
      load(lastPath, lastPublic);
    });
    document.getElementById('nextBtn').addEventListener('click', () => {
      const limit = Math.max(1, parseInt(document.getElementById('qlimit').value || '50', 10));
      const off = Math.max(0, parseInt(document.getElementById('qoffset').value || '0', 10) + limit);
      document.getElementById('qoffset').value = String(off);
      load(lastPath, lastPublic);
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
