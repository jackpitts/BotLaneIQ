"""Describe shared bot-lane games; never infer premade status or causal synergy.

Old archives lack team context. Their common match IDs are shown separately,
without being promoted to verified allied pairs from equal outcomes alone.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
import math
import statistics
from typing import Any

MODEL_VERSION = "shared-games-0.3.0"


def _finite(value: Any) -> float | None:
    return (float(value) if not isinstance(value, bool)
            and isinstance(value, (int, float)) and math.isfinite(value) else None)


def _index(rows: list[dict], queue: int, now_ms: int) -> tuple[dict, dict, set]:
    if not isinstance(rows, list):
        raise ValueError("La cronologia deve essere una lista di osservazioni.")
    players = {r.get("player_id") for r in rows if isinstance(r, dict) and r.get("player_id")}
    if len(players) > 1:
        raise ValueError("Ogni cronologia deve appartenere a un solo giocatore.")
    rejected = Counter()
    grouped = defaultdict(list)
    for row in rows:
        if not isinstance(row, dict):
            rejected["invalid_record"] += 1
            continue
        if row.get("synthetic") is True:
            rejected["synthetic"] += 1
            continue
        if row.get("queue") != queue:
            rejected["other_queue"] += 1
            continue
        end, start, duration = (_finite(row.get(k)) for k in ("end_ms", "start_ms", "duration_seconds"))
        if end is None or start is None or duration is None or not 0 < start <= end or not 300 <= duration <= 86400:
            rejected["invalid_time"] += 1
            continue
        if end > now_ms:
            rejected["future_or_in_progress"] += 1
            continue
        if not isinstance(row.get("match_id"), str) or not row["match_id"] or not row.get("champion"):
            rejected["missing_identity"] += 1
            continue
        if type(row.get("win")) is not bool:
            rejected["missing_outcome"] += 1
            continue
        grouped[row["match_id"]].append(row)
    indexed = {}
    for mid, group in grouped.items():
        signatures = {(r["champion"], r.get("role"), r["start_ms"], r["end_ms"], r["win"]) for r in group}
        contexts = [r.get("context") for r in group if isinstance(r.get("context"), dict)]
        conflicts = any(len({c[k] for c in contexts if c.get(k) is not None}) > 1
                        for k in ("team_id", "participant_id", "ally_adc", "ally_support", "enemy_adc", "enemy_support"))
        if len(signatures) != 1 or conflicts:
            rejected["conflicting_match"] += len(group)
            continue
        # A richer duplicate may add provenance, never another game.
        indexed[mid] = max(group, key=lambda r: len(r["context"]) if isinstance(r.get("context"), dict) else 0)
        rejected["duplicates"] += len(group) - 1
    return indexed, dict(rejected), players


def _summary(matches: list[dict], verified: bool) -> list[dict]:
    groups = defaultdict(list)
    for match in matches:
        groups[(match["adc"], match["support"])].append(match)
    result = []
    for (adc, support), games in groups.items():
        wins = sum(r["win"] for r in games)
        lane = [r["adc_gold_diff_15"] for r in games if r["adc_gold_diff_15"] is not None]
        result.append({
            "adc": adc, "support": support, "matches": len(games), "wins": wins,
            "losses": len(games) - wins, "win_rate": round(wins / len(games), 4),
            "win_rate_unit": "fraction", "timeline_matches": len(lane),
            "adc_gold_diff_15_mean": round(statistics.mean(lane), 1) if lane else None,
            "first_start_ms": min(r["start_ms"] for r in games),
            "last_end_ms": max(r["end_ms"] for r in games),
            "patches": sorted({r["patch"] for r in games}),
            "team_verified": verified, "premade_verified": False,
            "evidence": "squadra verificata nei dettagli Riot" if verified else "squadra non verificata nel vecchio archivio",
            "ranking_bonus": 0,
        })
    return sorted(result, key=lambda r: (-r["matches"], r["adc"], r["support"]))


def analyze_duo(adc_rows: list[dict], support_rows: list[dict], *, now_ms: int | None = None,
                queue: int = 420) -> dict:
    """Return verified and historical-unverified pairs, each counted once.

    win_rate is a descriptive fraction in [0,1], never a prediction. A common
    match, equal result, or selected duo configuration cannot prove premade.
    """
    if now_ms is None:
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    if type(now_ms) is not int or now_ms <= 0 or type(queue) is not int or queue < 0:
        raise ValueError("Contesto temporale o coda non validi.")
    a_index, a_rejected, a_players = _index(adc_rows, queue, now_ms)
    s_index, s_rejected, s_players = _index(support_rows, queue, now_ms)
    if a_players & s_players:
        raise ValueError("Scegli due giocatori distinti per l'analisi delle partite condivise.")
    shared = sorted(set(a_index) & set(s_index))
    excluded = Counter()
    verified, unverified = [], []
    for mid in shared:
        a, s = a_index[mid], s_index[mid]
        if a.get("role") != "adc" or s.get("role") != "support":
            excluded["other_roles"] += 1
            continue
        if (a["start_ms"], a["end_ms"], a.get("patch")) != (s["start_ms"], s["end_ms"], s.get("patch")):
            excluded["inconsistent_match"] += 1
            continue
        ac = a.get("context") if isinstance(a.get("context"), dict) else {}
        sc = s.get("context") if isinstance(s.get("context"), dict) else {}
        at, st = ac.get("team_id"), sc.get("team_id")
        teams_known = (type(at) is int and type(st) is int and at in (100, 200) and st in (100, 200))
        if teams_known and at != st:
            excluded["opposing_teams"] += 1
            continue
        if a["win"] != s["win"]:
            excluded["inconsistent_outcomes" if teams_known else "opposing_or_inconsistent_outcomes"] += 1
            continue
        if a["champion"] == s["champion"]:
            excluded["inconsistent_champions"] += 1
            continue
        expected = {"ally_adc": a["champion"], "ally_support": s["champion"]}
        context_conflict = any(c.get(k) is not None and c[k] != value for c in (ac, sc) for k, value in expected.items())
        # Opponent references should agree as well when both are available.
        context_conflict |= any(ac.get(k) and sc.get(k) and ac[k] != sc[k]
                                for k in ("enemy_adc", "enemy_support"))
        if context_conflict:
            excluded["inconsistent_context"] += 1
            continue
        if ac.get("participant_id") is not None and ac.get("participant_id") == sc.get("participant_id"):
            excluded["same_participant"] += 1
            continue
        team_verified = (teams_known and ac.get("version") == sc.get("version") == 1
                         and all(c.get(k) == value for c in (ac, sc) for k, value in expected.items()))
        metrics = a.get("metrics") if isinstance(a.get("metrics"), dict) else {}
        match = {"match_id": mid, "adc": a["champion"], "support": s["champion"],
                 "win": a["win"], "start_ms": a["start_ms"], "end_ms": a["end_ms"],
                 "patch": str(a.get("patch") or "unknown"),
                 "adc_gold_diff_15": _finite(metrics.get("gold_diff_15")),
                 "team_verified": team_verified, "premade_verified": False}
        (verified if team_verified else unverified).append(match)
    warnings = [
        "Le partite condivise non dimostrano che foste premade; nessun bonus automatico di coordinazione è applicato.",
        "Vittorie e gold di corsia sono descrittivi: patch, avversari e scelte dei campioni possono spiegare le differenze.",
    ]
    if unverified:
        warnings.append("Il vecchio archivio non conserva la squadra: queste coppie restano separate finché i dettagli non sono riletti nella normale sincronizzazione.")
    return {
        "model_version": MODEL_VERSION, "as_of_ms": now_ms, "queue": queue,
        "shared_matches": len(shared), "verified_matches": len(verified),
        "unverified_matches": len(unverified),
        "verified_pairs": _summary(verified, True), "unverified_pairs": _summary(unverified, False),
        "coverage": {"adc_history_matches": len(a_index), "support_history_matches": len(s_index),
                     "common_match_ids": len(shared), "verified_bot_matches": len(verified),
                     "unverified_bot_matches": len(unverified)},
        "excluded": dict(excluded), "input_rejections": {"adc": a_rejected, "support": s_rejected},
        "warnings": warnings, "ranking_bonus": 0,
        "notice": "Storico delle coppie, non una misura causale della sinergia o una previsione di vittoria.",
    }
