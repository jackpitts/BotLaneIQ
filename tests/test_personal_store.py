from __future__ import annotations
from copy import deepcopy
from pathlib import Path
import math
import sqlite3
import tempfile
import unittest

from botlane.personal_store import PersonalStore, BASE_SCHEMA, SCHEMA_VERSION
try:
    from tests.fixtures_personal import sample_match, sample_timeline, PUUID_ADC, PUUID_SUPPORT, START_MS
except ImportError:
    from fixtures_personal import sample_match, sample_timeline, PUUID_ADC, PUUID_SUPPORT, START_MS


class PersonalStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "personal.sqlite"
        self.store = PersonalStore(self.path)
        self.adc = self.store.save_player({"id": "p1", "game_name": "FixtureOne",
                                          "tag_line": "TEST", "puuid": PUUID_ADC})
        self.support = self.store.save_player({"id": "p2", "game_name": "FixtureTwo",
                                              "tag_line": "TEST", "puuid": PUUID_SUPPORT})

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_profile_pool_and_settings_persist(self):
        self.store.save_pool("p1", "adc", ["Caitlyn", "Jinx", "Caitlyn"])
        self.store.save_pool("p2", "support", [], enabled=True)
        self.store.set_setting("selected_player_id", "p1")
        self.store.close()
        self.store = PersonalStore(self.path)
        self.assertEqual(self.store.get_pool("p1", "adc"), {"champions": ["Caitlyn", "Jinx"], "enabled": True})
        self.assertEqual(self.store.get_pool("p2", "support"), {"champions": [], "enabled": True})
        self.assertEqual(self.store.get_pool("p2", "adc"), {"champions": [], "enabled": False})
        self.assertEqual(self.store.get_setting("selected_player_id"), "p1")
        self.assertEqual(len(self.store.list_players()), 2)

    def test_unresolved_puuid_cannot_receive_matches(self):
        p = self.store.save_player({"game_name": "Unresolved", "tag_line": "TEST"})
        with self.assertRaisesRegex(ValueError, "PUUID"):
            self.store.import_match(p["id"], sample_match())
        self.store.save_player({"id": p["id"], "puuid": "ABSENT_FROM_MATCH"})
        with self.assertRaisesRegex(ValueError, "univocamente"):
            self.store.import_match(p["id"], sample_match())
        self.assertEqual(self.store.observations(p["id"]), [])

    def test_identity_change_cannot_attach_old_matches(self):
        self.store.import_match("p1", sample_match())
        with self.assertRaises(ValueError):
            self.store.save_player({"id": "p1", "puuid": "NEW_ACCOUNT"})
        with self.assertRaises(ValueError):
            self.store.save_player({"id": "p1", "game_name": "DifferentAccount"})
        with self.assertRaises(ValueError):
            self.store.save_player({"id": "p1", "puuid": None})
        updated = self.store.save_player({"id": "p1", "game_name": "RenamedAccount", "puuid": PUUID_ADC})
        self.assertEqual(updated["puuid"], PUUID_ADC)
        self.assertEqual(len(self.store.observations("p1")), 1)

    def test_duplicate_accounts_rejected(self):
        with self.assertRaises(ValueError):
            self.store.save_player({"game_name": "fixtureone", "tag_line": "test"})
        with self.assertRaises(ValueError):
            self.store.save_player({"game_name": "Alias", "tag_line": "TEST", "puuid": PUUID_ADC})

    def test_import_extracts_selected_account_and_role(self):
        result = self.store.import_match("p1", sample_match())
        self.assertEqual(result["status"], "imported")
        row = self.store.observations("p1")[0]
        self.assertEqual(row["champion"], "Caitlyn")
        self.assertEqual(row["role"], "adc")
        self.assertEqual(row["metrics"]["kda"], 2)
        self.assertAlmostEqual(row["metrics"]["kill_participation"], .6)
        self.assertAlmostEqual(row["metrics"]["cs_per_min"], 185/30)
        self.assertIsNone(row["metrics"]["gold_diff_15"])
        self.assertFalse(row["has_timeline"])
        self.assertTrue(row["synthetic"])
        self.assertNotIn("puuid", row)
        self.assertEqual(self.store.observations("p2"), [])

    def test_same_match_two_profiles_is_not_same_player(self):
        self.store.import_match("p1", sample_match())
        self.store.import_match("p2", sample_match())
        self.assertEqual(self.store.observations("p2")[0]["champion"], "Nautilus")
        self.assertEqual(self.store.observations("p2")[0]["role"], "support")
        self.assertEqual(self.store.coverage("p1")["unique_matches"], 1)
        self.assertEqual(self.store.coverage("p2")["unique_matches"], 1)

    def test_duplicate_no_double_count_later_timeline_enriches(self):
        self.store.import_match("p1", sample_match())
        self.assertEqual(self.store.import_match("p1", sample_match())["status"], "duplicate")
        self.assertEqual(self.store.import_match("p1", sample_match(), sample_timeline())["status"], "updated_timeline")
        row = self.store.observations("p1")[0]
        self.assertEqual(row["metrics"]["gold_diff_15"], 200)
        self.assertEqual(row["metrics"]["cs_diff_15"], 5)
        self.assertEqual(row["metrics"]["xp_diff_15"], 100)
        self.assertEqual(self.store.import_match("p1", sample_match())["status"], "duplicate")
        self.assertEqual(self.store.observations("p1")[0]["metrics"]["gold_diff_15"], 200)
        self.assertEqual(self.store.coverage("p1")["unique_matches"], 1)

    def test_acquired_timeline_without_15_frame_is_not_missing_document(self):
        self.store.import_match("p1", sample_match(duration=600), sample_timeline(timestamp=540000))
        row = self.store.observations("p1")[0]
        self.assertTrue(row["has_timeline"])
        self.assertIsNone(row["metrics"]["gold_diff_15"])
        coverage = self.store.coverage("p1")
        self.assertEqual(coverage["timeline_matches"], 1)
        self.assertEqual(coverage["timeline_15_matches"], 0)

    def test_far_from_minute_15_frame_is_never_used(self):
        self.store.import_match("p1", sample_match(), sample_timeline(timestamp=1000000))
        self.assertIsNone(self.store.observations("p1")[0]["metrics"]["gold_diff_15"])

    def test_wrong_timeline_rolls_back(self):
        with self.assertRaisesRegex(ValueError, "identificativi"):
            self.store.import_match("p1", sample_match(), sample_timeline("EUW1_123"))
        self.assertEqual(self.store.coverage("p1")["total_matches"], 0)

    def test_missing_metric_is_none_and_later_details_can_fill(self):
        payload = sample_match()
        own = payload["info"]["participants"][3]
        del own["visionScore"]
        del own["neutralMinionsKilled"]
        self.store.import_match("p1", payload)
        metrics = self.store.observations("p1")[0]["metrics"]
        self.assertIsNone(metrics["vision_per_min"])
        self.assertIsNone(metrics["cs_per_min"])
        self.assertEqual(self.store.import_match("p1", sample_match())["status"], "updated_details")
        self.assertIsNotNone(self.store.observations("p1")[0]["metrics"]["vision_per_min"])

    def test_nan_or_invalid_metrics_do_not_partially_write(self):
        for value in (float("nan"), -1, True, "bad"):
            payload = sample_match()
            payload["info"]["participants"][3]["goldEarned"] = value
            with self.assertRaises(ValueError):
                self.store.import_match("p1", payload)
        self.assertEqual(self.store.observations("p1"), [])

    def test_duplicate_conflict_is_atomic(self):
        self.store.import_match("p1", sample_match())
        changed = sample_match()
        changed["info"]["participants"][3]["goldEarned"] += 500
        with self.assertRaisesRegex(ValueError, "discordanti"):
            self.store.import_match("p1", changed, sample_timeline())
        row = self.store.observations("p1")[0]
        self.assertIsNone(row["metrics"]["gold_diff_15"])
        self.assertFalse(row["has_timeline"])

    def test_unknown_roles_are_not_guessed(self):
        payload = sample_match()
        payload["info"]["participants"][3].pop("teamPosition")
        payload["info"]["participants"][3]["individualPosition"] = "BOTTOM"
        self.store.import_match("p1", payload, sample_timeline())
        row = self.store.observations("p1")[0]
        self.assertEqual(row["role"], "unknown")
        self.assertIsNone(row["metrics"]["gold_diff_15"])

    def test_ambiguous_team_role_is_unknown(self):
        payload = sample_match()
        payload["info"]["participants"][0]["teamPosition"] = "BOTTOM"
        self.store.import_match("p1", payload)
        self.assertEqual(self.store.observations("p1")[0]["role"], "unknown")

    def test_queue_and_time_filters_prevent_future_data(self):
        self.store.import_match("p1", sample_match())
        self.store.import_match("p1", sample_match("EUW1_900000002", queue=440))
        self.assertEqual(len(self.store.observations("p1")), 1)
        self.assertEqual(len(self.store.observations("p1", queue=None)), 2)
        self.assertEqual(self.store.observations("p1", before_ms=START_MS+100), [])
        self.assertEqual(len(self.store.observations("p1", before_ms=START_MS+1800*1000)), 1)

    def test_legacy_duration_requires_timestamp_evidence(self):
        payload = sample_match()
        payload["info"]["gameDuration"] *= 1000
        self.store.import_match("p1", payload)
        self.assertEqual(self.store.observations("p1")[0]["duration_seconds"], 1800)
        broken = sample_match("EUW1_900000002")
        broken["info"]["gameDuration"] *= 1000
        del broken["info"]["gameEndTimestamp"]
        with self.assertRaisesRegex(ValueError, "Durata"):
            self.store.import_match("p1", broken)

    def test_short_match_logged_once_as_excluded(self):
        payload = sample_match(duration=180)
        self.assertEqual(self.store.import_match("p1", payload)["status"], "skipped_short")
        self.store.import_match("p1", payload)
        c = self.store.coverage("p1")
        self.assertEqual(c["total_matches"], 0)
        self.assertEqual(c["excluded"], {"skipped_short": 1})
        self.assertEqual(c["received_matches"], 1)

    def test_mastery_reduced_and_transactional(self):
        payload = [{"championId": 51, "championLevel": 10, "championPoints": 150000,
                    "lastPlayTime": START_MS, "puuid": PUUID_ADC, "secretUnused": "not stored"}]
        self.store.save_mastery("p1", payload)
        row = self.store.get_mastery("p1")[0]
        self.assertEqual(row["championPoints"], 150000)
        self.assertNotIn("secretUnused", row)
        self.assertNotIn("puuid", row)
        bad = deepcopy(payload)
        bad.append({"championId": 51})
        with self.assertRaises(ValueError):
            self.store.save_mastery("p1", bad)
        self.assertEqual(self.store.get_mastery("p1")[0]["championPoints"], 150000)
        bad[0]["puuid"] = PUUID_SUPPORT
        with self.assertRaises(ValueError):
            self.store.save_mastery("p1", bad)

    def test_secrets_and_nonfinite_settings_rejected(self):
        for key,value in (("api_key","secret"),("prefs",{"token":"secret"}),("prefs",float("nan"))):
            with self.assertRaises(ValueError):
                self.store.set_setting(key,value)
        self.assertIsNone(self.store.get_setting("api_key"))

    def test_backup_reopens_with_profiles_and_matches(self):
        self.store.import_match("p1", sample_match(), sample_timeline())
        dest = Path(self.temp.name) / "backup.sqlite"
        self.store.backup(dest)
        with PersonalStore(dest) as restored:
            self.assertEqual(len(restored.list_players()), 2)
            self.assertEqual(restored.coverage("p1")["timeline_15_matches"], 1)
        with self.assertRaises(ValueError):
            self.store.backup(self.path)

    def test_migration_from_v1_preserves_profile(self):
        path = Path(self.temp.name) / "old.sqlite"
        db = sqlite3.connect(path)
        db.executescript(BASE_SCHEMA)
        db.execute("INSERT INTO players VALUES(?,?,?,?,?,?,?,?)",
                   ("legacy", "Legacy", "Legacy", "TEST", "EUW1", None, 1, 1))
        db.execute("PRAGMA user_version=1")
        db.commit()
        db.close()
        with PersonalStore(path) as old:
            self.assertEqual(old.get_player("legacy")["display_name"], "Legacy")
            self.assertEqual(old.db.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
            self.assertIn("synthetic", {r["name"] for r in old.db.execute("PRAGMA table_info(observations)")})

    def test_future_or_unrelated_database_refused(self):
        for kind in ("future", "unrelated"):
            path = Path(self.temp.name) / (kind+".sqlite")
            db = sqlite3.connect(path)
            if kind == "future":
                db.execute("PRAGMA user_version=999")
            else:
                db.execute("CREATE TABLE unrelated(a INTEGER)")
            db.close()
            with self.assertRaises(ValueError):
                PersonalStore(path)

    def test_other_players_identifiers_not_retained(self):
        self.store.import_match("p1", sample_match(), sample_timeline())
        values = "\n".join(self.store.db.iterdump())
        self.assertNotIn("SYNTHETIC_NAME_", values)
        self.assertNotIn("SYNTHETIC_PUUID_1", values)
        self.assertIn(PUUID_ADC, values)

    def test_coverage_counts_unique_actual_documents(self):
        self.store.import_match("p1", sample_match(), sample_timeline())
        self.store.import_match("p1", sample_match(), sample_timeline())
        c = self.store.coverage("p1")
        self.assertEqual(c["total_matches"], 1)
        self.assertEqual(c["timeline_matches"], 1)
        self.assertEqual(c["synthetic_matches"], 1)
        self.assertEqual(c["queues"], {"420": 1})
        self.assertEqual(c["roles"], {"adc": 1})
        self.assertEqual(c["first_start_ms"], START_MS)
        self.assertNotIn("lifetime_percentage", c)


if __name__ == "__main__":
    unittest.main()

