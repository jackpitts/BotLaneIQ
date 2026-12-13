"""Synthetic chronology; no fixture describes a real account."""
import copy
import json
import unittest

from botlane.evaluation import evaluate_history
from test_personal_model import NOW, DAY_MS, observation


def history(count=60):
    return [observation(i, 'Caitlyn' if i % 2 == 0 else 'Jinx', age_days=count-i,
                        metrics={'cs_per_min': 8 if i % 2 == 0 else 6,
                                 'gold_diff_15': 400 if i % 2 == 0 else -400})
            for i in range(count)]


class EvaluationTests(unittest.TestCase):
    def test_chronological_split_compares_same_games_without_identifiers(self):
        result = evaluate_history(history(), now_ms=NOW, include_synthetic=True)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['training_matches'], 45)
        self.assertEqual(result['holdout_matches'], 15)
        self.assertEqual(result['evaluated_matches'], 15)
        self.assertLess(result['training_end_ms'], result['holdout_start_ms'])
        self.assertEqual({value['matches'] for value in result['methods'].values()}, {15})
        self.assertNotIn('SYNTHETIC_', json.dumps(result))
        self.assertNotIn('player_id', json.dumps(result))
        self.assertTrue(result['synthetic'])

    def test_holdout_outcome_and_metrics_cannot_change_training_predictions(self):
        rows = history()
        before = evaluate_history(rows, now_ms=NOW, include_synthetic=True)
        changed = copy.deepcopy(rows)
        for row in changed[45:]:
            row['win'] = not row['win']
            row['metrics'].update(cs_per_min=100, gold_diff_15=90000, kill_participation=1)
        after = evaluate_history(changed, now_ms=NOW, include_synthetic=True)
        for a, b in zip(before['champions'], after['champions']):
            self.assertEqual(a['frozen_personal_score'], b['frozen_personal_score'])
            for method in a['methods']:
                self.assertEqual(a['methods'][method]['mean_prediction'], b['methods'][method]['mean_prediction'])
        self.assertNotEqual(before['methods']['personal_model']['mean_observed'],
                            after['methods']['personal_model']['mean_observed'])

    def test_no_training_from_game_ending_after_first_holdout_starts(self):
        rows = history()
        rows[44]['end_ms'] = rows[45]['start_ms'] + 100
        rows[44]['duration_seconds'] = (rows[44]['end_ms'] - rows[44]['start_ms']) / 1000
        result = evaluate_history(rows, now_ms=NOW, include_synthetic=True)
        self.assertEqual(result['overlapping_matches_excluded'], 1)
        self.assertEqual(result['training_matches'], 44)
        self.assertLess(result['training_end_ms'], result['holdout_start_ms'])

    def test_new_champion_has_no_fabricated_historical_prediction(self):
        rows = history()
        for row in rows[45:]:
            row['champion'] = 'Ashe'
            row['champion_id'] = 22
        result = evaluate_history(rows, now_ms=NOW, include_synthetic=True)
        self.assertEqual(result['status'], 'insufficient')
        self.assertEqual(result['evaluated_matches'], 0)
        self.assertEqual(result['skipped_holdout']['champion_profile_unavailable_at_split'], 15)

    def test_missing_holdout_metrics_are_skipped_for_all_methods(self):
        rows = history()
        for row in rows[45:50]:
            row['metrics'] = {}
        result = evaluate_history(rows, now_ms=NOW, include_synthetic=True)
        self.assertEqual(result['evaluated_matches'], 10)
        self.assertEqual(result['skipped_holdout']['insufficient_comparable_metrics'], 5)
        self.assertEqual({value['matches'] for value in result['methods'].values()}, {10})

    def test_fewer_games_report_insufficient_without_fabricated_validation(self):
        result = evaluate_history(history(12), now_ms=NOW, include_synthetic=True)
        self.assertEqual(result['status'], 'insufficient')
        self.assertEqual(result['methods'], {})
        self.assertEqual(result['evaluated_matches'], 0)

    def test_determinism_duplicates_and_input_not_mutated(self):
        rows = history()
        original = copy.deepcopy(rows)
        first = evaluate_history(rows, now_ms=NOW, include_synthetic=True)
        reverse = evaluate_history(list(reversed(rows)), now_ms=NOW, include_synthetic=True)
        self.assertEqual(first, reverse)
        duplicate = evaluate_history(rows + copy.deepcopy(rows), now_ms=NOW, include_synthetic=True)
        self.assertEqual(first['methods'], duplicate['methods'])
        self.assertEqual(rows, original)

    def test_synthetic_history_excluded_from_real_validation_by_default(self):
        result = evaluate_history(history(), now_ms=NOW)
        self.assertEqual(result['included_matches'], 0)
        self.assertEqual(result['excluded']['synthetic'], 60)
        self.assertFalse(result['synthetic'])
        self.assertEqual(result['status'], 'insufficient')

    def test_future_observations_cannot_change_report(self):
        rows = history()
        future = observation(900, age_days=-1)
        before = evaluate_history(rows, now_ms=NOW, include_synthetic=True)
        after = evaluate_history(rows + [future], now_ms=NOW, include_synthetic=True)
        self.assertEqual(before['methods'], after['methods'])
        self.assertEqual(after['excluded']['future_or_in_progress'], 1)

    def test_invalid_configuration_rejected(self):
        for fraction in (True, 0, 0.6, float('nan'), '0.25'):
            with self.assertRaises(ValueError):
                evaluate_history([], now_ms=NOW, include_synthetic=True, holdout_fraction=fraction)
        for minimum in (True, 0, 11, 12.5):
            with self.assertRaises(ValueError):
                evaluate_history([], now_ms=NOW, include_synthetic=True, min_training_matches=minimum)


if __name__ == '__main__':
    unittest.main()
