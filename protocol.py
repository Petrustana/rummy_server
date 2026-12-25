import json
import os
import time
from typing import Any, Dict, List, Tuple

LEADERBOARD_FILE = "leaderboard.json"


def make_msg(msg_type: str, payload: Dict[str, Any] | None = None) -> str:
    return json.dumps({"type": msg_type, "payload": payload or {}}, ensure_ascii=False)


def parse_ws_message(raw_text: str) -> Tuple[str, Dict[str, Any]]:
    data = json.loads(raw_text)
    if not isinstance(data, dict) or "type" not in data:
        raise ValueError("Mesaj WebSocket invalid: lipseste campul 'type'.")
    msg_type = str(data["type"])
    payload = data.get("payload", {})
    if not isinstance(payload, dict):
        raise ValueError("Campul 'payload' trebuie sa fie obiect JSON.")
    return msg_type, payload


class PersistentLeaderboard:
    def __init__(self, filepath: str = LEADERBOARD_FILE):
        self.filepath = filepath
        self._data: Dict[str, Dict[str, Any]] = self._load()

    def _load(self) -> Dict[str, Dict[str, Any]]:
        if not os.path.exists(self.filepath):
            return {}
        try:
            with open(self.filepath, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_atomic(self) -> None:
        tmp_path = f"{self.filepath}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(self._data, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, self.filepath)

    def record_match(self, players_results: List[Dict[str, Any]], winner_id: str | None) -> None:
        now = int(time.time())
        for p in players_results:
            nick = p["nickname"].strip()
            entry = self._data.setdefault(nick, {
                "nickname": nick,
                "games_played": 0,
                "wins": 0,
                "total_points": 0,
                "last_played": now,
            })
            entry["games_played"] += 1
            if winner_id and p["player_id"] == winner_id:
                entry["wins"] += 1
            entry["total_points"] += int(p.get("round_score", 0))
            entry["last_played"] = now
        self._save_atomic()

    def get_top(self, limit: int = 20) -> List[Dict[str, Any]]:
        entries = list(self._data.values())
        entries.sort(key=lambda x: (x["wins"], x["total_points"]), reverse=True)
        return entries[:limit]
