"""Chronological, descriptive checks of the personal index.

This compares a frozen historical index with later observable game indices.
It does not estimate wins, rank, causal champion advantages or draft utility.
The holdout never contributes to a reference, a weight or a prediction.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
import math
import statistics

from .personal_model import (MODEL_VERSION, MIN_ROLE_MATCHES, _GROUPS, _Reference,
                             _game_signals, _normalize, build_profiles)


EVALUATION_VERSION = 'chronological-descriptive-0.3.0'


def _references(rows: list[dict]) -> dict:
    roles: dict[str, list] = defaultdict(list)
    patches: dict[tuple[str, str], list] = defaultdict(list)
    for row in rows:
        roles[row['role']].append(row)
        patches[(row['role'], row['patch'])].append(row)
    refs = {('role', role): _Reference(rs) for role, rs in roles.items()}
    refs.update({('patch', role, patch): _Reference(rs, refs[('role', role)])
                 for (role, patch), rs in patches.items()
                 if patch != 'unknown' and len(rs) >= MIN_ROLE_MATCHES})
    return refs


def _observable_score(row: dict, refs: dict) -> float | None:
    reference = refs.get(('patch', row['role'], row['patch'])) or refs.get(('role', row['role']))
    if reference is None:
        return None
    signals = _game_signals(row, reference)
    if sum(value is not None for value in signals.values()) < 3:
        return None
    return 50.0 + 35.0 * sum(value[0] * value[1] if value is not None else 0.0
                             for value in signals.values()) / len(_GROUPS[row['role']])


def _summary(samples: list[tuple[float, float]]) -> dict:
    """Each sample is (frozen prediction, subsequently observed index)."""
    if not samples:
        return {'matches': 0, 'mae_points': None, 'rmse_points': None,
                'mean_prediction': None, 'mean_observed': None, 'bias_points': None}
    errors = [prediction - observed for prediction, observed in samples]
    return {
        'matches': len(samples),
        'mae_points': round(statistics.mean(abs(error) for error in errors), 4),
        'rmse_points': round(math.sqrt(statistics.mean(error * error for error in errors)), 4),
        'mean_prediction': round(statistics.mean(prediction for prediction, _ in samples), 4),
        'mean_observed': round(statistics.mean(observed for _, observed in samples), 4),
        'bias_points': round(statistics.mean(errors), 4),
    }


def evaluate_history(observations: list[dict], now_ms: int | None = None, queue: int = 420,
                     holdout_fraction: float = 0.25, min_training_matches: int = 24,
                     include_synthetic: bool = False) -> dict:
    """Freeze one chronological training period and evaluate the later period.

    Start/end timestamps create a strict separation: training games must have
    ended before the earliest held-out game starts. Overlapping records are not
    silently moved into the training set. All methods use the same test games.
    The returned report contains no player identifiers or match identifiers.
    """
    if now_ms is None:
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    if type(now_ms) is not int or now_ms <= 0:
        raise ValueError('Il momento del calcolo deve essere un timestamp positivo in millisecondi.')
    if type(queue) is not int:
        raise ValueError('La coda deve essere un identificativo intero.')
    if isinstance(holdout_fraction, bool) or not isinstance(holdout_fraction, (int, float)) or not 0.1 <= holdout_fraction <= 0.5:
        raise ValueError('La quota di verifica deve essere fra 0,1 e 0,5.')
    if type(min_training_matches) is not int or min_training_matches < MIN_ROLE_MATCHES:
        raise ValueError('Il training deve contenere almeno 12 partite.')
    if type(include_synthetic) is not bool:
        raise ValueError('include_synthetic deve essere booleano.')
    rows, excluded = _normalize(observations, queue, now_ms)
    if not include_synthetic:
        synthetic_count = sum(bool(row.get('synthetic')) for row in rows)
        if synthetic_count:
            excluded['synthetic'] = synthetic_count
        rows = [row for row in rows if not row.get('synthetic')]
    result = {
        'evaluation_version': EVALUATION_VERSION, 'model_version': MODEL_VERSION,
        'generated_at_ms': now_ms, 'queue': queue, 'status': 'insufficient',
        'included_matches': len(rows), 'excluded': excluded,
        'holdout_fraction_requested': holdout_fraction,
        'minimum_training_matches': min_training_matches,
        'training_matches': 0, 'holdout_matches': 0, 'evaluated_matches': 0,
        'overlapping_matches_excluded': 0, 'skipped_holdout': {},
        'split_ms': None, 'training_end_ms': None, 'holdout_start_ms': None,
        'methods': {}, 'champions': [],
        'synthetic': any(bool(row.get('synthetic')) for row in rows),
        'target': 'Indice descrittivo della partita successiva, normalizzato solo con dati precedenti.',
        'notice': 'Verifica temporale descrittiva. Non misura probabilità di vittoria, qualità del draft o vantaggio causale del campione.',
        'limitations': [
            'Un solo intervallo di verifica, non una validazione generale.',
            'Campione di un singolo giocatore; scelte dei campioni e avversari non casuali.',
            'Il target usa le stesse famiglie di metriche del modello: verifica stabilità temporale, non una verità esterna sull’abilità.',
            'Le partite e i riferimenti del periodo di verifica non modificano i parametri del modello.',
        ],
    }
    if len(rows) < min_training_matches + 5:
        result['reason'] = 'Cronologia insufficiente per separare training e almeno cinque partite successive.'
        return result
    first_holdout_index = int(len(rows) * (1.0 - holdout_fraction))
    split_ms = rows[first_holdout_index]['start_ms']
    training = [row for row in rows if row['end_ms'] < split_ms]
    holdout = [row for row in rows if row['start_ms'] >= split_ms]
    result.update(
        split_ms=split_ms, training_matches=len(training), holdout_matches=len(holdout),
        training_end_ms=max((row['end_ms'] for row in training), default=None),
        holdout_start_ms=min((row['start_ms'] for row in holdout), default=None),
        overlapping_matches_excluded=len(rows) - len(training) - len(holdout),
    )
    if len(training) < min_training_matches or len(holdout) < 5:
        result['reason'] = 'Training o periodo successivo troppo piccolo dopo la separazione temporale.'
        return result
    refs = _references(training)
    profiles = build_profiles(training, now_ms=split_ms - 1, queue=queue)
    predictions = {(p['champion'], p['role']): p['score'] for p in profiles['profiles']}
    baseline_values: dict[tuple[str, str], list] = defaultdict(list)
    for row in training:
        score = _observable_score(row, refs)
        if score is not None:
            baseline_values[(row['champion'], row['role'])].append(score)
    methods = ('personal_model', 'neutral_50', 'champion_historical_mean')
    samples: dict[str, list] = {method: [] for method in methods}
    per_champion: dict[tuple[str, str], dict[str, list]] = defaultdict(lambda: {method: [] for method in methods})
    skipped: Counter = Counter()
    for row in holdout:
        key = (row['champion'], row['role'])
        prediction = predictions.get(key)
        if prediction is None:
            skipped['champion_profile_unavailable_at_split'] += 1
            continue
        target = _observable_score(row, refs)
        if target is None:
            skipped['insufficient_comparable_metrics'] += 1
            continue
        if not baseline_values[key]:
            skipped['historical_baseline_unavailable'] += 1
            continue
        values = (prediction, 50.0, statistics.mean(baseline_values[key]))
        for method, value in zip(methods, values):
            pair = (value, target)
            samples[method].append(pair)
            per_champion[key][method].append(pair)
    result['skipped_holdout'] = dict(skipped)
    result['evaluated_matches'] = len(samples['personal_model'])
    result['methods'] = {method: _summary(samples[method]) for method in methods}
    result['champions'] = [
        {'champion': champion, 'role': role,
         'training_matches': sum(row['champion'] == champion and row['role'] == role for row in training),
         'frozen_personal_score': predictions[(champion, role)],
         'methods': {method: _summary(values[method]) for method in methods}}
        for (champion, role), values in sorted(per_champion.items())
    ]
    if result['evaluated_matches'] >= 5:
        result['status'] = 'completed'
    else:
        result['reason'] = 'Meno di cinque partite del periodo successivo hanno un profilo storico e metriche comparabili.'
    return result
