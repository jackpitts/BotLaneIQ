"""Synthetic observations only. These fixtures are never bundled as user history."""
import copy
import math
import unittest

from botlane.personal_model import build_profiles, DAY_MS, MODEL_VERSION


NOW = 1_800_000_000_000


def observation(index, champion='Caitlyn', role='adc', *, age_days=2,
                queue=420, win=None, metrics=None, player_id='synthetic-player'):
    end = NOW - int(age_days * DAY_MS) - index * 1000
    base = {
        'kda': 3.0, 'kill_participation': 0.55, 'cs_per_min': 7.0,
        'gold_per_min': 390.0, 'damage_share': 0.25, 'damage_per_min': 600.0,
        'deaths_per_10': 1.3, 'vision_per_min': 0.7 if role == 'adc' else 1.5,
        'cc_per_min': 0.8, 'healing_shielding_per_min': 100.0,
        'gold_diff_15': 0.0, 'cs_diff_15': 0.0, 'xp_diff_15': 0.0,
    }
    if metrics is not None:
        base.update(metrics)
    return {'match_id': f'SYNTHETIC_{index}', 'player_id': player_id,
            'champion': champion, 'champion_id': 51 if champion == 'Caitlyn' else 222,
            'role': role, 'queue': queue, 'patch': '16.24', 'platform': 'EUW1',
            'start_ms': end - 1800000, 'end_ms': end, 'duration_seconds': 1800,
            'win': index % 2 == 0 if win is None else win, 'metrics': base,
            'synthetic': True}


def profile(result, champion='Caitlyn', role='adc'):
    return next(x for x in result['profiles'] if x['champion'] == champion and x['role'] == role)


class PersonalModelTests(unittest.TestCase):
    def test_conflicting_metrics_reject_match_independent_of_input_order(self):
        rows = [observation(i) for i in range(20)]
        conflict = copy.deepcopy(rows[0])
        conflict['metrics']['cs_per_min'] = 8.0
        a = build_profiles(rows + [conflict], now_ms=NOW)
        b = build_profiles([conflict] + list(reversed(rows)), now_ms=NOW)
        self.assertEqual(a, b)
        self.assertEqual(a['excluded']['conflicting_match'], 2)
        self.assertEqual(a['included_matches'], 19)

    def test_duplicate_enrichment_cannot_erase_synthetic_provenance(self):
        rows = [observation(i) for i in range(20)]
        real_marked = copy.deepcopy(rows)
        for row in real_marked:
            row['synthetic'] = False
        result = build_profiles(real_marked + rows, now_ms=NOW)
        self.assertTrue(profile(result)['synthetic'])

    def test_missing_death_metric_uses_participation_budget_once(self):
        from botlane.personal_model import _game_signals, _Reference
        reference = _Reference([observation(i) for i in range(20)])
        partial = observation(30, metrics={'kill_participation': 0.75, 'deaths_per_10': None})
        signal, coverage = _game_signals(partial, reference)['participation']
        expected = 0.7 * math.tanh((0.75 - 0.55) / 0.1 / 2)
        self.assertAlmostEqual(signal * coverage, expected)
        self.assertEqual(coverage, 0.7)

    def test_sparse_patch_metric_falls_back_to_available_role_reference(self):
        rows = [observation(i, age_days=30, metrics={'gold_diff_15': 0}) for i in range(20)]
        for row in rows:
            row['patch'] = '16.23'
        recent = [observation(100+i, age_days=2, metrics={'gold_diff_15': None}) for i in range(12)]
        recent[0]['metrics']['gold_diff_15'] = 500
        p = profile(build_profiles(rows + recent, now_ms=NOW))
        lane = next(component for component in p['components'] if component['key'] == 'lane')
        self.assertEqual(lane['matches'], 21)
        self.assertGreater(lane['raw_contribution_points'], 0)

    def test_score_explanation_reconstructs_final_score(self):
        rows = ([observation(i, metrics={'cs_per_min': 8.5, 'kill_participation': 0.7}) for i in range(20)] +
                [observation(100+i, 'Jinx', metrics={'cs_per_min': 5.5, 'kill_participation': 0.4}) for i in range(20)])
        p = profile(build_profiles(rows, now_ms=NOW))
        contribution_sum = sum(c['contribution_points'] for c in p['components'])
        self.assertAlmostEqual(50 + contribution_sum, p['score'], delta=0.006)
        self.assertFalse(p['reliability']['calibrated_probability'])
        self.assertTrue(p['reliability']['reasons'])
        self.assertEqual(p['data_quality']['role_reference_matches'], 40)

    def test_observed_variability_is_not_a_mean_confidence_interval(self):
        rows = [observation(i, metrics={'cs_per_min': 5 + i % 5}) for i in range(30)]
        p = profile(build_profiles(rows, now_ms=NOW))
        self.assertLessEqual(p['consistency']['observed_p10'], p['consistency']['observed_p90'])
        self.assertIn('non è un intervallo di confidenza', p['consistency']['interpretation'])

    def test_empty_history_is_not_a_zero_score(self):
        result = build_profiles([], now_ms=NOW)
        self.assertEqual(result['profiles'], [])
        self.assertEqual(result['included_matches'], 0)
        self.assertEqual(result['model_version'], MODEL_VERSION)

    def test_four_games_do_not_generate_a_skill_rating(self):
        rows = [observation(i, win=True) for i in range(4)]
        p = profile(build_profiles(rows, now_ms=NOW))
        self.assertIsNone(p['score'])
        self.assertEqual(p['status'], 'insufficient')
        self.assertEqual(p['matches'], 4)
        self.assertTrue(p['suggested_pool'])  # Pool experience is not a skill score.

    def test_role_reference_requires_twelve_games(self):
        p = profile(build_profiles([observation(i) for i in range(11)], now_ms=NOW))
        self.assertIsNone(p['score'])

    def test_scores_are_provisional_even_with_many_observations(self):
        p = profile(build_profiles([observation(i) for i in range(80)], now_ms=NOW))
        self.assertIsNotNone(p['score'])
        self.assertEqual(p['status'], 'provisional')
        self.assertIn(p['confidence'], ('LOW', 'MEDIUM'))
        self.assertLessEqual(p['confidence_value'], 0.65)
        self.assertEqual(p['matches'], 80)
        self.assertTrue(p['synthetic'])

    def test_stronger_observable_champion_can_rank_higher_in_same_role(self):
        rows = []
        for i in range(30):
            rows.append(observation(i, 'Caitlyn', metrics={'cs_per_min': 8.5, 'gold_diff_15': 600,
                                                         'kill_participation': 0.7}, win=i % 3 != 0))
            rows.append(observation(100+i, 'Jinx', metrics={'cs_per_min': 5.5, 'gold_diff_15': -600,
                                                          'kill_participation': 0.4}, win=i % 3 == 0))
        result = build_profiles(rows, now_ms=NOW)
        self.assertGreater(profile(result)['score'], profile(result, 'Jinx')['score'])

    def test_support_is_not_penalized_for_zero_cs_or_low_damage(self):
        rows = [observation(i, role='support') for i in range(40)]
        before = profile(build_profiles(rows, now_ms=NOW), role='support')
        for row in rows:
            row['metrics'].update(cs_per_min=0, gold_per_min=100, damage_per_min=0, damage_share=0)
        after = profile(build_profiles(rows, now_ms=NOW), role='support')
        self.assertEqual(before['score'], after['score'])
        self.assertEqual(before['confidence_value'], after['confidence_value'])
        self.assertFalse(after['metrics']['cs_per_min']['scored'])
        self.assertFalse(after['metrics']['damage_per_min']['scored'])

    def test_kda_and_raw_damage_do_not_duplicate_participation_score(self):
        rows = [observation(i) for i in range(30)]
        before = profile(build_profiles(rows, now_ms=NOW))
        for row in rows:
            row['metrics'].update(kda=9999, damage_per_min=99999, damage_share=0.99,
                                  cc_per_min=99, healing_shielding_per_min=99999)
        after = profile(build_profiles(rows, now_ms=NOW))
        self.assertEqual(before['score'], after['score'])
        self.assertEqual(before['confidence_value'], after['confidence_value'])

    def test_riot_mastery_is_context_only(self):
        rows = [observation(i) for i in range(30)]
        before = profile(build_profiles(rows, now_ms=NOW))
        mastery = [{'championId': 51, 'championLevel': 900, 'championPoints': 99_999_999,
                    'lastPlayTime': NOW-1000}]
        after = profile(build_profiles(rows, mastery, now_ms=NOW))
        self.assertEqual(before['score'], after['score'])
        self.assertEqual(before['confidence_value'], after['confidence_value'])
        self.assertEqual(after['mastery_context']['championPoints'], 99_999_999)

    def test_missing_lane_metric_stays_absent_and_reduces_coverage(self):
        rows = [observation(i) for i in range(30)]
        complete = profile(build_profiles(rows, now_ms=NOW))
        for row in rows:
            row['metrics']['gold_diff_15'] = None
        partial = profile(build_profiles(rows, now_ms=NOW))
        lane = next(x for x in partial['components'] if x['key'] == 'lane')
        self.assertIsNone(lane['value'])
        self.assertIsNone(lane['score'])
        self.assertEqual(lane['coverage'], 0)
        self.assertLess(partial['confidence_value'], complete['confidence_value'])
        self.assertIsNotNone(partial['score'])  # Three remaining independent dimensions.

    def test_future_mastery_snapshot_is_not_presented_as_past_evidence(self):
        rows = [observation(i, age_days=10) for i in range(30)]
        snapshot = [{'championId': 51, 'championPoints': 50000, 'observed_at': NOW}]
        p = profile(build_profiles(rows, snapshot, now_ms=NOW-5*DAY_MS))
        self.assertIsNone(p['mastery_context'])

    def test_one_outlier_does_not_overwhelm_a_long_history(self):
        rows = [observation(i) for i in range(80)]
        before = profile(build_profiles(rows, now_ms=NOW))
        outlier = observation(100, metrics={'cs_per_min': 100, 'gold_diff_15': 50000,
                                           'kill_participation': 1, 'deaths_per_10': 0}, win=True)
        after = profile(build_profiles(rows+[outlier], now_ms=NOW))
        self.assertLess(abs(after['score']-before['score']), 3)

    def test_win_and_kda_alone_are_not_enough(self):
        rows = [observation(i) for i in range(30)]
        for row in rows:
            row['metrics'] = {'kda': 4.0}
        p = profile(build_profiles(rows, now_ms=NOW))
        self.assertIsNone(p['score'])
        self.assertEqual(p['scored_matches'], 0)

    def test_nan_infinity_and_invalid_ratios_are_missing(self):
        rows = [observation(i, metrics={'gold_diff_15': math.nan, 'cs_per_min': math.inf,
                                       'kill_participation': 8, 'vision_per_min': -1}) for i in range(20)]
        p = profile(build_profiles(rows, now_ms=NOW))
        self.assertIsNone(p['score'])
        self.assertIsNone(p['metrics']['kill_participation']['value'])

    def test_future_wrong_queue_and_unknown_roles_are_excluded(self):
        base = [observation(i) for i in range(20)]
        expected = build_profiles(base, now_ms=NOW)
        polluted = base + [observation(100, age_days=-1), observation(101, queue=440),
                           observation(102, role='unknown')]
        actual = build_profiles(polluted, now_ms=NOW)
        self.assertEqual(expected['profiles'], actual['profiles'])
        self.assertEqual(actual['excluded']['future_or_in_progress'], 1)
        self.assertEqual(actual['excluded']['other_queue'], 1)
        self.assertEqual(actual['excluded']['other_or_unknown_role'], 1)

    def test_missing_timestamp_is_excluded_not_assumed_old(self):
        rows = [observation(i) for i in range(20)]
        rows[0]['end_ms'] = None
        result = build_profiles(rows, now_ms=NOW)
        self.assertEqual(result['included_matches'], 19)
        self.assertEqual(result['excluded']['invalid_time'], 1)

    def test_duplicate_matches_do_not_inflate_evidence(self):
        rows = [observation(i) for i in range(20)]
        expected = build_profiles(rows, now_ms=NOW)
        actual = build_profiles(rows + copy.deepcopy(rows), now_ms=NOW)
        self.assertEqual(expected['profiles'], actual['profiles'])
        self.assertEqual(actual['excluded']['duplicates'], 20)

    def test_later_timeline_can_enrich_duplicate(self):
        rows = [observation(i) for i in range(20)]
        expected = build_profiles(rows, now_ms=NOW)
        poorer = copy.deepcopy(rows)
        for row in poorer:
            row['metrics']['gold_diff_15'] = None
        enriched = build_profiles(poorer + rows, now_ms=NOW)
        self.assertEqual(expected['profiles'], enriched['profiles'])

    def test_conflicting_duplicates_are_not_silently_merged(self):
        rows = [observation(i) for i in range(20)]
        conflict = copy.deepcopy(rows[0])
        conflict['champion'] = 'Jinx'
        result = build_profiles(rows+[conflict], now_ms=NOW)
        self.assertEqual(result['included_matches'], 19)
        self.assertEqual(result['excluded']['conflicting_match'], 2)

    def test_champion_roles_are_separate(self):
        rows = [observation(i) for i in range(20)] + [observation(100+i, role='support') for i in range(20)]
        result = build_profiles(rows, now_ms=NOW)
        self.assertEqual(len(result['profiles']), 2)
        self.assertEqual(profile(result)['matches'], 20)
        self.assertEqual(profile(result, role='support')['matches'], 20)

    def test_two_accounts_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'più giocatori'):
            build_profiles([observation(0), observation(1, player_id='another-player')], now_ms=NOW)

    def test_old_history_lowers_current_confidence_not_raw_performance(self):
        recent = [observation(i, age_days=2) for i in range(40)]
        old = [observation(i, age_days=302) for i in range(40)]
        a = profile(build_profiles(recent, now_ms=NOW))
        b = profile(build_profiles(old, now_ms=NOW))
        self.assertEqual(a['score'], b['score'])
        self.assertGreater(a['confidence_value'], b['confidence_value'])
        self.assertTrue(a['suggested_pool'])
        self.assertFalse(b['suggested_pool'])

    def test_game_volume_has_no_free_positive_skill_bonus(self):
        few = profile(build_profiles([observation(i) for i in range(20)], now_ms=NOW))
        many = profile(build_profiles([observation(i) for i in range(100)], now_ms=NOW))
        self.assertAlmostEqual(few['score'], 50, places=2)
        self.assertAlmostEqual(many['score'], 50, places=2)
        self.assertGreater(many['confidence_value'], few['confidence_value'])

    def test_deterministic_without_mutating_input(self):
        rows = [observation(i) for i in range(20)]
        preserved = copy.deepcopy(rows)
        first = build_profiles(rows, now_ms=NOW)
        second = build_profiles(list(reversed(rows)), now_ms=NOW)
        self.assertEqual(first, second)
        self.assertEqual(rows, preserved)

    def test_post_cutoff_match_cannot_change_retrospective_profile(self):
        rows = [observation(i, age_days=10) for i in range(20)]
        cutoff = NOW - 5 * DAY_MS
        a = build_profiles(rows, now_ms=cutoff)
        b = build_profiles(rows+[observation(200, age_days=1, win=True,
                                               metrics={'cs_per_min': 30})], now_ms=cutoff)
        self.assertEqual(a['profiles'], b['profiles'])

    def test_asof_and_queue_arguments_are_validated(self):
        for now in (0, -1, True, 1.5):
            with self.assertRaises(ValueError):
                build_profiles([], now_ms=now)
        with self.assertRaises(ValueError):
            build_profiles([], now_ms=NOW, queue=True)

    def test_support_without_vision_keeps_score_unknown(self):
        rows = [observation(i, role='support', metrics={'vision_per_min': None}) for i in range(30)]
        p = profile(build_profiles(rows, now_ms=NOW), role='support')
        self.assertIsNone(p['score'])


if __name__ == '__main__':
    unittest.main()
