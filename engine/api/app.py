"""FastAPI v1 API with authentication and WebSocket event stream."""

from __future__ import annotations

import json
import logging
from typing import Optional

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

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
) -> FastAPI:
    app = FastAPI(title="Nixo Command Center API", version="v1")

    async def get_current_session(
        credentials: Optional[HTTPAuthorizationCredentials],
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
        if supervisor:
            svc_health = supervisor.health()
        return {"status": "ok", "time": now_unix(), "services": svc_health}

    class LoginRequest:
        pass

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
