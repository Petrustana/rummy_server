from __future__ import annotations
import asyncio
import json
import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from starlette.websockets import WebSocket

from game_engine import RummyGameEngine
from protocol import PersistentLeaderboard, make_msg

RECONNECT_GRACE_SEC = 25
TURN_TIMEOUT_SEC = 90
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_STATE_FILE = os.path.join(BASE_DIR, "rooms_state.json")


@dataclass
class PlayerSession:
    player_id: str
    nickname: str
    ws: Optional[WebSocket] = None
    room_id: Optional[str] = None
    disconnect_task: Optional[asyncio.Task] = None


@dataclass
class GameRoom:
    room_id: str
    max_players: int
    scoring_mode: str
    host_id: str
    lobby_players: List[Tuple[str, str]] = field(default_factory=list)
    engine: Optional[RummyGameEngine] = None
    started: bool = False
    turn_task: Optional[asyncio.Task] = None
    next_round_votes: set = field(default_factory=set)

    def to_snapshot(self) -> dict:
        return {
            "room_id": self.room_id,
            "max_players": self.max_players,
            "scoring_mode": self.scoring_mode,
            "host_id": self.host_id,
            "lobby_players": [[pid, nick] for pid, nick in self.lobby_players],
            "started": self.started,
            "next_round_votes": sorted(str(x) for x in self.next_round_votes),
            "engine": self.engine.to_snapshot() if self.engine else None,
        }


class RoomManager:
    def __init__(self, leaderboard: PersistentLeaderboard, state_file: str = DEFAULT_STATE_FILE):
        self.leaderboard = leaderboard
        self.state_file = state_file
        self.sessions: Dict[str, PlayerSession] = {}
        self.rooms: Dict[str, GameRoom] = {}
        self.restored_count: int = 0
        self._load_state()

    def _save_state_atomic(self) -> None:
        active_rooms = [
            r.to_snapshot()
            for r in self.rooms.values()
            if r.started and r.engine is not None
        ]
        payload = {
            "version": "1.15",
            "saved_at": int(time.time()),
            "rooms": active_rooms,
        }
        tmp_path = f"{self.state_file}.tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, self.state_file)
        except OSError as exc:
            print(f"[WARN] Nu am putut salva snapshot camere: {exc}")

    def _load_state(self) -> None:
        if not os.path.exists(self.state_file):
            return
        try:
            with open(self.state_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            raw_rooms = data.get("rooms", [])
            for rd in raw_rooms:
                eng_data = rd.get("engine")
                if not rd.get("started") or not eng_data:
                    continue
                eng = RummyGameEngine.from_snapshot(eng_data)
                if len(eng.active_players()) < 2:
                    continue
                lobby_players = [(str(pid), str(nick)) for pid, nick in rd.get("lobby_players", [])]
                if not lobby_players:
                    lobby_players = [(p.player_id, p.nickname) for p in eng.players]
                room = GameRoom(
                    room_id=str(rd["room_id"]),
                    max_players=int(rd.get("max_players", len(eng.players))),
                    scoring_mode=str(rd.get("scoring_mode", eng.scoring_mode)),
                    host_id=str(rd.get("host_id", lobby_players[0][0])),
                    lobby_players=lobby_players,
                    engine=eng,
                    started=True,
                    next_round_votes=set(str(x) for x in rd.get("next_round_votes", [])),
                )
                self.rooms[room.room_id] = room
                for p in eng.players:
                    p.connected = False
                    if not p.abandoned:
                        self.sessions[p.player_id] = PlayerSession(
                            player_id=p.player_id,
                            nickname=p.nickname,
                            ws=None,
                            room_id=room.room_id,
                        )
                self.restored_count += 1
            if self.restored_count:
                print(f"[PERSIST] Restaurate {self.restored_count} camere active din {os.path.basename(self.state_file)}")
        except Exception as exc:
            print(f"[WARN] Snapshot camere invalid/corupt ({exc}) — pornesc curat.")

    def _cleanup_room(self, room_id: str) -> None:
        room = self.rooms.pop(room_id, None)
        if not room:
            return
        self._cancel_turn_watchdog(room)
        member_ids = {pid for pid, _ in room.lobby_players}
        if room.engine:
            member_ids.update(p.player_id for p in room.engine.players)
        for pid in member_ids:
            s = self.sessions.get(pid)
            if s and s.room_id == room_id:
                s.room_id = None
                if s.disconnect_task and not s.disconnect_task.done():
                    s.disconnect_task.cancel()
                    s.disconnect_task = None
        self._save_state_atomic()

    async def attach_session(self, player_id: str, nickname: str, ws: WebSocket) -> PlayerSession:
        existing = self.sessions.get(player_id)
        if existing:
            if existing.disconnect_task and not existing.disconnect_task.done():
                existing.disconnect_task.cancel()
                existing.disconnect_task = None
            existing.ws = ws
            existing.nickname = nickname
            session = existing
        else:
            session = PlayerSession(player_id=player_id, nickname=nickname, ws=ws)
            self.sessions[player_id] = session

        if session.room_id and session.room_id in self.rooms:
            room = self.rooms[session.room_id]
            if room.started and room.engine:
                player_obj = next((p for p in room.engine.players if p.player_id == player_id), None)
                if not player_obj or player_obj.abandoned:
                    session.room_id = None
                    return session
                player_obj.connected = True
                if not room.engine.game_over and room.turn_task is None:
                    self._reset_turn_watchdog(room)
                await self._broadcast_room(
                    room,
                    "OPPONENT_STATUS",
                    {"player_id": player_id, "nickname": session.nickname, "connected": True, "grace_sec": 0},
                    exclude_id=player_id,
                )
                await self._send(ws, "SYNC_STATE", room.engine.serialize_for_player(player_id))
            else:
                await self._broadcast_lobby(room)
        return session

    async def detach_session(self, player_id: str, ws: WebSocket) -> None:
        session = self.sessions.get(player_id)
        if not session or session.ws is not ws:
            return
        session.ws = None

        if not session.room_id or session.room_id not in self.rooms:
            return
        room = self.rooms[session.room_id]

        if not room.started:
            room.lobby_players = [(pid, n) for pid, n in room.lobby_players if pid != player_id]
            session.room_id = None
            if not room.lobby_players:
                self.rooms.pop(room.room_id, None)
            else:
                if room.host_id == player_id:
                    room.host_id = room.lobby_players[0][0]
                await self._broadcast_lobby(room)
            return

        if room.engine:
            player_obj = next((p for p in room.engine.players if p.player_id == player_id), None)
            if not player_obj or player_obj.abandoned:
                session.room_id = None
                return
            player_obj.connected = False
            await self._broadcast_room(
                room,
                "OPPONENT_STATUS",
                {"player_id": player_id, "nickname": session.nickname, "connected": False, "grace_sec": RECONNECT_GRACE_SEC},
                exclude_id=player_id,
            )
            if session.disconnect_task and not session.disconnect_task.done():
                session.disconnect_task.cancel()
            session.disconnect_task = asyncio.create_task(self._grace_timeout(player_id, room.room_id))

    async def _grace_timeout(self, player_id: str, room_id: str) -> None:
        try:
            await asyncio.sleep(RECONNECT_GRACE_SEC)
        except asyncio.CancelledError:
            return
        room = self.rooms.get(room_id)
        if not room or not room.engine:
            return
        player_obj = next((p for p in room.engine.players if p.player_id == player_id), None)
        if not player_obj or player_obj.connected or player_obj.abandoned:
            return

        session = self.sessions.get(player_id)
        if session and session.room_id == room_id:
            session.room_id = None
            session.disconnect_task = None
        room.next_round_votes.discard(player_id)

        was_game_over = room.engine.game_over
        res = room.engine.remove_player(player_id, reason="FORFEIT")

        if was_game_over:
            if res["remaining"] < 2:
                self._cleanup_room(room_id)
            else:
                await self._try_start_voted_next_round(room)
                if room_id in self.rooms:
                    self._save_state_atomic()
            return

        if res["finished"]:
            if res["remaining"] == 1:
                await self._on_round_finished(room, force_close=True)
            else:
                self._cleanup_room(room_id)
        else:
            self._save_state_atomic()
            await self._broadcast_state(room)
            self._reset_turn_watchdog(room)

    async def handle_message(self, player_id: str, msg_type: str, payload: dict) -> None:
        session = self.sessions.get(player_id)
        if not session or not session.ws:
            return
        try:
            if msg_type == "PING":
                await self._send(session.ws, "PONG", {})
            elif msg_type == "GET_LEADERBOARD":
                await self._send(session.ws, "LEADERBOARD", {"entries": self.leaderboard.get_top(20)})
            elif msg_type == "FIND_MATCH":
                await self._handle_find_match(session, payload)
            elif msg_type == "START_NOW":
                await self._handle_start_now(session)
            elif msg_type == "LEAVE_ROOM":
                await self._handle_leave_room(session)
            elif msg_type == "NEXT_ROUND":
                await self._handle_next_round(session)
            elif msg_type in ("DRAW_DECK", "DRAW_DISCARD", "CANCEL_BREAK", "DECLARE_ATU", "MELD", "LAYOFF", "REPLACE_JOKER", "DISCARD", "RESIGN"):
                await self._handle_game_action(session, msg_type, payload)
            else:
                await self._send(session.ws, "ERROR", {"message": f"Eveniment necunoscut: {msg_type}"})
        except ValueError as exc:
            await self._send(session.ws, "ERROR", {"message": str(exc)})
        except Exception as exc:
            await self._send(session.ws, "ERROR", {"message": f"Eroare interna: {exc}"})

    async def _handle_find_match(self, session: PlayerSession, payload: dict) -> None:
        max_players = max(2, min(4, int(payload.get("max_players", 2))))
        scoring_mode = str(payload.get("scoring_mode", "CUMULATIVE")).upper()
        if scoring_mode not in ("SINGLE", "CUMULATIVE"):
            scoring_mode = "CUMULATIVE"

        if session.room_id and session.room_id in self.rooms:
            room = self.rooms[session.room_id]
            if room.started and room.engine:
                player_obj = next((p for p in room.engine.players if p.player_id == session.player_id), None)
                if not player_obj or player_obj.abandoned:
                    session.room_id = None
                elif room.engine.game_over and (room.max_players != max_players or room.scoring_mode != scoring_mode):
                    await self._handle_leave_room(session)
                else:
                    await self._send(session.ws, "SYNC_STATE", room.engine.serialize_for_player(session.player_id))
                    return
            else:
                if room.max_players == max_players and room.scoring_mode == scoring_mode:
                    await self._broadcast_lobby(room)
                    return
                await self._handle_leave_room(session)

        target_room: Optional[GameRoom] = None
        for r in self.rooms.values():
            if not r.started and r.scoring_mode == scoring_mode and r.max_players == max_players and len(r.lobby_players) < r.max_players:
                target_room = r
                break

        if not target_room:
            room_id = f"room_{uuid.uuid4().hex[:6]}"
            target_room = GameRoom(room_id=room_id, max_players=max_players, scoring_mode=scoring_mode, host_id=session.player_id)
            self.rooms[room_id] = target_room

        target_room.lobby_players.append((session.player_id, session.nickname))
        session.room_id = target_room.room_id

        if len(target_room.lobby_players) >= target_room.max_players:
            await self._start_room(target_room)
        else:
            await self._broadcast_lobby(target_room)

    async def _handle_start_now(self, session: PlayerSession) -> None:
        room = self.rooms.get(session.room_id or "")
        if not room or room.started:
            return
        if room.host_id != session.player_id:
            raise ValueError("Doar gazda camerei poate porni jocul manual.")
        if len(room.lobby_players) < 2:
            raise ValueError("Sunt necesari cel putin 2 jucatori pentru a porni.")
        await self._start_room(room)

    async def _handle_leave_room(self, session: PlayerSession) -> None:
        room_id = session.room_id
        session.room_id = None
        if session.disconnect_task and not session.disconnect_task.done():
            session.disconnect_task.cancel()
            session.disconnect_task = None
        if not room_id or room_id not in self.rooms:
            return
        room = self.rooms[room_id]
        if not room.started:
            room.lobby_players = [(pid, n) for pid, n in room.lobby_players if pid != session.player_id]
            if not room.lobby_players:
                self.rooms.pop(room_id, None)
            else:
                if room.host_id == session.player_id:
                    room.host_id = room.lobby_players[0][0]
                await self._broadcast_lobby(room)
            return

        if not room.engine:
            self._cleanup_room(room_id)
            return

        room.next_round_votes.discard(session.player_id)
        was_game_over = room.engine.game_over
        res = room.engine.remove_player(session.player_id, reason="RESIGN")

        if was_game_over:
            if res["remaining"] < 2:
                self._cleanup_room(room_id)
            else:
                await self._try_start_voted_next_round(room)
                if room_id in self.rooms:
                    self._save_state_atomic()
            return

        if res["finished"]:
            if res["remaining"] == 1:
                await self._on_round_finished(room, force_close=True)
            else:
                self._cleanup_room(room_id)
        else:
            self._save_state_atomic()
            await self._broadcast_state(room)
            self._reset_turn_watchdog(room)

    async def _start_room(self, room: GameRoom) -> None:
        room.started = True
        room.engine = RummyGameEngine(
            room_id=room.room_id,
            players_info=list(room.lobby_players),
            scoring_mode=room.scoring_mode,
            min_initial_points=45,
        )
        self._save_state_atomic()
        for pid, _ in room.lobby_players:
            s = self.sessions.get(pid)
            if s and s.ws:
                await self._send(s.ws, "MATCH_FOUND", room.engine.serialize_for_player(pid))
        self._reset_turn_watchdog(room)

    async def _handle_game_action(self, session: PlayerSession, msg_type: str, payload: dict) -> None:
        room = self.rooms.get(session.room_id or "")
        if not room or not room.started or not room.engine:
            raise ValueError("Nu esti intr-un joc activ.")
        eng = room.engine
        pid = session.player_id

        if msg_type == "RESIGN":
            await self._handle_leave_room(session)
            return

        if msg_type == "DRAW_DECK":
            eng.draw_from_deck(pid)
        elif msg_type == "DRAW_DISCARD":
            tid = payload.get("tile_id")
            eng.draw_from_discard(pid, int(tid) if tid is not None else None)
        elif msg_type == "CANCEL_BREAK":
            eng.cancel_break(pid)
        elif msg_type == "DECLARE_ATU":
            eng.declare_atu(pid)
        elif msg_type == "MELD":
            eng.meld_groups(pid, payload.get("groups", []))
        elif msg_type == "LAYOFF":
            eng.layoff_tiles(pid, str(payload.get("meld_id", "")), [int(x) for x in payload.get("tile_ids", [])])
        elif msg_type == "REPLACE_JOKER":
            mid = str(payload.get("meld_id", ""))
            tid = int(payload.get("tile_id", -1))
            try:
                eng.replace_joker(pid, mid, tid)
            except ValueError as replace_err:
                try:
                    eng.layoff_tiles(pid, mid, [tid])
                except ValueError:
                    raise replace_err
        elif msg_type == "DISCARD":
            eng.discard_tile(pid, int(payload.get("tile_id", -1)))

        if eng.game_over:
            await self._on_round_finished(room)
        else:
            self._save_state_atomic()
            await self._broadcast_state(room)
            self._reset_turn_watchdog(room)

    async def _try_start_voted_next_round(self, room: GameRoom) -> bool:
        if not room.engine or not room.engine.game_over:
            return False
        active = room.engine.active_players()
        if len(active) < 2:
            self._cleanup_room(room.room_id)
            return False
        connected_active_ids = {p.player_id for p in active if p.connected}
        if connected_active_ids and connected_active_ids.issubset(room.next_round_votes):
            room.next_round_votes.clear()
            kept_ids = set(room.engine.prune_abandoned_players())
            room.lobby_players = [(pid, nick) for pid, nick in room.lobby_players if pid in kept_ids]
            if room.lobby_players and room.host_id not in kept_ids:
                room.host_id = room.lobby_players[0][0]
            room.engine.start_new_round()
            self._save_state_atomic()
            await self._broadcast_state(room)
            self._reset_turn_watchdog(room)
            return True
        return False

    async def _handle_next_round(self, session: PlayerSession) -> None:
        room = self.rooms.get(session.room_id or "")
        if not room or not room.engine:
            raise ValueError("Adversarul a parasit camera. Apasa IESIRE pentru un joc nou.")
        if not room.engine.game_over:
            return
        if room.scoring_mode != "CUMULATIVE":
            raise ValueError("Camera este in modul o singura runda.")
        active = room.engine.active_players()
        if len(active) < 2:
            self._cleanup_room(room.room_id)
            raise ValueError("Nu mai sunt suficienti jucatori activi. Apasa IESIRE pentru un joc nou.")
        room.next_round_votes.add(session.player_id)
        started = await self._try_start_voted_next_round(room)
        if not started and room.room_id in self.rooms:
            connected_active_ids = {p.player_id for p in room.engine.active_players() if p.connected}
            self._save_state_atomic()
            await self._broadcast_room(room, "NEXT_ROUND_STATUS", {"ready_count": len(room.next_round_votes), "needed": len(connected_active_ids)})

    async def _on_round_finished(self, room: GameRoom, force_close: bool = False) -> None:
        self._cancel_turn_watchdog(room)
        eng = room.engine
        if not eng:
            return
        results = [
            {"player_id": p.player_id, "nickname": p.nickname, "round_score": p.round_score, "total_score": p.total_score}
            for p in eng.players
        ]
        self.leaderboard.record_match(results, eng.winner_id)
        await self._broadcast_state(room)
        await asyncio.sleep(0.4)
        await self._broadcast_room(
            room,
            "GAME_OVER",
            {
                "winner_id": eng.winner_id,
                "reason": eng.game_over_reason or "NORMAL",
                "scoring_mode": eng.scoring_mode,
                "round_number": eng.round_number,
                "scores": results,
                "leaderboard": self.leaderboard.get_top(10),
            },
        )
        if force_close or eng.scoring_mode == "SINGLE" or len(eng.active_players()) < 2:
            self._cleanup_room(room.room_id)
        else:
            self._save_state_atomic()

    def _cancel_turn_watchdog(self, room: GameRoom) -> None:
        if room.turn_task and not room.turn_task.done():
            room.turn_task.cancel()
        room.turn_task = None

    def _reset_turn_watchdog(self, room: GameRoom) -> None:
        self._cancel_turn_watchdog(room)
        room.turn_task = asyncio.create_task(self._turn_watchdog(room))

    async def _turn_watchdog(self, room: GameRoom) -> None:
        try:
            await asyncio.sleep(TURN_TIMEOUT_SEC)
        except asyncio.CancelledError:
            return
        eng = room.engine
        if not eng or eng.game_over:
            return
        active_connected = [p for p in eng.active_players() if p.connected]
        if not active_connected:
            room.turn_task = None
            return
        current = eng.players[eng.current_turn_idx]
        if current.abandoned:
            eng._advance_to_next_active_turn()
            self._save_state_atomic()
            await self._broadcast_state(room)
            self._reset_turn_watchdog(room)
            return
        if eng.must_use_tile_id is not None:
            try:
                eng.cancel_break(current.player_id)
            except ValueError:
                eng.must_use_tile_id = None
                eng.broken_tiles = []
                eng.break_snapshot = None
        if eng.turn_phase == "DRAW":
            eng.draw_from_deck(current.player_id)
            self._save_state_atomic()
            await self._broadcast_state(room)
            if eng.game_over:
                await self._on_round_finished(room)
                return
            await asyncio.sleep(1.5)
        if not eng.game_over and current.hand and not current.abandoned:
            eng.discard_tile(current.player_id, current.hand[-1].id)
            if eng.game_over:
                await self._on_round_finished(room)
            else:
                self._save_state_atomic()
                await self._broadcast_state(room)
                self._reset_turn_watchdog(room)

    async def _broadcast_lobby(self, room: GameRoom) -> None:
        payload = {
            "room_id": room.room_id,
            "host_id": room.host_id,
            "max_players": room.max_players,
            "scoring_mode": room.scoring_mode,
            "players": [{"player_id": pid, "nickname": nick} for pid, nick in room.lobby_players],
        }
        await self._broadcast_room(room, "LOBBY_UPDATE", payload)

    async def _broadcast_state(self, room: GameRoom) -> None:
        if not room.engine:
            return
        for p in room.engine.players:
            if p.abandoned:
                continue
            s = self.sessions.get(p.player_id)
            if s and s.ws:
                await self._send(s.ws, "STATE_UPDATE", room.engine.serialize_for_player(p.player_id))

    async def _broadcast_room(self, room: GameRoom, msg_type: str, payload: dict, exclude_id: Optional[str] = None) -> None:
        for pid, _ in room.lobby_players:
            if exclude_id and pid == exclude_id:
                continue
            s = self.sessions.get(pid)
            if s and s.ws:
                await self._send(s.ws, msg_type, payload)

    async def _send(self, ws: WebSocket, msg_type: str, payload: dict) -> None:
        try:
            await ws.send_text(make_msg(msg_type, payload))
        except Exception:
            pass
