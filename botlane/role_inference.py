"""Conservative, local role hypotheses from public, locked champion picks.

This is an editorial compatibility model, not an estimate of lane pick rates.
It compares every injective assignment to the five Summoner's Rift roles.
No player identities, hidden role hints, hover state or network calls are used.
"""
from __future__ import annotations

from functools import lru_cache
from itertools import permutations
import json
from pathlib import Path

ROLES = ("top", "jungle", "mid", "adc", "support")
BOT_ROLES = ("adc", "support")
ROOT = Path(__file__).resolve().parents[1]
MIN_ASSIGNMENT_MARGIN = 1.5


def validate_priors(data: dict) -> None:
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise ValueError("Unsupported editorial role catalog version.")
    if data.get("calibrated") is not False or data.get("kind") != "editorial_compatibility":
        raise ValueError("Role weights must be marked as editorial and uncalibrated.")
    champions = data.get("champions")
    if not isinstance(champions, dict) or not champions:
        raise ValueError("Role catalog missing.")
    for champion, entry in champions.items():
        if not isinstance(champion, str) or not champion or not isinstance(entry, dict):
            raise ValueError("Invalid champion in the role catalog.")
        weights = entry.get("weights")
        if not isinstance(weights, dict) or not weights:
            raise ValueError("Incomplete roles: " + champion)
        if any(role not in ROLES or type(weight) is not int or not 1 <= weight <= 5
               for role, weight in weights.items()):
            raise ValueError("Invalid role weight: " + champion)
    if not isinstance(data.get("sources"), list) or not data["sources"]:
        raise ValueError("Role catalog source information is missing.")


@lru_cache(maxsize=1)
def load_priors() -> dict:
    try:
        data = json.loads((ROOT / "data" / "role_priors.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("Role catalog unavailable. Install all update files.") from exc
    validate_priors(data)
    return data


def infer_roles(champions: list[str], *, overrides: dict | None = None,
                priors: dict | None = None) -> dict:
    """Return bot assignments only when a distinct hypothesis is supported.

    Explicit overrides constrain the entire assignment. The caller owns their
    lifetime and must clear them when the selected champion or session changes.
    Stability is a rescaled best-vs-alternative *editorial score margin*, never
    a probability or a measured accuracy. Unknown champions occupy a role but
    are not automatically assigned to bot. Input order has no influence.
    """
    if (not isinstance(champions, list) or len(champions) > 5
            or any(not isinstance(c, str) or not c for c in champions)
            or len(set(champions)) != len(champions)):
        raise ValueError("Provide up to five distinct enemy champions.")
    if overrides is not None and not isinstance(overrides, dict):
        raise ValueError("Invalid role corrections.")
    explicit = {role: champion for role, champion in (overrides or {}).items() if champion is not None}
    if any(role not in BOT_ROLES or champion not in champions for role, champion in explicit.items()):
        raise ValueError("A manual role correction must refer to a visible enemy champion.")
    if len(set(explicit.values())) != len(explicit):
        raise ValueError("Enemy ADC and support must be different champions.")
    data = priors if priors is not None else load_priors()
    validate_priors(data)
    entries = data["champions"]
    picks = sorted(champions)
    unknown = [c for c in picks if c not in entries]
    complete = len(picks) == 5
    result = {
        "version": data.get("version", "editorial-0.4.0"),
        "source": "editorial_role_priors", "calibrated": False,
        "visible_count": len(picks), "complete": complete,
        "unknown_champions": unknown, "assignments": {},
        "hypothesis": {}, "compatible_assignments": 0,
        "notice": "Roles are inferred from confirmed picks and use heuristic confidence. You can correct them.",
    }
    scenarios = []
    for roles in permutations(ROLES, len(picks)):
        assignment = dict(zip(roles, picks))
        if any(assignment.get(role) != champion for role, champion in explicit.items()):
            continue
        score = sum(entries.get(champion, {}).get("weights", {}).get(role, 0)
                    for role, champion in assignment.items())
        scenarios.append((score, assignment))
    # There is at least the empty assignment when no picks are visible.
    scenarios.sort(key=lambda s: (-s[0], tuple(s[1].get(r, "") for r in ROLES)))
    best_score, best = scenarios[0]
    result["hypothesis"] = {role: best.get(role) for role in ROLES}
    result["compatible_assignments"] = len(scenarios)
    for role in BOT_ROLES:
        suggested = best.get(role)
        item = {
            "champion": None, "suggested_champion": suggested,
            "confidence": "unknown", "confidence_label": "Needs confirmation",
            "stability_index": None, "margin": 0.0,
            "reason": "Waiting for a confirmed pick for this role.",
            "alternatives": [], "source": "inferred",
        }
        if role in explicit:
            item.update(champion=explicit[role], suggested_champion=explicit[role],
                        confidence="manual", confidence_label="Manual", source="manual",
                        reason="Your role correction stays active while the pick is present in this draft.")
            result["assignments"][role] = item
            continue
        alternative_scores = {}
        for score, assignment in scenarios:
            candidate = assignment.get(role)
            if candidate != suggested:
                alternative_scores[candidate] = max(score, alternative_scores.get(candidate, -1))
        alternatives = sorted(alternative_scores.items(), key=lambda x: (-x[1], x[0] or ""))
        item["alternatives"] = [{"champion": candidate, "gap": float(best_score - score)}
                                for candidate, score in alternatives[:3]]
        margin = float(best_score - alternatives[0][1]) if alternatives else 0.0
        item["margin"] = margin
        suitability = entries.get(suggested, {}).get("weights", {}).get(role, 0)
        if suggested is None:
            if picks:
                item["reason"] = "No visible pick strongly indicates this role. Waiting for more picks."
        elif suggested in unknown or suitability < 2:
            item["confidence"] = "low"
            item["confidence_label"] = "Low"
            item["stability_index"] = 0
            item["reason"] = "Unusual composition or a champion without a reviewed bot lane role. Confirm manually."
        else:
            # The scale is deliberately capped for partial compositions and
            # uncovered champions. It is not a posterior probability.
            stability = min(95, round(max(0.0, margin) * 100 / 6))
            if not complete:
                stability = min(70, stability)
            if unknown or suitability == 2:
                stability = min(55, stability)
            item["stability_index"] = stability
            if margin < MIN_ASSIGNMENT_MARGIN:
                item.update(confidence="low", confidence_label="Low",
                            reason="Several role assignments are plausible. The role stays unresolved until the next pick or your correction.")
            else:
                high = complete and not unknown and margin >= 4 and suitability >= 4
                item.update(champion=suggested, confidence="high" if high else "medium",
                            confidence_label="High" if high else "Medium",
                            reason=("The full composition strongly favors this role. Off-role choices remain possible."
                                    if high else "Tentative assignment based on visible picks. It updates as picks come in."))
                if complete and not high:
                    item["reason"] = "This assignment best fits the current draft. Check for possible flex picks."
            if suggested == "Senna" and role == "adc" and item["champion"]:
                item.update(confidence="medium", confidence_label="Medium",
                            stability_index=min(65, item["stability_index"]),
                            reason="Senna is the inferred carry. Confirm who will farm if the lane is playing fasting Senna.")
        result["assignments"][role] = item
    return result
