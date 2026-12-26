from __future__ import annotations
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Tuple
import random

COLORS = ("R", "B", "Y", "K")
COLOR_ORDER = {"R": 0, "B": 1, "Y": 2, "K": 3, "J": 4}


@dataclass
class Tile:
    id: int
    color: str
    value: int
    is_joker: bool = False

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "color": self.color,
            "value": self.value,
            "is_joker": self.is_joker,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Tile":
        return cls(
            id=int(d["id"]),
            color=str(d["color"]),
            value=int(d["value"]),
            is_joker=bool(d.get("is_joker", False)),
        )


@dataclass
class TableMeld:
    meld_id: str
    meld_type: str
    tiles: List[Tile]
    owner_id: str

    def to_dict(self) -> dict:
        return {
            "meld_id": self.meld_id,
            "meld_type": self.meld_type,
            "tiles": [t.to_dict() for t in self.tiles],
            "owner_id": self.owner_id,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "TableMeld":
        return cls(
            meld_id=str(d["meld_id"]),
            meld_type=str(d["meld_type"]),
            tiles=[Tile.from_dict(t) for t in d.get("tiles", [])],
            owner_id=str(d["owner_id"]),
        )


@dataclass
class PlayerState:
    player_id: str
    nickname: str
    seat: int
    hand: List[Tile] = field(default_factory=list)
    has_melded: bool = False
    round_score: int = 0
    total_score: int = 0
    connected: bool = True
    abandoned: bool = False
    turns_completed: int = 0
    table_points: int = 0
    has_initial_atu_twin: bool = False
    atu_declared: bool = False
    score_detail: str = ""

    def to_snapshot(self) -> dict:
        return {
            "player_id": self.player_id,
            "nickname": self.nickname,
            "seat": self.seat,
            "hand": [t.to_dict() for t in self.hand],
            "has_melded": self.has_melded,
            "round_score": self.round_score,
            "total_score": self.total_score,
            "abandoned": self.abandoned,
            "turns_completed": self.turns_completed,
            "table_points": self.table_points,
            "has_initial_atu_twin": self.has_initial_atu_twin,
            "atu_declared": self.atu_declared,
            "score_detail": self.score_detail,
        }

    @classmethod
    def from_snapshot(cls, d: dict) -> "PlayerState":
        return cls(
            player_id=str(d["player_id"]),
            nickname=str(d["nickname"]),
            seat=int(d["seat"]),
            hand=[Tile.from_dict(t) for t in d.get("hand", [])],
            has_melded=bool(d.get("has_melded", False)),
            round_score=int(d.get("round_score", 0)),
            total_score=int(d.get("total_score", 0)),
            connected=False,
            abandoned=bool(d.get("abandoned", False)),
            turns_completed=int(d.get("turns_completed", 0)),
            table_points=int(d.get("table_points", 0)),
            has_initial_atu_twin=bool(d.get("has_initial_atu_twin", False)),
            atu_declared=bool(d.get("atu_declared", False)),
            score_detail=str(d.get("score_detail", "")),
        )


def create_deck() -> List[Tile]:
    deck: List[Tile] = []
    tid = 0
    for _copy in range(2):
        for color in COLORS:
            for val in range(1, 14):
                deck.append(Tile(id=tid, color=color, value=val, is_joker=False))
                tid += 1
    deck.append(Tile(id=tid, color="J", value=0, is_joker=True))
    deck.append(Tile(id=tid + 1, color="J", value=0, is_joker=True))
    random.shuffle(deck)
    return deck


def _score_tile_value(tile: Tile) -> int:
    if tile.is_joker:
        return 50
    if tile.value == 1:
        return 25
    if tile.value >= 10:
        return 10
    return 5


def validate_set(tiles: List[Tile]) -> Tuple[bool, int, List[Tile]]:
    if len(tiles) < 3 or len(tiles) > 4:
        return False, 0, []
    normals = [t for t in tiles if not t.is_joker]
    if not normals:
        return False, 0, []
    target_val = normals[0].value
    if any(t.value != target_val for t in normals):
        return False, 0, []
    colors = [t.color for t in normals]
    if len(set(colors)) != len(colors):
        return False, 0, []
    unit_pts = 25 if target_val == 1 else (10 if target_val >= 10 else 5)
    ordered = sorted(tiles, key=lambda t: (t.is_joker, COLOR_ORDER.get(t.color, 5), t.id))
    return True, unit_pts * len(tiles), ordered


def validate_run(tiles: List[Tile]) -> Tuple[bool, int, List[Tile]]:
    if len(tiles) < 3 or len(tiles) > 13:
        return False, 0, []
    normals = [t for t in tiles if not t.is_joker]
    jokers = [t for t in tiles if t.is_joker]
    if not normals:
        return False, 0, []
    color = normals[0].color
    if any(t.color != color for t in normals):
        return False, 0, []

    for ace_high in (False, True):
        mapped = []
        for t in normals:
            v = 14 if (ace_high and t.value == 1) else t.value
            mapped.append((v, t))
        vals = [v for v, _ in mapped]
        if len(set(vals)) != len(vals):
            continue
        mapped.sort(key=lambda x: x[0])
        min_v, max_v = mapped[0][0], mapped[-1][0]
        span = max_v - min_v + 1
        needed_jokers = span - len(normals)
        if needed_jokers < 0 or needed_jokers > len(jokers):
            continue
        extra_jokers = len(jokers) - needed_jokers
        max_limit = 14 if ace_high else 13
        min_limit = 2 if ace_high else 1
        right_add = min(extra_jokers, max_limit - max_v)
        left_add = extra_jokers - right_add
        start_v = min_v - left_add
        end_v = max_v + right_add
        if start_v < min_limit or end_v > max_limit:
            continue

        by_val = {v: t for v, t in mapped}
        ordered: List[Tile] = []
        j_idx = 0
        pts = 0
        for v in range(start_v, end_v + 1):
            if v in by_val:
                ordered.append(by_val[v])
            else:
                ordered.append(jokers[j_idx])
                j_idx += 1
            pts += 10 if v >= 10 else 5
        return True, pts, ordered
    return False, 0, []


def validate_meld(tiles: List[Tile]) -> Tuple[Optional[str], int, List[Tile]]:
    ok_run, pts_run, ord_run = validate_run(tiles)
    if ok_run:
        return "RUN", pts_run, ord_run
    ok_set, pts_set, ord_set = validate_set(tiles)
    if ok_set:
        return "SET", pts_set, ord_set
    return None, 0, []


def resolve_run_positions(tiles: List[Tile]) -> Optional[Tuple[str, Dict[int, Tile]]]:
    """Determina culoarea si pozitia numerica exacta (1..14) a fiecarei piese dintr-o suita existenta."""
    if not tiles or len(tiles) > 13:
        return None
    normals = [(idx, t) for idx, t in enumerate(tiles) if not t.is_joker]
    if not normals:
        return None
    color = normals[0][1].color
    if any(t.color != color for _, t in normals):
        return None

    for ace_high in (False, True):
        min_limit = 2 if ace_high else 1
        max_limit = 14 if ace_high else 13
        starts = {
            (14 if (ace_high and t.value == 1) else t.value) - idx
            for idx, t in normals
        }
        if len(starts) != 1:
            continue
        start_v = next(iter(starts))
        end_v = start_v + len(tiles) - 1
        if start_v < min_limit or end_v > max_limit:
            continue
        return color, {start_v + idx: t for idx, t in enumerate(tiles)}
    return None


def layoff_onto_run(target_tiles: List[Tile], add_tiles: List[Tile]) -> Optional[List[Tile]]:
    """Lipeste piese la o suita existenta pastrand pozitia exacta a pieselor si a Jokerilor de pe masa."""
    if not add_tiles or len(target_tiles) + len(add_tiles) > 13:
        return None
    resolved = resolve_run_positions(target_tiles)
    if not resolved:
        return None
    color, existing_map = resolved
    add_normals = [t for t in add_tiles if not t.is_joker]
    add_jokers = [t for t in add_tiles if t.is_joker]
    if any(t.color != color for t in add_normals):
        return None

    ace_modes: List[bool] = []
    if 1 in existing_map:
        ace_modes = [False]
    elif 14 in existing_map:
        ace_modes = [True]
    else:
        ace_modes = [False, True]

    for ace_high in ace_modes:
        min_limit = 2 if ace_high else 1
        max_limit = 14 if ace_high else 13
        if any(v < min_limit or v > max_limit for v in existing_map):
            continue
        placed: Dict[int, Tile] = dict(existing_map)
        conflict = False
        for t in add_normals:
            v = 14 if (ace_high and t.value == 1) else t.value
            if v < min_limit or v > max_limit or v in placed:
                conflict = True
                break
            placed[v] = t
        if conflict:
            continue

        min_v, max_v = min(placed), max(placed)
        gaps = [v for v in range(min_v, max_v + 1) if v not in placed]
        if len(gaps) > len(add_jokers):
            continue

        j_idx = 0
        for g in gaps:
            placed[g] = add_jokers[j_idx]
            j_idx += 1

        extra = len(add_jokers) - j_idx
        right_add = min(extra, max_limit - max_v)
        left_add = extra - right_add
        start_v = min_v - left_add
        end_v = max_v + right_add
        if start_v < min_limit or end_v > max_limit:
            continue

        for v in range(max_v + 1, end_v + 1):
            placed[v] = add_jokers[j_idx]
            j_idx += 1
        for v in range(min_v - 1, start_v - 1, -1):
            placed[v] = add_jokers[j_idx]
            j_idx += 1

        return [placed[v] for v in range(start_v, end_v + 1)]
    return None


class RummyGameEngine:
    def __init__(
        self,
        room_id: str,
        players_info: List[Tuple[str, str]],
        scoring_mode: str = "CUMULATIVE",
        min_initial_points: int = 45,
    ):
        if not (2 <= len(players_info) <= 4):
            raise ValueError("Rummy suporta 2-4 jucatori.")
        self.room_id = room_id
        self.scoring_mode = scoring_mode
        self.min_initial_points = min_initial_points
        self.round_number = 0
        self.players: List[PlayerState] = [
            PlayerState(player_id=pid, nickname=nick, seat=idx)
            for idx, (pid, nick) in enumerate(players_info)
        ]
        self.deck: List[Tile] = []
        self.discard_pile: List[Tile] = []
        self.table_melds: List[TableMeld] = []
        self.scored_joker_ids: set = set()
        self.locked_joker_ids: set = set()
        self.current_turn_idx: int = 0
        self.turn_phase: str = "DRAW"
        self.winner_id: Optional[str] = None
        self.game_over: bool = False
        self.game_over_reason: Optional[str] = None
        self.last_action: Optional[dict] = None
        self._meld_seq = 0
        self.atu_tile: Optional[Tile] = None
        self.is_double_round: bool = False
        self.must_use_tile_id: Optional[int] = None
        self.broken_tiles: List[Tile] = []
        self.acted_after_break: bool = False
        self.break_snapshot: Optional[dict] = None
        self.start_new_round()

    def active_players(self) -> List[PlayerState]:
        return [p for p in self.players if not p.abandoned]

    def prune_abandoned_players(self) -> List[str]:
        self.players = [p for p in self.players if not p.abandoned]
        for idx, p in enumerate(self.players):
            p.seat = idx
        return [p.player_id for p in self.players]

    def to_snapshot(self) -> dict:
        snap_break = None
        if self.break_snapshot is not None:
            bs = self.break_snapshot
            snap_break = {
                "player_id": bs["player_id"],
                "hand": [t.to_dict() for t in bs["hand"]],
                "has_melded": bool(bs["has_melded"]),
                "table_points": int(bs["table_points"]),
                "discard_pile": [t.to_dict() for t in bs["discard_pile"]],
                "table_melds": [m.to_dict() for m in bs["table_melds"]],
                "meld_seq": int(bs["meld_seq"]),
                "scored_joker_ids": sorted(int(x) for x in bs["scored_joker_ids"]),
                "locked_joker_ids": sorted(int(x) for x in bs.get("locked_joker_ids", ())),
            }
        return {
            "room_id": self.room_id,
            "scoring_mode": self.scoring_mode,
            "min_initial_points": self.min_initial_points,
            "round_number": self.round_number,
            "players": [p.to_snapshot() for p in self.players],
            "deck": [t.to_dict() for t in self.deck],
            "discard_pile": [t.to_dict() for t in self.discard_pile],
            "table_melds": [m.to_dict() for m in self.table_melds],
            "scored_joker_ids": sorted(int(x) for x in self.scored_joker_ids),
            "locked_joker_ids": sorted(int(x) for x in self.locked_joker_ids),
            "current_turn_idx": self.current_turn_idx,
            "turn_phase": self.turn_phase,
            "winner_id": self.winner_id,
            "game_over": self.game_over,
            "game_over_reason": self.game_over_reason,
            "last_action": self.last_action,
            "meld_seq": self._meld_seq,
            "atu_tile": self.atu_tile.to_dict() if self.atu_tile else None,
            "is_double_round": self.is_double_round,
            "must_use_tile_id": self.must_use_tile_id,
            "broken_tiles": [t.to_dict() for t in self.broken_tiles],
            "acted_after_break": self.acted_after_break,
            "break_snapshot": snap_break,
        }

    @classmethod
    def from_snapshot(cls, data: dict) -> "RummyGameEngine":
        eng = cls.__new__(cls)
        eng.room_id = str(data["room_id"])
        eng.scoring_mode = str(data.get("scoring_mode", "CUMULATIVE"))
        eng.min_initial_points = int(data.get("min_initial_points", 45))
        eng.round_number = int(data.get("round_number", 1))
        eng.players = [PlayerState.from_snapshot(p) for p in data.get("players", [])]
        eng.deck = [Tile.from_dict(t) for t in data.get("deck", [])]
        eng.discard_pile = [Tile.from_dict(t) for t in data.get("discard_pile", [])]
        eng.table_melds = [TableMeld.from_dict(m) for m in data.get("table_melds", [])]
        eng.scored_joker_ids = {int(x) for x in data.get("scored_joker_ids", [])}
        eng.locked_joker_ids = {int(x) for x in data.get("locked_joker_ids", [])}
        eng.current_turn_idx = int(data.get("current_turn_idx", 0))
        eng.turn_phase = str(data.get("turn_phase", "DRAW"))
        eng.winner_id = data.get("winner_id")
        eng.game_over = bool(data.get("game_over", False))
        eng.game_over_reason = data.get("game_over_reason")
        eng.last_action = data.get("last_action")
        eng._meld_seq = int(data.get("meld_seq", 0))
        raw_atu = data.get("atu_tile")
        eng.atu_tile = Tile.from_dict(raw_atu) if raw_atu else None
        eng.is_double_round = bool(data.get("is_double_round", False))
        eng.must_use_tile_id = data.get("must_use_tile_id")
        eng.broken_tiles = [Tile.from_dict(t) for t in data.get("broken_tiles", [])]
        eng.acted_after_break = bool(data.get("acted_after_break", False))
        raw_bs = data.get("break_snapshot")
        if raw_bs:
            eng.break_snapshot = {
                "player_id": str(raw_bs["player_id"]),
                "hand": [Tile.from_dict(t) for t in raw_bs.get("hand", [])],
                "has_melded": bool(raw_bs.get("has_melded", False)),
                "table_points": int(raw_bs.get("table_points", 0)),
                "discard_pile": [Tile.from_dict(t) for t in raw_bs.get("discard_pile", [])],
                "table_melds": [TableMeld.from_dict(m) for m in raw_bs.get("table_melds", [])],
                "meld_seq": int(raw_bs.get("meld_seq", 0)),
                "scored_joker_ids": {int(x) for x in raw_bs.get("scored_joker_ids", [])},
                "locked_joker_ids": {int(x) for x in raw_bs.get("locked_joker_ids", [])},
            }
        else:
            eng.break_snapshot = None
        return eng

    def _is_atu_twin(self, tile: Tile) -> bool:
        if not self.atu_tile or tile.id == self.atu_tile.id:
            return False
        if self.atu_tile.is_joker:
            return tile.is_joker
        return (not tile.is_joker) and tile.color == self.atu_tile.color and tile.value == self.atu_tile.value

    def _add_table_score(self, player: PlayerState, tiles: List[Tile]) -> None:
        for t in tiles:
            if t.is_joker:
                if t.id not in self.scored_joker_ids:
                    self.scored_joker_ids.add(t.id)
                    player.table_points += 50
            else:
                player.table_points += _score_tile_value(t)

    def _can_declare_atu(self, p: PlayerState) -> bool:
        return (
            not self.game_over
            and not p.abandoned
            and p.has_initial_atu_twin
            and not p.atu_declared
            and p.turns_completed == 0
            and any(self._is_atu_twin(t) for t in p.hand)
        )

    def _advance_to_next_active_turn(self) -> None:
        n = len(self.players)
        if n > 0:
            for step in range(1, n + 1):
                nxt = (self.current_turn_idx + step) % n
                if not self.players[nxt].abandoned:
                    self.current_turn_idx = nxt
                    break
        self.turn_phase = "DRAW"
        self.must_use_tile_id = None
        self.broken_tiles = []
        self.acted_after_break = False
        self.break_snapshot = None

    def start_new_round(self) -> None:
        self.prune_abandoned_players()
        if len(self.players) < 2:
            raise ValueError("Sunt necesari cel putin 2 jucatori activi.")

        self.round_number += 1
        self.deck = create_deck()
        self.discard_pile = []
        self.table_melds = []
        self.scored_joker_ids = set()
        self.locked_joker_ids = set()
        self.winner_id = None
        self.game_over = False
        self.game_over_reason = None
        self._meld_seq = 0
        self.must_use_tile_id = None
        self.broken_tiles = []
        self.acted_after_break = False
        self.break_snapshot = None

        starter_idx = (self.round_number - 1) % len(self.players)
        self.current_turn_idx = starter_idx
        self.turn_phase = "PLAY_OR_DISCARD"

        for p in self.players:
            p.hand = [self.deck.pop() for _ in range(14)]
            p.has_melded = False
            p.round_score = 0
            p.turns_completed = 0
            p.table_points = 0
            p.has_initial_atu_twin = False
            p.atu_declared = False
            p.score_detail = ""
            p.abandoned = False

        # Primul jucator primeste a 15-a piesa normala
        self.players[starter_idx].hand.append(self.deck.pop())

        # Atu ales aleator din stocul ramas si asezat la baza stocului
        atu_idx = random.randrange(len(self.deck))
        flipped_atu = self.deck.pop(atu_idx)
        self.atu_tile = flipped_atu
        self.is_double_round = bool(flipped_atu.is_joker or flipped_atu.value == 1)
        self.deck.insert(0, flipped_atu)

        for p in self.players:
            p.has_initial_atu_twin = any(self._is_atu_twin(t) for t in p.hand)

        self.last_action = {
            "type": "ROUND_STARTED",
            "player_id": self.players[starter_idx].player_id,
            "round": self.round_number,
        }

    def remove_player(self, player_id: str, reason: str = "RESIGN") -> dict:
        player = next((p for p in self.players if p.player_id == player_id), None)
        if not player or player.abandoned:
            return {"changed": False, "finished": self.game_over, "remaining": len(self.active_players())}

        player.connected = False
        if self.game_over:
            player.abandoned = True
            return {"changed": True, "finished": True, "remaining": len(self.active_players())}

        was_their_turn = self.players[self.current_turn_idx].player_id == player_id
        if was_their_turn and self.must_use_tile_id is not None and self.break_snapshot and self.break_snapshot.get("player_id") == player_id:
            try:
                self.cancel_break(player_id)
            except ValueError:
                self.must_use_tile_id = None
                self.broken_tiles = []
                self.acted_after_break = False
                self.break_snapshot = None

        player.abandoned = True
        if player.hand:
            self.deck.extend(player.hand)
            player.hand = []
            random.shuffle(self.deck)

        remaining = self.active_players()
        if len(remaining) == 1:
            self._finish_round(winner_id=remaining[0].player_id, reason=reason, closed_with_joker=False)
            return {"changed": True, "finished": True, "remaining": 1}
        if len(remaining) == 0:
            self._finish_round(winner_id=None, reason=reason, closed_with_joker=False)
            return {"changed": True, "finished": True, "remaining": 0}

        if was_their_turn:
            self._advance_to_next_active_turn()
        self.last_action = {"type": "PLAYER_LEFT", "player_id": player_id}
        return {"changed": True, "finished": False, "remaining": len(remaining)}

    def _get_player(self, player_id: str) -> PlayerState:
        for p in self.players:
            if p.player_id == player_id:
                return p
        raise ValueError("Jucator inexistent in camera.")

    def _ensure_turn(self, player_id: str, required_phase: str) -> PlayerState:
        if self.game_over:
            raise ValueError("Runda s-a incheiat.")
        current = self.players[self.current_turn_idx]
        if current.player_id != player_id or current.abandoned:
            raise ValueError("Nu este tura ta.")
        if self.turn_phase != required_phase:
            raise ValueError(f"Actiune invalida in faza {self.turn_phase}.")
        return current

    def _extract_tiles(self, player: PlayerState, tile_ids: List[int]) -> List[Tile]:
        if len(set(tile_ids)) != len(tile_ids):
            raise ValueError("Piese duplicate in cerere.")
        by_id = {t.id: t for t in player.hand}
        extracted = []
        for tid in tile_ids:
            if tid not in by_id:
                raise ValueError(f"Piesa {tid} nu este in mana ta.")
            extracted.append(by_id[tid])
        return extracted

    def declare_atu(self, player_id: str) -> dict:
        if self.game_over:
            raise ValueError("Runda s-a incheiat.")
        player = self._get_player(player_id)
        if not self._can_declare_atu(player):
            raise ValueError("Nu poti anunta atu-ul acum.")
        player.atu_declared = True
        self.last_action = {"type": "DECLARE_ATU", "player_id": player_id}
        return self.last_action

    def draw_from_deck(self, player_id: str) -> dict:
        player = self._ensure_turn(player_id, "DRAW")
        if not self.deck:
            self._finish_round(winner_id=None, reason="DECK_EMPTY", closed_with_joker=False)
            return self.last_action
        tile = self.deck.pop()
        player.hand.append(tile)
        self.turn_phase = "PLAY_OR_DISCARD"
        self.must_use_tile_id = None
        self.broken_tiles = []
        self.acted_after_break = False
        self.break_snapshot = None
        self.last_action = {"type": "DRAW_DECK", "player_id": player_id}
        return self.last_action

    def draw_from_discard(self, player_id: str, tile_id: Optional[int] = None) -> dict:
        player = self._ensure_turn(player_id, "DRAW")
        if player.turns_completed < 1:
            raise ValueError("Etalarea si ruperea sunt permise doar din rotatia 2.")
        if not self.discard_pile:
            raise ValueError("Nu exista piese in teancul de decartare.")
        if tile_id is None:
            idx = len(self.discard_pile) - 1
        else:
            idx = next((i for i, t in enumerate(self.discard_pile) if t.id == tile_id), -1)
            if idx < 0:
                raise ValueError("Piesa nu exista in sirul de decartare.")

        self.break_snapshot = {
            "player_id": player_id,
            "hand": list(player.hand),
            "has_melded": player.has_melded,
            "table_points": player.table_points,
            "discard_pile": list(self.discard_pile),
            "table_melds": [
                TableMeld(meld_id=m.meld_id, meld_type=m.meld_type, tiles=list(m.tiles), owner_id=m.owner_id)
                for m in self.table_melds
            ],
            "meld_seq": self._meld_seq,
            "scored_joker_ids": set(self.scored_joker_ids),
            "locked_joker_ids": set(self.locked_joker_ids),
        }
        taken = self.discard_pile[idx:]
        self.discard_pile = self.discard_pile[:idx]
        player.hand.extend(taken)
        self.must_use_tile_id = taken[0].id
        self.broken_tiles = list(taken)
        self.acted_after_break = False
        self.turn_phase = "PLAY_OR_DISCARD"
        self.last_action = {
            "type": "DRAW_DISCARD",
            "player_id": player_id,
            "tile": self._serialize_tile(taken[0]),
            "count": len(taken),
        }
        return self.last_action

    def cancel_break(self, player_id: str) -> dict:
        player = self._ensure_turn(player_id, "PLAY_OR_DISCARD")
        snap = self.break_snapshot
        if self.must_use_tile_id is None or not snap or snap["player_id"] != player_id:
            raise ValueError("Nu exista o rupere activa de anulat.")
        player.hand = list(snap["hand"])
        player.has_melded = bool(snap["has_melded"])
        player.table_points = int(snap["table_points"])
        self.discard_pile = list(snap["discard_pile"])
        self.table_melds = [
            TableMeld(meld_id=m.meld_id, meld_type=m.meld_type, tiles=list(m.tiles), owner_id=m.owner_id)
            for m in snap["table_melds"]
        ]
        self._meld_seq = int(snap["meld_seq"])
        self.scored_joker_ids = set(snap["scored_joker_ids"])
        self.locked_joker_ids = set(snap.get("locked_joker_ids", ()))
        self.must_use_tile_id = None
        self.broken_tiles = []
        self.acted_after_break = False
        self.break_snapshot = None
        self.turn_phase = "DRAW"
        self.last_action = {"type": "CANCEL_BREAK", "player_id": player_id}
        return self.last_action

    def meld_groups(self, player_id: str, groups_tile_ids: List[List[int]]) -> dict:
        player = self._ensure_turn(player_id, "PLAY_OR_DISCARD")
        if player.turns_completed < 1:
            raise ValueError("Etalarea este permisa doar din rotatia 2.")
        if not groups_tile_ids:
            raise ValueError("Trimite cel putin o formatie.")
        flat_ids = [tid for g in groups_tile_ids for tid in g]
        if len(set(flat_ids)) != len(flat_ids):
            raise ValueError("Aceeasi piesa apare in mai multe formatii.")
        validated = []
        total_pts = 0
        has_run = False
        for g_ids in groups_tile_ids:
            tiles = self._extract_tiles(player, g_ids)
            mtype, pts, ordered = validate_meld(tiles)
            if not mtype:
                raise ValueError("Una dintre formatii nu este valida.")
            if mtype == "RUN":
                has_run = True
            total_pts += pts
            validated.append((mtype, ordered))

        if not player.has_melded:
            if total_pts < self.min_initial_points:
                raise ValueError(f"Prima etalare necesita minim {self.min_initial_points} puncte (ai {total_pts}).")
            if not has_run:
                raise ValueError("Prima etalare trebuie sa contina cel putin o suita.")

        melded_tiles = [t for _, ordered in validated for t in ordered]
        self._add_table_score(player, melded_tiles)

        remove_set = set(flat_ids)
        player.hand = [t for t in player.hand if t.id not in remove_set]
        player.has_melded = True
        if self.must_use_tile_id is not None and self.must_use_tile_id in remove_set:
            self.must_use_tile_id = None
            self.broken_tiles = []
            self.break_snapshot = None
        self.acted_after_break = True

        created_ids = []
        for mtype, ordered in validated:
            self._meld_seq += 1
            mid = f"m_{self.round_number}_{self._meld_seq}"
            self.table_melds.append(TableMeld(meld_id=mid, meld_type=mtype, tiles=ordered, owner_id=player_id))
            created_ids.append(mid)

        self.last_action = {"type": "MELD", "player_id": player_id, "meld_ids": created_ids, "points": total_pts}
        if len(player.hand) == 0:
            self._finish_round(winner_id=player_id, reason="NORMAL", closed_with_joker=False)
        return self.last_action

    def layoff_tiles(self, player_id: str, meld_id: str, tile_ids: List[int]) -> dict:
        player = self._ensure_turn(player_id, "PLAY_OR_DISCARD")
        if not player.has_melded:
            raise ValueError("Trebuie sa te etalezi mai intai (minim 45 puncte).")
        target = next((m for m in self.table_melds if m.meld_id == meld_id), None)
        if not target:
            raise ValueError("Formatia tinta nu exista pe masa.")
        add_tiles = self._extract_tiles(player, tile_ids)

        if target.meld_type == "RUN":
            ordered = layoff_onto_run(target.tiles, add_tiles)
            if ordered is None:
                raise ValueError("Piesele nu se pot lipi valid la aceasta suita.")
        else:
            ok_set, _, ordered = validate_set(target.tiles + add_tiles)
            if not ok_set:
                raise ValueError("Piesele nu se pot lipi valid la aceasta formatie.")

        self._add_table_score(player, add_tiles)

        remove_set = set(tile_ids)
        player.hand = [t for t in player.hand if t.id not in remove_set]
        target.tiles = ordered
        if self.must_use_tile_id is not None and self.must_use_tile_id in remove_set:
            self.must_use_tile_id = None
            self.broken_tiles = []
            self.break_snapshot = None
        self.acted_after_break = True
        self.last_action = {"type": "LAYOFF", "player_id": player_id, "meld_id": meld_id, "tiles": [self._serialize_tile(t) for t in add_tiles]}
        if len(player.hand) == 0:
            self._finish_round(winner_id=player_id, reason="NORMAL", closed_with_joker=False)
        return self.last_action

    def replace_joker(self, player_id: str, meld_id: str, tile_id: int) -> dict:
        player = self._ensure_turn(player_id, "PLAY_OR_DISCARD")
        if not player.has_melded:
            raise ValueError("Trebuie sa fii etalat pentru a inlocui un Joker.")
        target = next((m for m in self.table_melds if m.meld_id == meld_id), None)
        if not target:
            raise ValueError("Formatia nu exista pe masa.")
        jokers = [t for t in target.tiles if t.is_joker]
        if not jokers:
            raise ValueError("Aceasta formatie nu contine niciun Joker.")
        replacement = self._extract_tiles(player, [tile_id])[0]
        if replacement.is_joker:
            raise ValueError("Nu poti inlocui un Joker cu alt Joker.")

        chosen_joker: Optional[Tile] = None
        chosen_ordered: Optional[List[Tile]] = None

        if target.meld_type == "RUN":
            resolved = resolve_run_positions(target.tiles)
            if not resolved:
                raise ValueError("Suita invalida pe masa.")
            run_color, pos_map = resolved
            if replacement.color != run_color:
                raise ValueError("Piesa selectata nu are culoarea suitei.")

            matched_joker: Optional[Tile] = None
            for v, t in pos_map.items():
                if not t.is_joker:
                    continue
                expected_val = 1 if v == 14 else v
                if replacement.value == expected_val:
                    matched_joker = t
                    break

            if matched_joker is None:
                raise ValueError("In suita, Jokerul poate fi inlocuit doar cu numarul exact pe care il tine.")
            if matched_joker.id in self.locked_joker_ids:
                raise ValueError("Acest Joker a fost deja schimbat o data si este blocat.")

            chosen_joker = matched_joker
            chosen_ordered = [replacement if t.id == matched_joker.id else t for t in target.tiles]
        else:
            # Formatie (SET): in 33* se lipeste piesa (nu se schimba Jokerul);
            # Jokerul poate fi schimbat doar ca al patrulea numar intr-o formatie 333*.
            normals = [t for t in target.tiles if not t.is_joker]
            if len(target.tiles) != 4 or len(normals) != 3 or len(jokers) != 1:
                raise ValueError("In formatiile de 3 piese (33*) Jokerul nu poate fi schimbat — doar ca al patrulea numar din 333*.")
            jk = jokers[0]
            if jk.id in self.locked_joker_ids:
                raise ValueError("Acest Joker a fost deja schimbat o data si este blocat.")
            candidate = [replacement if t.id == jk.id else t for t in target.tiles]
            ok_set, _, ordered = validate_set(candidate)
            if not ok_set:
                raise ValueError("Piesa selectata nu poate inlocui Jokerul din aceasta formatie.")
            chosen_joker = jk
            chosen_ordered = ordered

        self._add_table_score(player, [replacement])
        self.locked_joker_ids.add(chosen_joker.id)

        target.tiles = chosen_ordered
        player.hand = [t for t in player.hand if t.id != tile_id]
        player.hand.append(chosen_joker)
        if self.must_use_tile_id == tile_id:
            self.must_use_tile_id = None
            self.broken_tiles = []
            self.break_snapshot = None
        self.acted_after_break = True
        self.last_action = {"type": "REPLACE_JOKER", "player_id": player_id, "meld_id": meld_id, "tile": self._serialize_tile(replacement)}
        return self.last_action

    def discard_tile(self, player_id: str, tile_id: int) -> dict:
        player = self._ensure_turn(player_id, "PLAY_OR_DISCARD")
        if self.must_use_tile_id is not None:
            raise ValueError("Trebuie sa folosesti pe masa piesa de la care ai rupt (sau apasa ANULEAZA).")
        tile = self._extract_tiles(player, [tile_id])[0]
        player.hand = [t for t in player.hand if t.id != tile_id]
        self.discard_pile.append(tile)
        self.last_action = {"type": "DISCARD", "player_id": player_id, "tile": self._serialize_tile(tile)}
        if len(player.hand) == 0:
            self._finish_round(winner_id=player_id, reason="NORMAL", closed_with_joker=tile.is_joker)
        else:
            player.turns_completed += 1
            self._advance_to_next_active_turn()
        return self.last_action

    def _finish_round(self, winner_id: Optional[str], reason: str, closed_with_joker: bool = False) -> None:
        self.game_over = True
        self.winner_id = winner_id
        self.game_over_reason = reason
        self.must_use_tile_id = None
        self.broken_tiles = []
        self.break_snapshot = None

        for p in self.players:
            atu_b = 50 if p.atu_declared else 0
            if p.abandoned:
                raw = -100
                detail = "Abandon -100"
            elif winner_id == p.player_id and reason in ("FORFEIT", "RESIGN"):
                raw = p.table_points + atu_b
                detail = f"Abandon adversar (+{raw})"
            elif not p.has_melded:
                raw = -100 + atu_b
                detail = "Neetalat -100 + Atu 50" if atu_b else "Neetalat -100"
            else:
                hand_pen = sum(_score_tile_value(t) for t in p.hand)
                close_b = 50 if (winner_id == p.player_id and reason == "NORMAL") else 0
                joker_close_b = 50 if (close_b > 0 and closed_with_joker) else 0
                raw = p.table_points + atu_b + close_b + joker_close_b - hand_pen
                parts = [f"Etalat +{p.table_points}"]
                if atu_b:
                    parts.append("Atu +50")
                if close_b:
                    parts.append("Inch. +50")
                if joker_close_b:
                    parts.append("Inch.Joker +50")
                if hand_pen:
                    parts.append(f"Tabla -{hand_pen}")
                detail = " ".join(parts)

            final_pts = raw * 2 if self.is_double_round else raw
            if self.is_double_round:
                detail += f" • x2 = {final_pts:+d}p"
            p.round_score = final_pts
            p.total_score += final_pts
            p.score_detail = detail

    def _serialize_tile(self, tile: Tile) -> dict:
        d = tile.to_dict()
        # Joker deja schimbat o data -> marcat cu stea rosie ("R") pe APK v1.15
        if tile.is_joker and tile.id in self.locked_joker_ids:
            d["color"] = "R"
        return d

    def serialize_for_player(self, viewer_id: str) -> dict:
        players_payload = []
        my_hand = []
        viewer_player: Optional[PlayerState] = None
        for p in self.players:
            if p.player_id == viewer_id:
                viewer_player = p
                my_hand = [self._serialize_tile(t) for t in p.hand]
            display_nick = f"{p.nickname} [IESIT]" if p.abandoned else p.nickname
            players_payload.append({
                "player_id": p.player_id,
                "nickname": display_nick,
                "seat": p.seat,
                "hand_count": len(p.hand),
                "has_melded": p.has_melded,
                "round_score": p.round_score,
                "total_score": p.total_score,
                "connected": p.connected and (not p.abandoned),
                "turns_completed": p.turns_completed,
                "table_points": p.table_points,
                "atu_declared": p.atu_declared,
                "score_detail": p.score_detail,
            })
        top_discard = self._serialize_tile(self.discard_pile[-1]) if self.discard_pile else None
        current_player = self.players[self.current_turn_idx % len(self.players)] if self.players else None
        current_pid = current_player.player_id if current_player else ""
        is_viewer_turn = current_pid == viewer_id and not (viewer_player.abandoned if viewer_player else True)
        can_declare_atu = self._can_declare_atu(viewer_player) if viewer_player else False
        atu_twin_id = None
        if viewer_player and viewer_player.has_initial_atu_twin and not viewer_player.abandoned:
            twin = next((t for t in viewer_player.hand if self._is_atu_twin(t)), None)
            atu_twin_id = twin.id if twin else None

        serialized_melds = [
            {
                "meld_id": m.meld_id,
                "meld_type": m.meld_type,
                "tiles": [self._serialize_tile(t) for t in m.tiles],
                "owner_id": m.owner_id,
            }
            for m in self.table_melds
        ]

        return {
            "room_id": self.room_id,
            "scoring_mode": self.scoring_mode,
            "round_number": self.round_number,
            "current_turn_player_id": current_pid,
            "turn_phase": self.turn_phase,
            "deck_count": len(self.deck),
            "top_discard": top_discard,
            "discard_pile": [self._serialize_tile(t) for t in self.discard_pile],
            "must_use_tile_id": self.must_use_tile_id if is_viewer_turn else None,
            "can_cancel_break": is_viewer_turn and self.must_use_tile_id is not None and self.break_snapshot is not None,
            "atu_tile": self._serialize_tile(self.atu_tile) if self.atu_tile else None,
            "is_double_round": self.is_double_round,
            "can_declare_atu": can_declare_atu,
            "atu_twin_tile_id": atu_twin_id,
            "table_melds": serialized_melds,
            "players": players_payload,
            "my_hand": my_hand,
            "last_action": self.last_action,
            "game_over": self.game_over,
            "winner_id": self.winner_id,
            "game_over_reason": self.game_over_reason,
        }
