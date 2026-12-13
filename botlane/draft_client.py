"""Translate already-sanitized visible client picks into a reviewable draft.

No account lookup, network or automatic pick. Optional role hypotheses use only
these visible picks; their editorial stability is separate from LCU evidence.
"""
from __future__ import annotations

from .lcu import SUPPORTED_DRAFT_QUEUES
from .role_inference import infer_roles


def visible_draft(snapshot, catalogue, *, enemy_adc=None, enemy_support=None, auto_roles=False):
    if not isinstance(snapshot, dict):
        raise ValueError("Invalid client state.")
    if type(auto_roles) is not bool:
        raise ValueError("The automatic role setting must be a boolean.")
    by_key = {c.get("key"): c["id"] for c in catalogue
              if isinstance(c, dict) and type(c.get("key")) is int and c.get("id")}
    base = {"available": False, "phase": snapshot.get("phase"), "queue_id": snapshot.get("queue_id"), "ally_adc": None,
            "ally_support": None, "enemy_adc": None, "enemy_support": None,
            "enemy_options": [], "bans": [], "taken": [], "warnings": [], "source": "LCU · visible picks",
            "role_inference": None}
    if not snapshot.get("connected") or snapshot.get("phase") != "ChampSelect":
        base["notice"] = "Champion select is inactive."
        return base
    if type(snapshot.get("queue_id")) is not int or snapshot["queue_id"] not in SUPPORTED_DRAFT_QUEUES:
        base["notice"] = "Draft reading is available only in verified Normal Draft or ranked queues."
        return base
    session = snapshot.get("session")
    if not isinstance(session, dict):
        base["notice"] = "Champion select session unavailable."
        return base
    base["available"] = True
    for row in session.get("allies", []) + session.get("enemies", []):
        if isinstance(row, dict) and row.get("locked") is True:
            key = row.get("champion_id")
            champion = by_key.get(key) if type(key) is int else None
            if champion and champion not in base["taken"]:
                base["taken"].append(champion)
    all_seen = set()
    for row in session.get("enemies", []):
        if not isinstance(row, dict) or row.get("locked") is not True:
            continue
        key = row.get("champion_id")
        champion = by_key.get(key) if type(key) is int else None
        if champion and champion not in base["enemy_options"]:
            base["enemy_options"].append(champion)
            all_seen.add(champion)
        elif key and not champion:
            base["warnings"].append("A visible enemy pick is missing from the local catalog.")
    for role, field in (("bottom", "ally_adc"), ("utility", "ally_support")):
        candidates = [r for r in session.get("allies", []) if isinstance(r, dict)
                      and r.get("role") == role and r.get("locked") is True]
        if len(candidates) == 1:
            key = candidates[0].get("champion_id")
            champion = by_key.get(key) if type(key) is int else None
            if champion and champion not in all_seen:
                base[field] = champion
                all_seen.add(champion)
            elif key:
                base["warnings"].append("Unrecognized allied pick or draft conflict.")
        elif len(candidates) > 1:
            base["warnings"].append("Allied role is ambiguous in the client.")
    for field, selected in (("enemy_adc", enemy_adc), ("enemy_support", enemy_support)):
        if selected is not None and selected not in base["enemy_options"]:
            raise ValueError("The assigned enemy champion is not a confirmed visible pick.")
        base[field] = selected
    if enemy_adc and enemy_adc == enemy_support:
        raise ValueError("Enemy ADC and support must be different champions.")
    if auto_roles:
        inferred = infer_roles(base['enemy_options'], overrides={'adc': enemy_adc, 'support': enemy_support})
        base['role_inference'] = inferred
        for role in ('adc', 'support'):
            base['enemy_' + role] = inferred['assignments'][role]['champion']
    for key in session.get("bans", []):
        champion = by_key.get(key) if type(key) is int else None
        if champion and champion not in base["bans"]:
            if champion in base["taken"]:
                base["warnings"].append("A champion is both picked and banned. The client state is inconsistent.")
                base["available"] = False
            base["bans"].append(champion)
    if auto_roles:
        base['notice'] = base['role_inference']['notice']
        if any(base['role_inference']['assignments'][r]['confidence'] in ('low', 'unknown') for r in ('adc', 'support')):
            base['notice'] += ' Ambiguous roles remain unresolved. You can manually assign any visible pick.'
    else:
        base["notice"] = "Confirmed picks loaded. Assign ADC and support from the visible enemy picks."
    return base
