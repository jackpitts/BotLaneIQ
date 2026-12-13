"""Persistent personal profiles and reduced Match-V5 observations.

Only the selected account's identifier and derived observations are retained.
Raw responses, API keys, other players' names and other players' PUUIDs are not
stored. Missing statistics remain None. All fixtures live exclusively in tests.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import time
import uuid
from typing import Any
from .timeline_frames import frame_near_15

SCHEMA_VERSION = 3
PLATFORMS = {
    "BR1", "EUN1", "EUW1", "JP1", "KR", "LA1", "LA2", "NA1", "OC1",
    "TR1", "RU", "PH2", "SG2", "TH2", "TW2", "VN2", "ME1",
}
ROLE_MAP = {"BOTTOM": "adc", "UTILITY": "support", "TOP": "top",
            "JUNGLE": "jungle", "MIDDLE": "mid"}
METRIC_KEYS = (
    "kda", "kill_participation", "cs_per_min", "gold_per_min",
    "damage_share", "damage_per_min", "deaths_per_10", "vision_per_min",
    "cc_per_min", "healing_shielding_per_min", "gold_diff_15",
    "cs_diff_15", "xp_diff_15", "objective_damage_per_min",
    "turret_damage_per_min",
)
BASE_SCHEMA = """
CREATE TABLE players (
 id TEXT PRIMARY KEY, display_name TEXT NOT NULL, game_name TEXT NOT NULL,
 tag_line TEXT NOT NULL, platform TEXT NOT NULL, puuid TEXT UNIQUE,
 created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
);
CREATE TABLE pools (
 player_id TEXT NOT NULL REFERENCES players(id) ON DELETE CASCADE,
 role TEXT NOT NULL CHECK(role IN ('adc','support')), enabled INTEGER NOT NULL,
 champions_json TEXT NOT NULL, PRIMARY KEY(player_id,role)
);
CREATE TABLE observations (
 player_id TEXT NOT NULL REFERENCES players(id) ON DELETE CASCADE,
 match_id TEXT NOT NULL, champion TEXT NOT NULL, champion_id INTEGER NOT NULL,
 role TEXT NOT NULL, queue INTEGER NOT NULL, patch TEXT NOT NULL,
 platform TEXT NOT NULL, start_ms INTEGER NOT NULL, end_ms INTEGER NOT NULL,
 duration_seconds REAL NOT NULL, win INTEGER NOT NULL,
 metrics_json TEXT NOT NULL, has_timeline INTEGER NOT NULL DEFAULT 0,
 source TEXT NOT NULL, imported_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
 PRIMARY KEY(player_id,match_id)
);
CREATE INDEX observations_context ON observations(player_id,queue,role,start_ms);
CREATE TABLE mastery (
 player_id TEXT NOT NULL REFERENCES players(id) ON DELETE CASCADE,
 champion_id INTEGER NOT NULL, payload_json TEXT NOT NULL,
 observed_at INTEGER NOT NULL, PRIMARY KEY(player_id,champion_id)
);
CREATE TABLE settings (key TEXT PRIMARY KEY,value_json TEXT NOT NULL);
"""

# Additive migration: legacy observations retain an explicitly unknown context.
CONTEXT_MIGRATION = "ALTER TABLE observations ADD COLUMN context_json TEXT NOT NULL DEFAULT '{}'"


def _now_ms() -> int:
    return int(time.time() * 1000)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _text(value: Any, name: str, *, maximum: int = 128, empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name}: è richiesto un testo.")
    result = value.strip()
    if (not empty and not result) or len(result) > maximum or any(ord(c) < 32 for c in result):
        raise ValueError(f"{name}: valore vuoto, troppo lungo o non valido.")
    return result


def _number(obj: dict, key: str, *, nonnegative: bool = True) -> float | None:
    value = obj.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Statistica non numerica: {key}.")
    if not math.isfinite(value) or (nonnegative and value < 0):
        raise ValueError(f"Statistica fuori scala: {key}.")
    return float(value)


def _int(value: Any, name: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{name}: è richiesto un intero valido.")
    return value


def _sum_values(values: list[float | None]) -> float | None:
    return None if any(v is None for v in values) else sum(values)


def _ratio(a: float | None, b: float | None) -> float | None:
    return a / b if a is not None and b is not None and b > 0 else None


def _reject_secrets(value: Any) -> None:
    """Settings are preferences, never a credential store."""
    if isinstance(value, dict):
        for key, child in value.items():
            normalized = str(key).lower().replace("-", "_")
            if any(part in normalized for part in ("password", "api_key", "apikey", "token", "authorization", "secret")):
                raise ValueError("Credenziali e token non possono essere salvati nelle preferenze.")
            _reject_secrets(child)
    elif isinstance(value, list):
        for child in value:
            _reject_secrets(child)


def _times(info: dict) -> tuple[int, int, float]:
    start = info.get("gameStartTimestamp", info.get("gameCreation"))
    start = _int(start, "Timestamp iniziale", minimum=1)
    raw = _number(info, "gameDuration")
    if raw is None or raw <= 0:
        raise ValueError("Durata della partita assente o non valida.")
    end = info.get("gameEndTimestamp")
    if end is not None:
        end = _int(end, "Timestamp finale", minimum=1)
        if end <= start:
            raise ValueError("L'orario finale precede l'inizio della partita.")
    duration = raw
    # Old Match-V5 durations used milliseconds. Normalize only with timestamp
    # evidence, never by guessing solely from a large duration.
    if end is not None:
        elapsed_ms = end - start
        if raw > 86400 and abs(raw - elapsed_ms) <= max(5000, elapsed_ms * 0.05):
            duration = raw / 1000
        elif info.get("gameStartTimestamp") is not None and abs(raw * 1000 - elapsed_ms) > max(120000, elapsed_ms * 0.20):
            raise ValueError("Durata e timestamp discordanti; unità non determinabile.")
    if not 0 < duration <= 86400:
        raise ValueError("Durata fuori scala; non è possibile confermare l'unità.")
    return start, end if end is not None else start + int(duration * 1000), duration


def _timeline_metrics(timeline: dict | None, match_id: str, own: dict,
                      opponent: dict | None, duration: float) -> tuple[bool, dict]:
    result = {"gold_diff_15": None, "cs_diff_15": None, "xp_diff_15": None}
    if timeline is None:
        return False, result
    if not isinstance(timeline, dict) or not isinstance(timeline.get("metadata"), dict) or timeline["metadata"].get("matchId") != match_id:
        raise ValueError("Timeline e partita hanno identificativi diversi.")
    info = timeline.get("info")
    if not isinstance(info, dict) or not isinstance(info.get("frames"), list):
        raise ValueError("Timeline priva di una lista di frame valida.")
    frame = frame_near_15(info["frames"])
    if duration < 900 or opponent is None or frame is None:
        return True, result
    pf = frame.get("participantFrames", {})
    if not isinstance(pf, dict):
        raise ValueError("Partecipanti della timeline non validi.")
    a, b = pf.get(str(own["participantId"])), pf.get(str(opponent["participantId"]))
    if a is None or b is None:
        return True, result
    if not isinstance(a, dict) or not isinstance(b, dict):
        raise ValueError("Statistiche del partecipante nella timeline non valide.")
    def difference(key: str) -> float | None:
        x, y = _number(a, key), _number(b, key)
        return x-y if x is not None and y is not None else None
    ac = _sum_values([_number(a, "minionsKilled"), _number(a, "jungleMinionsKilled")])
    bc = _sum_values([_number(b, "minionsKilled"), _number(b, "jungleMinionsKilled")])
    result.update(gold_diff_15=difference("totalGold"), xp_diff_15=difference("xp"),
                  cs_diff_15=ac-bc if ac is not None and bc is not None else None)
    return True, result


def _match_context(own: dict, teammates: list[dict], opponents: list[dict],
                   timeline: dict | None, lane: dict) -> dict:
    """Keep role/champion context without retaining other players' identities."""
    def champion_for(parts: list[dict], position: str) -> str | None:
        selected = [p for p in parts if p.get("teamPosition") == position]
        if len(selected) != 1:
            return None
        value = selected[0].get("championName")
        return _text(value, "Campione nel contesto", maximum=64) if value else None
    result = {
        "version": 1, "team_id": own["teamId"],
        "participant_id": own["participantId"], "role_source": "teamPosition",
        "ally_adc": champion_for(teammates, "BOTTOM"),
        "ally_support": champion_for(teammates, "UTILITY"),
        "enemy_adc": champion_for(opponents, "BOTTOM"),
        "enemy_support": champion_for(opponents, "UTILITY"),
        "source": "Riot Match-V5",
    }
    if timeline is not None and any(v is not None for v in lane.values()):
        frame = frame_near_15(timeline["info"]["frames"])
        if frame is not None:
            result["lane15_frame_ms"] = frame["timestamp"]
            result["lane15_offset_ms"] = frame["timestamp"] - 900000
    return result


class PersonalStore:
    """Thread-safe store; each public mutation is transactional."""

    def __init__(self, path: str | Path):
        self.path = str(path)
        self.pre_migration_backup = None
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.db = sqlite3.connect(self.path, timeout=15, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA busy_timeout=15000")
        try:
            self._migrate()
        except BaseException:
            self.db.close()
            raise

    def _migrate(self) -> None:
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise ValueError("Il database personale è più recente di questa applicazione.")
        if version in (1, 2) and self.path != ":memory:":
            self.pre_migration_backup = self._backup_before_schema3(version)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if version == 0:
                tables = self.db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()
                if tables:
                    raise ValueError("Questo file non è un database personale BotLane IQ riconosciuto.")
                # Execute single statements inside one transaction.
                for statement in BASE_SCHEMA.split(";"):
                    if statement.strip():
                        self.db.execute(statement)
                self.db.execute("PRAGMA user_version=1")
                version = 1
            if version == 1:
                columns = {row["name"] for row in self.db.execute("PRAGMA table_info(observations)")}
                if "synthetic" not in columns:
                    self.db.execute("ALTER TABLE observations ADD COLUMN synthetic INTEGER NOT NULL DEFAULT 0")
                self.db.execute("""CREATE TABLE IF NOT EXISTS import_log (
                    player_id TEXT NOT NULL REFERENCES players(id) ON DELETE CASCADE,
                    match_id TEXT NOT NULL, status TEXT NOT NULL, reason TEXT,
                    recorded_at INTEGER NOT NULL, PRIMARY KEY(player_id,match_id))""")
                self.db.execute("PRAGMA user_version=2")
                version = 2
            if version == 2:
                self.db.execute(CONTEXT_MIGRATION)
                self.db.execute("PRAGMA user_version=3")
        if self.path != ":memory:":
            self.db.execute("PRAGMA journal_mode=WAL")

    def _backup_before_schema3(self, version: int) -> str:
        """Publish a verified, unique snapshot before any migration writes.

        The final name is reserved with O_EXCL, so an existing backup is never
        overwritten. The reservation belongs to this invocation and is replaced
        atomically only after the temporary SQLite snapshot has been validated.
        Any failure aborts construction before _migrate opens its transaction.
        """
        parent = Path(self.path).resolve().parent
        stem = Path(self.path).stem
        temporary = None
        reserved = None
        try:
            fd, name = tempfile.mkstemp(prefix="." + stem + "-migration-", suffix=".tmp", dir=parent)
            os.close(fd)
            temporary = Path(name)
            destination = sqlite3.connect(temporary)
            try:
                self.db.backup(destination)
                destination.execute("PRAGMA journal_mode=DELETE")
                if destination.execute("PRAGMA user_version").fetchone()[0] != version:
                    raise ValueError("La versione dell'archivio è cambiata durante la copia.")
                if destination.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise ValueError("La copia prima della migrazione non supera il controllo di integrità.")
            finally:
                destination.close()
            with temporary.open("r+b") as handle:
                os.fsync(handle.fileno())
            for attempt in range(10):
                target = parent / (stem + ".before-schema3-" + uuid.uuid4().hex + ".sqlite")
                try:
                    fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                except FileExistsError:
                    continue
                os.close(fd)
                reserved = target
                break
            if reserved is None:
                raise OSError("Impossibile riservare un nome univoco per la copia.")
            os.replace(temporary, reserved)
            temporary = None
            result = str(reserved)
            reserved = None
            return result
        except (OSError, sqlite3.Error, ValueError):
            raise ValueError("Impossibile creare il backup automatico prima dell'aggiornamento. Il database precedente non è stato migrato; verifica spazio e permessi della cartella dati.") from None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
            if reserved is not None:
                reserved.unlink(missing_ok=True)

    def close(self) -> None:
        with self._lock:
            self.db.close()

    def __enter__(self) -> "PersonalStore":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def _require_player(self, player_id: str) -> dict:
        row = self.db.execute("SELECT * FROM players WHERE id=?", (player_id,)).fetchone()
        if row is None:
            raise ValueError("Profilo giocatore non trovato.")
        return dict(row)

    def get_player(self, player_id: str) -> dict:
        with self._lock:
            return self._require_player(player_id)

    def list_players(self) -> list[dict]:
        with self._lock:
            return [dict(row) for row in self.db.execute("SELECT * FROM players ORDER BY created_at,id")]

    def save_player(self, data: dict) -> dict:
        if not isinstance(data, dict):
            raise ValueError("Profilo non valido.")
        with self._lock:
            ident = _text(data.get("id") or str(uuid.uuid4()), "ID profilo", maximum=128)
            oldrow = self.db.execute("SELECT * FROM players WHERE id=?", (ident,)).fetchone()
            old = dict(oldrow) if oldrow else {}
            merged = {**old, **data}
            game = _text(merged.get("game_name"), "Riot ID", maximum=100)
            tag = _text(merged.get("tag_line"), "Tag Riot", maximum=50)
            display = _text(merged.get("display_name") or game+"#"+tag, "Nome profilo", maximum=160)
            platform = _text(merged.get("platform", "EUW1"), "Server", maximum=8).upper()
            if platform not in PLATFORMS:
                raise ValueError("Server Riot non riconosciuto.")
            puuid = merged.get("puuid") or None
            if puuid is not None:
                puuid = _text(puuid, "PUUID", maximum=256)
            if old.get("puuid") and puuid != old["puuid"]:
                raise ValueError("Questo profilo è già associato a un account. Crea un nuovo profilo per cambiarlo.")
            changed_identity = old and (game.casefold(), tag.casefold(), platform) != (
                old["game_name"].casefold(), old["tag_line"].casefold(), old["platform"])
            if old.get("puuid") and changed_identity and data.get("puuid") != old["puuid"]:
                raise ValueError("Per aggiornare Riot ID o server occorre confermare lo stesso PUUID.")
            duplicates = self.db.execute("SELECT id,game_name,tag_line,platform FROM players WHERE id<>?", (ident,)).fetchall()
            if any((row["game_name"].casefold(), row["tag_line"].casefold(), row["platform"]) ==
                   (game.casefold(), tag.casefold(), platform) for row in duplicates):
                raise ValueError("Questo Riot ID è già presente tra i profili.")
            now = _now_ms()
            try:
                with self.db:
                    self.db.execute("""INSERT INTO players VALUES(?,?,?,?,?,?,?,?)
                        ON CONFLICT(id) DO UPDATE SET display_name=excluded.display_name,
                        game_name=excluded.game_name,tag_line=excluded.tag_line,
                        platform=excluded.platform,puuid=excluded.puuid,updated_at=excluded.updated_at""",
                        (ident, display, game, tag, platform, puuid, old.get("created_at", now), now))
            except sqlite3.IntegrityError as exc:
                raise ValueError("L'account è già associato a un altro profilo.") from exc
            return self._require_player(ident)

    def save_pool(self, player_id: str, role: str, champions: list, enabled: bool = True) -> dict:
        if role not in ("adc", "support") or type(enabled) is not bool or not isinstance(champions, list):
            raise ValueError("Pool o ruolo non valido.")
        if len(champions) > 500:
            raise ValueError("Il pool contiene troppe voci.")
        ids = list(dict.fromkeys(_text(c, "Campione", maximum=64) for c in champions))
        with self._lock, self.db:
            self._require_player(player_id)
            self.db.execute("""INSERT INTO pools VALUES(?,?,?,?)
                ON CONFLICT(player_id,role) DO UPDATE SET enabled=excluded.enabled,champions_json=excluded.champions_json""",
                (player_id, role, int(enabled), _json(ids)))
        return {"champions": ids, "enabled": enabled}

    def get_pool(self, player_id: str, role: str) -> dict:
        if role not in ("adc", "support"):
            raise ValueError("Ruolo del pool non valido.")
        with self._lock:
            self._require_player(player_id)
            row = self.db.execute("SELECT * FROM pools WHERE player_id=? AND role=?", (player_id, role)).fetchone()
            return {"champions": json.loads(row["champions_json"]), "enabled": bool(row["enabled"])} if row else {"champions": [], "enabled": False}

    def set_setting(self, key: str, value: Any) -> None:
        key = _text(key, "Preferenza", maximum=100)
        _reject_secrets({key: value})
        try:
            serialized = _json(value)
        except (ValueError, TypeError) as exc:
            raise ValueError("La preferenza non contiene dati JSON validi.") from exc
        with self._lock, self.db:
            self.db.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json", (key, serialized))

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self.db.execute("SELECT value_json FROM settings WHERE key=?", (key,)).fetchone()
            return json.loads(row["value_json"]) if row else default

    def import_match(self, player_id: str, payload: dict, timeline: dict | None = None,
                     source: str = "Riot Match-V5") -> dict:
        with self._lock:
            player = self._require_player(player_id)
            if not player["puuid"]:
                raise ValueError("Associa prima il PUUID dell'account per attribuire la partita al giocatore corretto.")
            source = _text(source, "Fonte", maximum=200)
            if not isinstance(payload, dict):
                raise ValueError("È richiesto un oggetto Match-V5.")
            metadata, info = payload.get("metadata"), payload.get("info")
            if not isinstance(metadata, dict) or not isinstance(info, dict):
                raise ValueError("Oggetto Match-V5 incompleto.")
            match_id = metadata.get("matchId")
            if not isinstance(match_id, str) or not re.fullmatch(r"[A-Z0-9]+_[0-9]+", match_id):
                raise ValueError("Identificativo partita non valido.")
            parts = info.get("participants")
            if not isinstance(parts, list) or len(parts) != 10 or any(not isinstance(p, dict) for p in parts):
                raise ValueError("La partita deve contenere dieci partecipanti validi.")
            ours = [p for p in parts if p.get("puuid") == player["puuid"]]
            if len(ours) != 1:
                raise ValueError("La partita non identifica univocamente l'account di questo profilo.")
            own = ours[0]
            ids = [_int(p.get("participantId"), "Participant ID", minimum=1) for p in parts]
            if len(set(ids)) != 10:
                raise ValueError("Participant ID duplicati.")
            side = own.get("teamId")
            if side not in (100, 200) or any(p.get("teamId") not in (100, 200) for p in parts):
                raise ValueError("Squadre non valide.")
            teammates = [p for p in parts if p["teamId"] == side]
            opponents = [p for p in parts if p["teamId"] != side]
            if len(teammates) != 5 or len(opponents) != 5:
                raise ValueError("Numero di partecipanti per squadra non valido.")
            if type(own.get("win")) is not bool:
                raise ValueError("Esito personale assente o non valido.")
            for p in parts:
                if type(p.get("win")) is not bool or p["win"] != (own["win"] if p["teamId"] == side else not own["win"]):
                    raise ValueError("Esiti discordanti tra i partecipanti.")
            start, end, duration = _times(info)
            queue = _int(info.get("queueId"), "Coda", minimum=0)
            version = info.get("gameVersion")
            if not isinstance(version, str) or not re.match(r"^\d+\.\d+(?:\.|$)", version):
                raise ValueError("Patch della partita assente o non valida.")
            patch = ".".join(version.split(".")[:2])
            champion = _text(own.get("championName"), "Campione", maximum=64)
            champion_id = _int(own.get("championId"), "ID campione", minimum=1)
            position = own.get("teamPosition")
            role = ROLE_MAP.get(position, "unknown")
            if sum(p.get("teamPosition") == position for p in teammates) != 1:
                role = "unknown"
            opp_role = [p for p in opponents if p.get("teamPosition") == position]
            opponent = opp_role[0] if role != "unknown" and len(opp_role) == 1 else None
            has_timeline, lane = _timeline_metrics(timeline, match_id, own, opponent, duration)
            context = _match_context(own, teammates, opponents, timeline, lane)
            synthetic = payload.get("_synthetic") is True or metadata.get("synthetic") is True or source.casefold().startswith("synthetic")
            now = _now_ms()
            if duration < 300:
                with self.db:
                    self.db.execute("""INSERT INTO import_log VALUES(?,?,?,?,?) ON CONFLICT(player_id,match_id)
                        DO UPDATE SET status=excluded.status,reason=excluded.reason,recorded_at=excluded.recorded_at""",
                        (player_id, match_id, "skipped_short", "Durata inferiore a 5 minuti: esclusione analitica.", now))
                return {"status": "skipped_short", "match_id": match_id, "reason": "Durata inferiore a 5 minuti."}
            minutes = duration / 60
            kills, assists, deaths = (_number(own, k) for k in ("kills", "assists", "deaths"))
            actions = _sum_values([kills, assists])
            team_kills = _sum_values([_number(p, "kills") for p in teammates])
            team_damage = _sum_values([_number(p, "totalDamageDealtToChampions") for p in teammates])
            damage = _number(own, "totalDamageDealtToChampions")
            cs = _sum_values([_number(own, "totalMinionsKilled"), _number(own, "neutralMinionsKilled")])
            utility = _sum_values([_number(own, "totalHealsOnTeammates"), _number(own, "totalDamageShieldedOnTeammates")])
            metrics = {
                "kda": actions / max(1, deaths) if actions is not None and deaths is not None else None,
                "kill_participation": _ratio(actions, team_kills),
                "cs_per_min": _ratio(cs, minutes),
                "gold_per_min": _ratio(_number(own, "goldEarned"), minutes),
                "damage_share": _ratio(damage, team_damage),
                "damage_per_min": _ratio(damage, minutes),
                "deaths_per_10": _ratio(deaths, minutes / 10),
                "vision_per_min": _ratio(_number(own, "visionScore"), minutes),
                "cc_per_min": _ratio(_number(own, "timeCCingOthers"), minutes),
                "healing_shielding_per_min": _ratio(utility, minutes),
                "objective_damage_per_min": _ratio(_number(own, "damageDealtToObjectives"), minutes),
                "turret_damage_per_min": _ratio(_number(own, "damageDealtToTurrets"), minutes),
                **lane,
            }
            if metrics["kill_participation"] is not None and metrics["kill_participation"] > 1.00001:
                raise ValueError("Partecipazione alle uccisioni incoerente con il totale della squadra.")
            previous = self.db.execute("SELECT * FROM observations WHERE player_id=? AND match_id=?", (player_id, match_id)).fetchone()
            status = "imported"
            context_enriched = False
            if previous:
                immutable = {"champion": champion, "champion_id": champion_id, "role": role,
                             "queue": queue, "patch": patch, "platform": match_id.split("_")[0],
                             "start_ms": start, "end_ms": end, "win": int(own["win"]), "synthetic": int(synthetic)}
                if any(previous[key] != value for key, value in immutable.items()):
                    raise ValueError("I dettagli della partita duplicata sono discordanti; nessun dato è stato sovrascritto.")
                old_metrics = json.loads(previous["metrics_json"])
                merged = {k: old_metrics.get(k) for k in METRIC_KEYS}
                changed = False
                for key, value in metrics.items():
                    if merged.get(key) is None and value is not None:
                        merged[key] = value
                        changed = True
                    elif value is not None and merged.get(key) is not None and not math.isclose(value, merged[key], rel_tol=1e-8, abs_tol=1e-8):
                        raise ValueError("Le metriche di una partita già importata sono discordanti.")
                metrics = merged
                new_timeline = has_timeline and not previous["has_timeline"]
                status = ("updated_timeline" if new_timeline or any(old_metrics.get(k) is None and metrics.get(k) is not None for k in lane)
                          else "updated_details") if changed or new_timeline else "duplicate"
                has_timeline = bool(has_timeline or previous["has_timeline"])
                old_context = json.loads(previous["context_json"])
                merged_context = dict(old_context)
                for key, value in context.items():
                    if merged_context.get(key) is None and value is not None:
                        merged_context[key] = value
                        context_enriched = True
                    elif value is not None and merged_context.get(key) != value:
                        # A later equivalent snapshot may have another offset;
                        # retain the first observed frame, never rewrite evidence.
                        if key not in ("lane15_frame_ms", "lane15_offset_ms"):
                            raise ValueError("Il contesto di squadra di una partita già importata è discordante.")
                context = merged_context
                if context_enriched and status == "duplicate":
                    status = "updated_details"
            with self.db:
                if not previous:
                    self.db.execute("""INSERT INTO observations(
                        player_id,match_id,champion,champion_id,role,queue,patch,platform,start_ms,end_ms,
                        duration_seconds,win,metrics_json,has_timeline,source,imported_at,updated_at,synthetic,context_json
                        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (player_id, match_id, champion, champion_id, role, queue, patch,
                         match_id.split("_")[0], start, end, duration, int(own["win"]),
                         _json(metrics), int(has_timeline), source, now, now, int(synthetic), _json(context)))
                elif status != "duplicate":
                    self.db.execute("""UPDATE observations SET metrics_json=?,has_timeline=?,updated_at=?,context_json=?
                        WHERE player_id=? AND match_id=?""", (_json(metrics), int(has_timeline), now, _json(context), player_id, match_id))
                self.db.execute("""INSERT INTO import_log VALUES(?,?,?,?,?)
                    ON CONFLICT(player_id,match_id) DO UPDATE SET status=excluded.status,
                    reason=excluded.reason,recorded_at=excluded.recorded_at""",
                    (player_id, match_id, status, None, now))
            # Diagnostic of the single-pass lane-metrics extraction.  These
            # flags are derived from the same observation that was committed
            # above: they do not depend on a second API call or a later backfill.
            lane_expected = role in ("adc", "support") and duration >= 900 and opponent is not None
            lane_values = tuple(metrics.get(k) for k in ("gold_diff_15", "cs_diff_15", "xp_diff_15"))
            previous_lane = json.loads(previous["metrics_json"]) if previous else {}
            lane_added = any(previous_lane.get(k) is None and metrics.get(k) is not None
                             for k in ("gold_diff_15", "cs_diff_15", "xp_diff_15"))
            return {"status": status, "match_id": match_id, "has_timeline": has_timeline,
                    "context_enriched": context_enriched, "context_available": True,
                    "synthetic": synthetic, "lane15_eligible": lane_expected,
                    "lane15_available": any(v is not None for v in lane_values),
                    "lane15_complete": all(v is not None for v in lane_values),
                    "lane15_added": lane_added}

    def observations(self, player_id: str, queue: int | None = 420, before_ms: int | None = None) -> list[dict]:
        with self._lock:
            self._require_player(player_id)
            query = "SELECT * FROM observations WHERE player_id=?"
            args: list[Any] = [player_id]
            if queue is not None:
                query += " AND queue=?"
                args.append(_int(queue, "Coda"))
            if before_ms is not None:
                query += " AND end_ms<=?"
                args.append(_int(before_ms, "Limite temporale"))
            query += " ORDER BY start_ms,match_id"
            result = []
            for row in self.db.execute(query, args):
                item = dict(row)
                item["metrics"] = json.loads(item.pop("metrics_json"))
                item["context"] = json.loads(item.pop("context_json"))
                item["win"] = bool(item["win"])
                item["has_timeline"] = bool(item["has_timeline"])
                item["synthetic"] = bool(item["synthetic"])
                result.append(item)
            return result

    def coverage(self, player_id: str) -> dict:
        with self._lock:
            self._require_player(player_id)
            rows = self.observations(player_id, queue=None)
            excluded = {r["status"]: r["n"] for r in self.db.execute(
                "SELECT status,COUNT(*) n FROM import_log WHERE player_id=? AND status LIKE 'skipped_%' GROUP BY status",
                (player_id,))}
            queues: dict[str, int] = {}
            roles: dict[str, int] = {}
            for row in rows:
                queues[str(row["queue"])] = queues.get(str(row["queue"]), 0) + 1
                roles[row["role"]] = roles.get(row["role"], 0) + 1
            return {
                "player_id": player_id, "total_matches": len(rows), "unique_matches": len(rows),
                "received_matches": len(rows) + sum(excluded.values()),
                "usable_ranked_matches": sum(r["queue"] == 420 and r["role"] in ("adc", "support") for r in rows),
                "timeline_matches": sum(r["has_timeline"] for r in rows),
                "timeline_15_matches": sum(any(r["metrics"].get(k) is not None for k in ("gold_diff_15", "cs_diff_15", "xp_diff_15")) for r in rows),
                "synthetic_matches": sum(r["synthetic"] for r in rows),
                "context_matches": sum(r["context"].get("team_id") in (100, 200) for r in rows),
                "bot_context_matches": sum(r["role"] in ("adc", "support")
                    and r["context"].get("team_id") in (100, 200)
                    and bool(r["context"].get("ally_adc")) and bool(r["context"].get("ally_support")) for r in rows),
                "first_start_ms": min((r["start_ms"] for r in rows), default=None),
                "last_end_ms": max((r["end_ms"] for r in rows), default=None),
                "last_import_ms": max((r["updated_at"] for r in rows), default=None),
                "queues": queues, "roles": roles, "excluded": excluded,
                "sources": sorted({r["source"] for r in rows}),
                "notice": "Copertura dei dati importati; non misura la completezza dell'intera carriera.",
            }

    def save_mastery(self, player_id: str, payload: list | dict) -> None:
        with self._lock:
            player = self._require_player(player_id)
            if not player["puuid"]:
                raise ValueError("Associa prima il PUUID dell'account per salvare la maestria.")
            entries = payload if isinstance(payload, list) else payload.get("champions") if isinstance(payload, dict) else None
            if not isinstance(entries, list):
                raise ValueError("La maestria deve contenere una lista di campioni.")
            if len(entries) > 1000:
                raise ValueError("Elenco maestria troppo grande.")
            observed = _now_ms()
            rows = []
            seen = set()
            for item in entries:
                if not isinstance(item, dict):
                    raise ValueError("Record di maestria non valido.")
                if item.get("puuid") is not None and item["puuid"] != player["puuid"]:
                    raise ValueError("La maestria appartiene a un altro account.")
                champ = _int(item.get("championId"), "ID campione", minimum=1)
                if champ in seen:
                    raise ValueError("Campione duplicato nei dati di maestria.")
                seen.add(champ)
                reduced = {"championId": champ}
                for key in ("championLevel", "championPoints", "lastPlayTime"):
                    value = item.get(key)
                    reduced[key] = _int(value, key) if value is not None else None
                rows.append((player_id, champ, _json(reduced), observed))
            with self.db:
                self.db.execute("DELETE FROM mastery WHERE player_id=?", (player_id,))
                self.db.executemany("INSERT INTO mastery VALUES(?,?,?,?)", rows)

    def get_mastery(self, player_id: str) -> list[dict]:
        with self._lock:
            self._require_player(player_id)
            return [{**json.loads(r["payload_json"]), "observed_at": r["observed_at"]}
                    for r in self.db.execute("SELECT * FROM mastery WHERE player_id=? ORDER BY champion_id", (player_id,))]

    def backup(self, path: str | Path) -> str:
        target = Path(path).expanduser().resolve()
        if self.path != ":memory:" and target == Path(self.path).expanduser().resolve():
            raise ValueError("La copia di ripristino deve avere un percorso diverso dal database in uso.")
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + "." + uuid.uuid4().hex + ".tmp")
        try:
            with self._lock:
                destination = sqlite3.connect(temporary)
                try:
                    self.db.backup(destination)
                finally:
                    destination.close()
            os.replace(temporary, target)
        finally:
            if temporary.exists():
                temporary.unlink()
        return str(target)

