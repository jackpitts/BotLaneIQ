"""Experimental personal performance summaries, using only a player's history.

No manual skill ratings, population percentiles, ELO estimates, or win forecasts.
See docs/personal-model.md for the deliberately limited reference population.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
import math
import statistics
from typing import Any


MODEL_VERSION = 'personal-relative-0.3.0'
DAY_MS = 86_400_000
HALF_LIFE_DAYS = 60.0
MIN_ROLE_MATCHES = 12
MIN_REFERENCE_VALUES = 8
MIN_SCORED_MATCHES = 5
SHRINKAGE_MATCHES = 8.0
CONFIDENCE_CAP = 0.65  # No calibrated external champion/patch/rank benchmark yet.

_METRICS = (
    'kda', 'kill_participation', 'cs_per_min', 'gold_per_min',
    'damage_share', 'damage_per_min', 'deaths_per_10', 'vision_per_min',
    'cc_per_min', 'healing_shielding_per_min', 'gold_diff_15',
    'cs_diff_15', 'xp_diff_15',
)
_FLOORS = {
    'cs_per_min': 1.0, 'gold_diff_15': 500.0,
    'kill_participation': 0.10, 'deaths_per_10': 0.65,
    'vision_per_min': 0.30,
}
_GROUPS = {
    'adc': [('lane', 'Corsia: gold a 15 minuti', 'gold_diff_15'),
            ('economy', 'Economia: farm', 'cs_per_min'),
            ('participation', 'Partecipazione e rischio', None),
            ('outcome', 'Risultati osservati', None)],
    'support': [('vision', 'Visione', 'vision_per_min'),
                ('participation', 'Partecipazione e rischio', None),
                ('outcome', 'Risultati osservati', None)],
}
_GENERAL_WARNING = (
    'Indice sperimentale relativo alla tua cronologia nello stesso ruolo. '
    'Non è un percentile, una probabilità di vittoria o un livello di abilità.'
)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _metric(row: dict, key: str) -> float | None:
    value = _number(row.get('metrics', {}).get(key))
    if value is None:
        return None
    if key in ('gold_diff_15', 'cs_diff_15', 'xp_diff_15'):
        return value
    if value < 0 or (key in ('kill_participation', 'damage_share') and value > 1):
        return None
    return value


def _mean(values: list[tuple[float, float]]) -> float | None:
    mass = sum(weight for _, weight in values)
    return sum(value * weight for value, weight in values) / mass if mass > 0 else None


def _effective(weights: list[float]) -> float:
    square_mass = sum(w * w for w in weights)
    return sum(weights) ** 2 / square_mass if square_mass else 0.0


def _weight(row: dict, now_ms: int) -> float:
    age = max(0.0, (now_ms - row['end_ms']) / DAY_MS)
    return math.exp2(-min(age / HALF_LIFE_DAYS, 1000.0))


def _round(value: float | None, places: int = 2) -> float | None:
    return round(value, places) if value is not None else None


def _weighted_quantile(values: list[tuple[float, float]], fraction: float) -> float | None:
    """Observed weighted quantile, not a confidence interval of the mean."""
    ordered = sorted((value, weight) for value, weight in values if weight > 0)
    mass = sum(weight for _, weight in ordered)
    if not mass:
        return None
    cumulative = 0.0
    for value, weight in ordered:
        cumulative += weight
        if cumulative >= fraction * mass:
            return value
    return ordered[-1][0]


def _normalize(observations: list[dict], queue: int, now_ms: int) -> tuple[list[dict], dict]:
    rejected: Counter = Counter()
    candidates: list[dict] = []
    if not isinstance(observations, list):
        raise ValueError('La cronologia deve essere una lista di osservazioni.')
    # Mixing accounts is a caller error, not another statistical grouping.
    player_ids = {row.get('player_id') for row in observations
                  if isinstance(row, dict) and row.get('player_id') is not None}
    if len(player_ids) > 1:
        raise ValueError('Calcolare un profilo per volta: la cronologia contiene più giocatori.')
    for original in observations:
        if not isinstance(original, dict):
            rejected['invalid_record'] += 1
            continue
        if original.get('queue') != queue:
            rejected['other_queue'] += 1
            continue
        if original.get('role') not in _GROUPS:
            rejected['other_or_unknown_role'] += 1
            continue
        start = _number(original.get('start_ms'))
        end = _number(original.get('end_ms'))
        duration = _number(original.get('duration_seconds'))
        if start is None or end is None or start <= 0 or end < start:
            rejected['invalid_time'] += 1
            continue
        if end > now_ms:
            rejected['future_or_in_progress'] += 1
            continue
        if duration is None or not 300 <= duration <= 86_400:
            rejected['invalid_or_short_duration'] += 1
            continue
        if not isinstance(original.get('match_id'), str) or not original['match_id']:
            rejected['missing_match_id'] += 1
            continue
        if not isinstance(original.get('champion'), str) or not original['champion'].strip():
            rejected['missing_champion'] += 1
            continue
        row = dict(original)
        row['metrics'] = dict(original['metrics']) if isinstance(original.get('metrics'), dict) else {}
        row['start_ms'], row['end_ms'] = int(start), int(end)
        row['patch'] = str(original.get('patch') or 'unknown')
        row['win'] = original.get('win') if type(original.get('win')) is bool else None
        candidates.append(row)
    # Keep one record per match. A better timeline can enrich an otherwise identical record.
    by_id: dict[str, list[dict]] = defaultdict(list)
    for row in candidates:
        by_id[row['match_id']].append(row)
    rows = []
    for group in by_id.values():
        signatures = {(r['champion'], r['role'], r['start_ms'], r['end_ms'],
                       r['duration_seconds'], r['patch'], r['win']) for r in group}
        conflicting_metrics = any(len({v for r in group if (v := _metric(r, key)) is not None}) > 1
                                  for key in _METRICS)
        champion_ids = {r.get('champion_id') for r in group if r.get('champion_id') is not None}
        if len(signatures) > 1 or conflicting_metrics or len(champion_ids) > 1:
            rejected['conflicting_match'] += len(group)
            continue
        group.sort(key=lambda r: sum(_metric(r, k) is not None for k in _METRICS), reverse=True)
        chosen = dict(group[0])
        chosen['metrics'] = dict(chosen['metrics'])
        chosen['synthetic'] = any(bool(r.get('synthetic')) for r in group)
        if champion_ids:
            chosen['champion_id'] = next(iter(champion_ids))
        for extra in group[1:]:
            for key in _METRICS:
                if _metric(chosen, key) is None and _metric(extra, key) is not None:
                    chosen['metrics'][key] = _metric(extra, key)
        rejected['duplicates'] += len(group) - 1
        rows.append(chosen)
    rows.sort(key=lambda r: (r['end_ms'], r['match_id']))
    return rows, dict(rejected)


class _Reference:
    def __init__(self, rows: list[dict], fallback: '_Reference | None' = None):
        self.rows = rows
        self.fallback = fallback
        self._stats: dict[str, tuple[float, float] | None] = {}
        outcomes = [int(r['win']) for r in rows if type(r['win']) is bool]
        self.win_rate = (sum(outcomes) / len(outcomes) if len(outcomes) >= MIN_REFERENCE_VALUES
                         else fallback.win_rate if fallback is not None else None)

    def stats(self, key: str) -> tuple[float, float] | None:
        if key not in self._stats:
            values = [v for r in self.rows if (v := _metric(r, key)) is not None]
            if len(values) < MIN_REFERENCE_VALUES:
                self._stats[key] = self.fallback.stats(key) if self.fallback is not None else None
            else:
                median = statistics.median(values)
                mad = statistics.median(abs(v - median) for v in values)
                self._stats[key] = (median, max(1.4826 * mad, _FLOORS[key]))
        return self._stats[key]

    def signal(self, row: dict, key: str, reverse: bool = False) -> float | None:
        value = _metric(row, key)
        if value is None:
            return None
        reference = self.stats(key)
        if reference is None:
            return None
        center, scale = reference
        z = (value - center) / scale
        return math.tanh((-z if reverse else z) / 2.0)


def _game_signals(row: dict, ref: _Reference) -> dict[str, tuple[float, float] | None]:
    result: dict[str, tuple[float, float] | None] = {}
    for key, _, metric_key in _GROUPS[row['role']]:
        if metric_key:
            signal = ref.signal(row, metric_key)
            result[key] = (signal, 1.0) if signal is not None else None
        elif key == 'outcome':
            # A personal deviation from this role's outcomes, not a population win estimate.
            result[key] = ((int(row['win']) - ref.win_rate), 1.0) if (
                type(row['win']) is bool and ref.win_rate is not None) else None
        else:
            participation = ref.signal(row, 'kill_participation')
            survival = ref.signal(row, 'deaths_per_10', reverse=True)
            if participation is None:
                result[key] = None
            else:
                # Fewer deaths alone must not reward disengaging from the team.
                if survival is not None and participation < 0:
                    survival = min(0.0, survival)
                # The pair is (mean signal among available inputs, fraction of budget).
                # Missing deaths use only the 0.7 participation budget, exactly once.
                result[key] = ((0.7 * participation + 0.3 * survival, 1.0)
                               if survival is not None else (participation, 0.7))
    return result


def _mastery_for(mastery: Any, champion_id: Any, champion: str, now_ms: int) -> dict | None:
    if mastery is None:
        return None
    entries = mastery
    if isinstance(entries, dict):
        entries = entries.get('entries', entries.get('data', entries))
        if isinstance(entries, dict):
            entry = entries.get(str(champion_id), entries.get(champion))
            entries = [entry] if isinstance(entry, dict) else list(entries.values())
    if not isinstance(entries, list):
        return None
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        observed_at = _number(entry.get('observed_at'))
        if observed_at is not None and observed_at > now_ms:
            continue  # Do not present today's snapshot as if it were known historically.
        same_id = champion_id is not None and str(entry.get('championId')) == str(champion_id)
        if same_id or entry.get('champion') == champion:
            return {key: entry.get(key) for key in (
                'championId', 'championPoints', 'championLevel', 'lastPlayTime', 'observed_at')}
    return None


def build_profiles(observations: list[dict], mastery: list | dict | None = None,
                   now_ms: int | None = None, queue: int = 420) -> dict:
    """Produce automatically computed, provisional profiles for one player.

    now_ms is an as-of cutoff, including only matches finished at/before it.
    Caller must not supply future population/rank snapshots as old observations.
    This function never consumes manual ratings or current mastery in its score.
    """
    if now_ms is None:
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    if type(now_ms) is not int or now_ms <= 0:
        raise ValueError('Il momento del calcolo deve essere un timestamp positivo in millisecondi.')
    if type(queue) is not int:
        raise ValueError('La coda deve essere un identificativo intero.')
    rows, excluded = _normalize(observations, queue, now_ms)
    roles: dict[str, list] = defaultdict(list)
    patches: dict[tuple[str, str], list] = defaultdict(list)
    grouped: dict[tuple[str, str], list] = defaultdict(list)
    for row in rows:
        roles[row['role']].append(row)
        patches[(row['role'], row['patch'])].append(row)
        grouped[(row['champion'], row['role'])].append(row)
    references = {('role', role): _Reference(rs) for role, rs in roles.items()}
    references.update({('patch', role, patch): _Reference(rs, references[('role', role)])
                       for (role, patch), rs in patches.items()
                       if patch != 'unknown' and len(rs) >= MIN_ROLE_MATCHES})
    profiles = []
    for (champion, role), matches in sorted(grouped.items()):
        n = len(matches)
        weights = [_weight(row, now_ms) for row in matches]
        total_mass = sum(weights)
        signals = []
        used_patch_reference = 0
        for row in matches:
            key = ('patch', role, row['patch'])
            ref = references.get(key)
            if ref is not None:
                used_patch_reference += 1
            else:
                ref = references[('role', role)]
            signals.append(_game_signals(row, ref))
        usable_indices = [i for i, groups in enumerate(signals)
                          if sum(value is not None for value in groups.values()) >= 3]
        eligible_weights = [weights[i] for i in usable_indices]
        neff = _effective(eligible_weights)
        components = []
        group_means = []
        for key, label, metric_key in _GROUPS[role]:
            values = [(signals[i][key][0], weights[i] * signals[i][key][1])
                      for i in range(n) if signals[i][key] is not None]
            mean_signal = _mean(values)
            coverage_mass = sum(weights[i] * signals[i][key][1] for i in range(n) if signals[i][key] is not None)
            raw_values = [(v, weights[i]) for i, row in enumerate(matches)
                          if metric_key and (v := _metric(row, metric_key)) is not None]
            if key == 'outcome':
                raw_values = [(float(row['win']), weights[i]) for i, row in enumerate(matches)
                              if type(row['win']) is bool]
            coverage = coverage_mass / total_mass if total_mass else 0.0
            group_means.append((mean_signal or 0.0) * coverage)
            components.append({
                'key': key, 'name': label, 'value': _round(_mean(raw_values), 4),
                'score': _round(50 + 35 * mean_signal) if mean_signal is not None else None,
                'coverage': _round(coverage, 4), 'matches': len(values),
                'effective_matches': _round(_effective([weight for _, weight in values])),
                'reference': 'cronologia personale, stesso ruolo; stessa patch quando sufficiente',
                'metric': metric_key,
                'budget': 1.0 / len(_GROUPS[role]),
                'raw_contribution_points': _round(35 * group_means[-1] / len(_GROUPS[role]), 4),
            })
        coverage = sum(c['coverage'] for c in components) / len(components)
        enough = (len(usable_indices) >= MIN_SCORED_MATCHES and
                  len(roles[role]) >= MIN_ROLE_MATCHES and neff >= 3.0)
        raw_score = 50 + 35 * sum(group_means) / len(group_means)
        shrinkage = neff / (neff + SHRINKAGE_MATCHES) if neff else 0.0
        score = _round(50 + (raw_score - 50) * shrinkage) if enough else None
        for component in components:
            component['contribution_points'] = (_round(component['raw_contribution_points'] * shrinkage, 4)
                                                 if enough else None)
        recency = total_mass / n
        role_evidence = min(1.0, len(roles[role]) / 30.0)
        confidence_value = (CONFIDENCE_CAP * neff / (neff + 15.0) * math.sqrt(recency) * coverage * role_evidence) if enough else 0.0
        confidence_value = min(CONFIDENCE_CAP, confidence_value)
        confidence = 'MEDIUM' if confidence_value >= 0.35 else 'LOW'
        last_played = max(row['end_ms'] for row in matches)
        days_since = (now_ms - last_played) / DAY_MS
        reasons = []
        if not enough:
            reasons.append('Campione o riferimento di ruolo sotto le soglie minime.')
        if neff < 30:
            reasons.append('Campione con poche osservazioni effettive dopo la ponderazione temporale.')
        if coverage < 0.99:
            reasons.append('Metriche o riferimenti incompleti riducono la copertura.')
        if recency < 0.70:
            reasons.append('Una parte rilevante delle partite è lontana nel tempo.')
        if role_evidence < 1:
            reasons.append('Il riferimento personale di ruolo ha meno di 30 partite.')
        reasons.append('Affidabilità limitata dal modello sperimentale, privo di benchmark esterno.')
        warnings = [_GENERAL_WARNING,
                    'Mancano riferimenti esterni per campione, matchup ed elo: le differenze naturali fra campioni non sono completamente corrette.']
        if len({r['champion'] for r in roles[role]}) == 1:
            warnings.append('Nel ruolo è presente un solo campione: il riferimento descrive soprattutto il tuo andamento abituale.')
        if not enough:
            warnings.append('Dati insufficienti: servono almeno 5 partite utilizzabili del campione, 12 nel ruolo e metriche comparabili. Nessun voto manuale richiesto.')
        if coverage < 0.99:
            warnings.append('Alcune metriche o riferimenti mancano: non sono convertiti in zero e il peso mancante resta neutro.')
        if used_patch_reference < n:
            warnings.append('Parte dello storico usa un riferimento personale che comprende patch diverse.')
        if days_since > 60:
            warnings.append('Nessuna partita recente con questo campione: l’attualità della stima è limitata.')
        synthetic = any(bool(row.get('synthetic')) for row in matches)
        if synthetic:
            warnings.append('Contiene dati sintetici di collaudo: non è una valutazione reale del giocatore.')
        per_game = []
        for i in usable_indices:
            s = sum((value[0] * value[1]) if value is not None else 0.0 for value in signals[i].values())
            per_game.append((50 + 35 * s / len(_GROUPS[role]), weights[i], matches[i]['end_ms']))
        avg = _mean([(v, w) for v, w, _ in per_game])
        variance = _mean([((v - avg) ** 2, w) for v, w, _ in per_game]) if avg is not None else None
        recent = [(v, w) for v, w, t in per_game if now_ms - t <= 30 * DAY_MS]
        earlier = [(v, w) for v, w, t in per_game if 30 * DAY_MS < now_ms - t <= 120 * DAY_MS]
        trend_delta = (_mean(recent) - _mean(earlier)) if len(recent) >= 5 and len(earlier) >= 5 else None
        metrics = {}
        for key in _METRICS:
            values = [(v, weights[i]) for i, row in enumerate(matches) if (v := _metric(row, key)) is not None]
            metrics[key] = {'value': _round(_mean(values), 4), 'matches': len(values),
                            'scored': key in ('gold_diff_15', 'cs_per_min') if role == 'adc' else key == 'vision_per_min'}
            if key in ('kill_participation', 'deaths_per_10'):
                metrics[key]['scored'] = True
        champ_id = next((r.get('champion_id') for r in reversed(matches) if r.get('champion_id') is not None), None)
        required_metrics = (('gold_diff_15', 'cs_per_min', 'kill_participation', 'deaths_per_10')
                            if role == 'adc' else ('vision_per_min', 'kill_participation', 'deaths_per_10'))
        lower = _weighted_quantile([(v, w) for v, w, _ in per_game], 0.10)
        upper = _weighted_quantile([(v, w) for v, w, _ in per_game], 0.90)
        profiles.append({
            'champion': champion, 'champion_id': champ_id, 'role': role,
            'score': score, 'status': 'provisional' if enough else 'insufficient',
            'confidence': confidence, 'confidence_value': _round(confidence_value, 4),
            'matches': n, 'scored_matches': len(usable_indices), 'effective_matches': _round(neff),
            'first_played_ms': min(r['start_ms'] for r in matches), 'last_played_ms': last_played,
            'recent_matches_30d': sum(now_ms - r['end_ms'] <= 30 * DAY_MS for r in matches),
            'coverage': _round(coverage, 4),
            'freshness': {'days_since_last': _round(days_since, 1), 'recency_weight': _round(recency, 4)},
            'components': components, 'metrics': metrics,
            'score_breakdown': {
                'baseline': 50.0, 'unregularized_score': _round(raw_score, 4),
                'shrinkage_factor': _round(shrinkage, 6),
                'score': score,
                'interpretation': '50 indica il riferimento della tua cronologia. I contributi sono ridotti quando il campione ha poche osservazioni effettive.',
            },
            'reliability': {
                'kind': 'heuristic_evidence_support', 'calibrated_probability': False,
                'model_cap': CONFIDENCE_CAP,
                'sample_factor': _round(neff / (neff + 15.0), 6),
                'freshness_factor': _round(math.sqrt(recency), 6),
                'coverage_factor': _round(coverage, 6),
                'role_reference_factor': _round(role_evidence, 6),
                'threshold_met': enough, 'reasons': reasons,
            },
            'data_quality': {
                'role_reference_matches': len(roles[role]),
                'role_reference_champions': len({r['champion'] for r in roles[role]}),
                'patch_reference_matches': used_patch_reference,
                'cross_patch_reference_matches': n - used_patch_reference,
                'missing_metric_matches': {key: n - metrics[key]['matches'] for key in required_metrics},
                'missing_outcome_matches': sum(type(row['win']) is not bool for row in matches),
                'recent_matches_90d': sum(now_ms - row['end_ms'] <= 90 * DAY_MS for row in matches),
                'recent_matches_365d': sum(now_ms - row['end_ms'] <= 365 * DAY_MS for row in matches),
            },
            'consistency': {'observed_score_std': _round(math.sqrt(variance)) if variance is not None else None,
                            'matches': len(per_game),
                            'observed_p10': _round(lower), 'observed_p90': _round(upper),
                            'interpretation': 'Dispersione descrittiva delle partite osservate; non è un intervallo di confidenza del voto né una previsione.'},
            'trend': {'delta_points': _round(trend_delta), 'recent_matches': len(recent), 'previous_matches': len(earlier),
                      'interpretation': 'Confronto descrittivo 30 giorni / 31–120 giorni; non è una prova di miglioramento.'},
            'mastery_context': _mastery_for(mastery, champ_id, champion, now_ms),
            'warnings': warnings,
            'suggested_pool': sum(now_ms - r['end_ms'] <= 90 * DAY_MS for r in matches) >= 3,
            'synthetic': synthetic, 'patches': sorted({r['patch'] for r in matches}),
            'model_version': MODEL_VERSION,
        })
    return {'profiles': profiles, 'model_version': MODEL_VERSION, 'generated_at_ms': now_ms,
            'queue': queue, 'notice': _GENERAL_WARNING, 'included_matches': len(rows),
            'excluded': excluded, 'synthetic': any(p['synthetic'] for p in profiles),
            'reference': 'own_player_history_role_patch_where_available',
            'limitations': ['Nessun benchmark esterno per campione o rango.',
                            'Pesi e soglie sperimentali, non appresi o calibrati su partite reali.',
                            'La maestria ufficiale è descrittiva e non modifica il voto.']}
