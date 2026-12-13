"""Synthetic in-memory observations; no fixture is written to a user archive."""
from copy import deepcopy
import unittest

from botlane.duo_model import analyze_duo

NOW = 1797200000000


def pair(mid="EUW1_1", *, context=True):
    base = {"match_id": mid, "queue": 420, "start_ms": NOW-1800000,
            "end_ms": NOW, "duration_seconds": 1800, "patch": "16.24",
            "win": True, "synthetic": False, "metrics": {"gold_diff_15": 250}}
    a = dict(base, player_id="fixture_a", champion="Ashe", role="adc")
    s = dict(base, player_id="fixture_s", champion="Leona", role="support")
    if context:
        c = {"version": 1, "team_id": 100, "ally_adc": "Ashe", "ally_support": "Leona",
             "enemy_adc": "Ezreal", "enemy_support": "Lux"}
        a["context"] = dict(c, participant_id=4)
        s["context"] = dict(c, participant_id=5)
    return a, s


class DuoTests(unittest.TestCase):
    def test_verified_pair_is_descriptive_without_bonus_or_premade_claim(self):
        a, s = pair()
        result = analyze_duo([a], [s], now_ms=NOW)
        self.assertEqual(result["verified_matches"], 1)
        p = result["verified_pairs"][0]
        self.assertEqual((p["adc"], p["support"], p["win_rate"]), ("Ashe", "Leona", 1))
        self.assertEqual(p["timeline_matches"], 1)
        self.assertFalse(p["premade_verified"])
        self.assertEqual(result["ranking_bonus"], 0)

    def test_equal_legacy_outcomes_do_not_establish_team_provenance(self):
        a, s = pair(context=False)
        result = analyze_duo([a], [s], now_ms=NOW)
        self.assertEqual(result["verified_matches"], 0)
        self.assertEqual(result["unverified_matches"], 1)
        self.assertFalse(result["unverified_pairs"][0]["team_verified"])

    def test_opposing_teams_and_inconsistent_outcomes_are_excluded(self):
        for key in ("team", "outcome"):
            a, s = pair()
            if key == "team":
                s["context"]["team_id"] = 200
            else:
                s["win"] = False
            result = analyze_duo([a], [s], now_ms=NOW)
            self.assertEqual(result["verified_matches"] + result["unverified_matches"], 0)
            self.assertEqual(sum(result["excluded"].values()), 1)

    def test_roles_and_context_champions_must_agree(self):
        for key in ("role", "champion", "participant", "opponent"):
            a, s = pair()
            if key == "role":
                s["role"] = "jungle"
            elif key == "champion":
                s["context"]["ally_adc"] = "Jinx"
            elif key == "participant":
                s["context"]["participant_id"] = 4
            else:
                s["context"]["enemy_adc"] = "Jinx"
            result = analyze_duo([a], [s], now_ms=NOW)
            self.assertEqual(result["verified_matches"] + result["unverified_matches"], 0)

    def test_duplicate_matches_count_once_and_conflicts_are_discarded(self):
        a, s = pair()
        result = analyze_duo([a, deepcopy(a)], [s, deepcopy(s)], now_ms=NOW)
        self.assertEqual(result["verified_matches"], 1)
        self.assertEqual(result["input_rejections"]["adc"]["duplicates"], 1)
        bad = deepcopy(a)
        bad["context"]["ally_support"] = "Nautilus"
        result = analyze_duo([a, bad], [s], now_ms=NOW)
        self.assertEqual(result["shared_matches"], 0)
        self.assertEqual(result["input_rejections"]["adc"]["conflicting_match"], 2)

    def test_future_synthetic_and_other_queue_do_not_contaminate_pairs(self):
        for field, value in (("end_ms", NOW+1), ("synthetic", True), ("queue", 440)):
            a, s = pair()
            a[field] = value
            result = analyze_duo([a], [s], now_ms=NOW)
            self.assertEqual(result["shared_matches"], 0)
            self.assertEqual(sum(result["input_rejections"]["adc"].values()), 1)

    def test_missing_lane_metrics_are_not_zero(self):
        a, s = pair()
        a["metrics"] = {}
        p = analyze_duo([a], [s], now_ms=NOW)["verified_pairs"][0]
        self.assertEqual(p["timeline_matches"], 0)
        self.assertIsNone(p["adc_gold_diff_15_mean"])

    def test_same_account_or_mixed_accounts_are_rejected(self):
        a, s = pair()
        with self.assertRaises(ValueError):
            analyze_duo([a], [dict(s, player_id=a["player_id"])], now_ms=NOW)
        with self.assertRaises(ValueError):
            analyze_duo([a, dict(a, player_id="other")], [s], now_ms=NOW)

    def test_unknown_roles_are_counted_separately_and_time_mismatch_excluded(self):
        a, s = pair()
        bad_time = dict(s, start_ms=s["start_ms"]-1000)
        self.assertEqual(analyze_duo([a], [bad_time], now_ms=NOW)["excluded"], {"inconsistent_match": 1})
        self.assertEqual(analyze_duo([dict(a, role="jungle")], [s], now_ms=NOW)["excluded"], {"other_roles": 1})


if __name__ == "__main__":
    unittest.main()
