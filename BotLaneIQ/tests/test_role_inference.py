"""Behavioral safety fixtures, not a labeled-game accuracy evaluation."""
from copy import deepcopy
from itertools import permutations
import json
from pathlib import Path
import unittest

from botlane.role_inference import infer_roles, load_priors, validate_priors


class RoleInferenceTests(unittest.TestCase):
    def test_explicit_catalogue_covers_official_ids_and_is_not_a_frequency_table(self):
        data = load_priors()
        official = json.loads((Path(__file__).resolve().parents[1] / 'data/champions_official.json').read_text())
        self.assertEqual(set(data['champions']), {c['id'] for c in official['champions']})
        self.assertEqual(data['champion_count'], len(data['champions']))
        self.assertEqual(data['kind'], 'editorial_compatibility')
        self.assertFalse(data['calibrated'])
        self.assertIsNone(data['validated_patch'])

    def test_complete_composition_finds_both_bot_champions(self):
        result = infer_roles(['Darius', 'LeeSin', 'Ahri', 'Caitlyn', 'Lux'])
        self.assertTrue(result['complete'])
        self.assertEqual(result['visible_count'], 5)
        self.assertEqual(result['compatible_assignments'], 120)
        self.assertEqual(result['assignments']['adc']['champion'], 'Caitlyn')
        self.assertEqual(result['assignments']['support']['champion'], 'Lux')
        self.assertEqual(result['assignments']['support']['confidence'], 'high')
        self.assertFalse(result['calibrated'])

    def test_partial_draft_does_not_assume_lux_is_support(self):
        result = infer_roles(['Caitlyn', 'Lux'])
        self.assertEqual(result['assignments']['adc']['champion'], 'Caitlyn')
        self.assertEqual(result['assignments']['adc']['confidence'], 'medium')
        self.assertIsNone(result['assignments']['support']['champion'])
        self.assertEqual(result['assignments']['support']['suggested_champion'], 'Lux')
        self.assertEqual(result['assignments']['support']['confidence'], 'low')

    def test_new_mid_pick_resolves_previous_support_ambiguity(self):
        before = infer_roles(['Caitlyn', 'Lux'])
        after = infer_roles(['Caitlyn', 'Lux', 'Ahri'])
        self.assertIsNone(before['assignments']['support']['champion'])
        self.assertEqual(after['assignments']['support']['champion'], 'Lux')
        self.assertGreater(after['assignments']['support']['stability_index'], before['assignments']['support']['stability_index'])
        self.assertLessEqual(after['assignments']['support']['stability_index'], 70)

    def test_all_five_picks_disambiguate_adc_top_flex(self):
        result = infer_roles(['Lucian', 'Vayne', 'Ahri', 'LeeSin', 'Thresh'])
        self.assertEqual(result['hypothesis']['top'], 'Vayne')
        self.assertEqual(result['assignments']['adc']['champion'], 'Lucian')
        self.assertEqual(result['assignments']['support']['champion'], 'Thresh')

    def test_apc_is_recognized_from_complete_composition(self):
        result = infer_roles(['Darius', 'LeeSin', 'Hwei', 'Ziggs', 'Nautilus'])
        self.assertEqual(result['assignments']['adc']['champion'], 'Ziggs')
        self.assertEqual(result['assignments']['support']['champion'], 'Nautilus')

    def test_senna_tahm_does_not_claim_to_know_farming_assignment(self):
        result = infer_roles(['Darius', 'LeeSin', 'Ahri', 'Senna', 'TahmKench'])
        self.assertIsNone(result['assignments']['adc']['champion'])
        self.assertIsNone(result['assignments']['support']['champion'])
        self.assertEqual(result['assignments']['adc']['confidence'], 'low')

    def test_senna_pyke_is_plausible_with_qualified_senna_role(self):
        result = infer_roles(['Darius', 'LeeSin', 'Ahri', 'Senna', 'Pyke'])
        self.assertEqual(result['assignments']['adc']['champion'], 'Senna')
        self.assertEqual(result['assignments']['support']['champion'], 'Pyke')
        self.assertEqual(result['assignments']['adc']['confidence'], 'medium')
        self.assertIn('farmerà', result['assignments']['adc']['reason'])

    def test_manual_assignment_constrains_other_role_without_labeling_it_manual(self):
        result = infer_roles(['Darius', 'LeeSin', 'Ahri', 'Senna', 'TahmKench'], overrides={'adc': 'Senna'})
        self.assertEqual(result['assignments']['adc']['confidence'], 'manual')
        self.assertIsNone(result['assignments']['adc']['stability_index'])
        self.assertEqual(result['assignments']['support']['champion'], 'TahmKench')
        self.assertNotEqual(result['assignments']['support']['confidence'], 'manual')

    def test_manual_override_can_describe_unusual_visible_pick(self):
        result = infer_roles(['Caitlyn', 'Lux'], overrides={'support': 'Caitlyn', 'adc': 'Lux'})
        self.assertEqual(result['assignments']['support']['champion'], 'Caitlyn')
        self.assertEqual(result['assignments']['adc']['champion'], 'Lux')
        self.assertTrue(all(v['confidence'] == 'manual' for v in result['assignments'].values()))

    def test_manual_override_rejects_missing_champion_and_collision(self):
        for overrides in ({'adc': 'Ashe'}, {'adc': 'Caitlyn', 'support': 'Caitlyn'}, {'mid': 'Lux'}):
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    infer_roles(['Caitlyn', 'Lux'], overrides=overrides)

    def test_unknown_champion_is_never_forced_into_remaining_bot_slot(self):
        result = infer_roles(['Darius', 'LeeSin', 'Ahri', 'Caitlyn', 'FutureChampion'])
        self.assertEqual(result['assignments']['adc']['champion'], 'Caitlyn')
        self.assertIsNone(result['assignments']['support']['champion'])
        self.assertEqual(result['unknown_champions'], ['FutureChampion'])
        self.assertLessEqual(result['assignments']['adc']['stability_index'], 55)

    def test_only_unknown_champion_does_not_create_bot_assignments(self):
        result = infer_roles(['FutureChampion'])
        self.assertTrue(all(v['champion'] is None for v in result['assignments'].values()))

    def test_no_picks_returns_waiting_state_and_no_probability(self):
        result = infer_roles([])
        self.assertFalse(result['complete'])
        for value in result['assignments'].values():
            self.assertIsNone(value['champion'])
            self.assertEqual(value['confidence'], 'unknown')
            self.assertIsNone(value['stability_index'])
            self.assertNotIn('probability', value)

    def test_unknown_bot_role_is_not_forced_by_a_complete_odd_composition(self):
        result = infer_roles(['Darius', 'LeeSin', 'Ahri', 'Caitlyn', 'Garen'])
        self.assertIsNone(result['assignments']['support']['champion'])

    def test_pick_order_never_breaks_equal_role_ambiguity(self):
        picks = ['Caitlyn', 'Lux', 'Neeko']
        baseline = infer_roles(picks)
        for ordered in permutations(picks):
            self.assertEqual(infer_roles(list(ordered)), baseline)

    def test_malformed_picks_are_rejected(self):
        for picks in (None, 'Caitlyn', ['Caitlyn'] * 2, ['a', 'b', 'c', 'd', 'e', 'f'], [True], ['']):
            with self.subTest(picks=picks):
                with self.assertRaises(ValueError):
                    infer_roles(picks)

    def test_malformed_priors_cannot_silently_change_confidence(self):
        for value in (True, 6, 0, float('nan'), '5'):
            data = deepcopy(load_priors())
            data['champions']['Caitlyn']['weights']['adc'] = value
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    validate_priors(data)
        data = deepcopy(load_priors())
        data['calibrated'] = True
        with self.assertRaises(ValueError):
            validate_priors(data)

    def test_index_is_bounded_and_manual_roles_not_given_fake_100_percent(self):
        result = infer_roles(['Darius', 'LeeSin', 'Ahri', 'Caitlyn', 'Lux'])
        for value in result['assignments'].values():
            self.assertGreaterEqual(value['stability_index'], 0)
            self.assertLessEqual(value['stability_index'], 95)
        manual = infer_roles(['Caitlyn'], overrides={'adc': 'Caitlyn'})
        self.assertIsNone(manual['assignments']['adc']['stability_index'])


if __name__ == '__main__':
    unittest.main()
