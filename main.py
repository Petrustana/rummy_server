import base64
import hashlib
import hmac
import json
import os
import secrets
import uuid
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from protocol import PersistentLeaderboard, parse_ws_message
from room_manager import RoomManager

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SECRET_KEY_FILE = os.path.join(BASE_DIR, "secret.key")
LEADERBOARD_PATH = os.path.join(BASE_DIR, "leaderboard.json")
ROOMS_STATE_PATH = os.path.join(BASE_DIR, "rooms_state.json")


def _load_or_create_secret_key(filepath: str = SECRET_KEY_FILE) -> bytes:
    env_hex = os.environ.get("RUMMY_SECRET_KEY", "").strip()
    if env_hex:
        try:
            key = bytes.fromhex(env_hex)
            if len(key) >= 32:
                return key
        except ValueError:
            pass
    if os.path.exists(filepath):
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                raw_hex = f.read().strip()
            key = bytes.fromhex(raw_hex)
            if len(key) >= 32:
                return key
        except (OSError, ValueError):
            pass
    key = secrets.token_bytes(32)
    tmp = f"{filepath}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(key.hex())
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, filepath)
    return key


SECRET_KEY = _load_or_create_secret_key()
leaderboard = PersistentLeaderboard(LEADERBOARD_PATH)
room_manager = RoomManager(leaderboard, state_file=ROOMS_STATE_PATH)


def _sign_token(player_id: str, nickname: str) -> str:
    body = json.dumps({"pid": player_id, "nick": nickname}, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(body).decode("ascii")
    sig = hmac.new(SECRET_KEY, b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def _verify_token(token: str) -> tuple[str, str] | None:
    try:
        b64, sig = token.split(".", 1)
        expected = hmac.new(SECRET_KEY, b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        data = json.loads(base64.urlsafe_b64decode(b64.encode("ascii")).decode("utf-8"))
        return str(data["pid"]), str(data["nick"])
    except Exception:
        return None


async def health(request: Request) -> JSONResponse:
    return JSONResponse({
        "status": "ok",
        "game": "rummy-wifi",
        "version": "1.15",
        "persistence": True,
        "active_rooms": len(room_manager.rooms),
        "restored_rooms": room_manager.restored_count,
    })


async def guest_login(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except Exception:
        body = {}
    nickname = str(body.get("nickname", "")).strip()[:20] or f"Jucator_{uuid.uuid4().hex[:4]}"
    player_id = str(body.get("player_id", "")).strip() or f"p_{uuid.uuid4().hex[:10]}"
    token = _sign_token(player_id, nickname)
    return JSONResponse({"player_id": player_id, "nickname": nickname, "token": token})


async def get_leaderboard(request: Request) -> JSONResponse:
    return JSONResponse({"entries": leaderboard.get_top(30)})


async def ws_endpoint(websocket: WebSocket) -> None:
    token = websocket.query_params.get("token", "")
    verified = _verify_token(token)
    if not verified:
        await websocket.close(code=4001)
        return
    player_id, nickname = verified
    await websocket.accept()
    await room_manager.attach_session(player_id, nickname, websocket)
    try:
        while True:
            raw = await websocket.receive_text()
            try:
                msg_type, payload = parse_ws_message(raw)
            except ValueError as exc:
                await room_manager._send(websocket, "ERROR", {"message": str(exc)})
                continue
            await room_manager.handle_message(player_id, msg_type, payload)
    except WebSocketDisconnect:
        await room_manager.detach_session(player_id, websocket)
    except Exception:
        await room_manager.detach_session(player_id, websocket)


app = Starlette(
    routes=[
        Route("/api/health", health, methods=["GET"]),
        Route("/api/guest", guest_login, methods=["POST"]),
        Route("/api/leaderboard", get_leaderboard, methods=["GET"]),
        WebSocketRoute("/ws", ws_endpoint),
    ]
)
