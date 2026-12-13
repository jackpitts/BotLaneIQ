"""Migration/context/regression checks using explicitly synthetic Match-V5."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from botlane.backup import restore_backup
from botlane.personal_store import PersonalStore, BASE_SCHEMA
from botlane.riot_client import sync_player
from fixtures_personal import PUUID_ADC, sample_match, sample_timeline
from test_sync_metrics import RealisticAPI


class ContextTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "history.sqlite"
        self.store = PersonalStore(self.path)
        self.player = self.store.save_player({"id": "p1", "game_name": "Fixture", "tag_line": "TEST", "puuid": PUUID_ADC})

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_first_import_preserves_team_bot_champions_and_actual_frame(self):
        self.store.import_match("p1", sample_match(), sample_timeline(timestamp=900231))
        row = self.store.observations("p1")[0]
        c = row["context"]
        self.assertEqual((c["team_id"], c["participant_id"], c["ally_support"]), (100, 4, "Nautilus"))
        self.assertEqual((c["enemy_adc"], c["enemy_support"]), ("Ezreal", "Lux"))
        self.assertEqual((c["lane15_frame_ms"], c["lane15_offset_ms"]), (900231, 231))
        self.assertNotIn("PUUID", json.dumps(c))
        self.assertNotIn("SYNTHETIC_NAME", json.dumps(c))
        self.assertEqual(self.store.coverage("p1")["bot_context_matches"], 1)

    def test_context_conflict_is_atomic(self):
        self.store.import_match("p1", sample_match())
        altered = sample_match()
        altered["info"]["participants"][4]["championName"] = "Leona"
        with self.assertRaisesRegex(ValueError, "contesto"):
            self.store.import_match("p1", altered, sample_timeline())
        row = self.store.observations("p1")[0]
        self.assertEqual(row["context"]["ally_support"], "Nautilus")
        self.assertFalse(row["has_timeline"])

    def test_legacy_context_is_enriched_by_normal_rescan_without_repeating_timeline(self):
        api = RealisticAPI(n=1)
        def sync(timelines=True):
            return sync_player(self.store, "p1", "fixture", client=api, with_timelines=timelines,
                               max_matches=10, end_time=1799000000)
        sync()
        with self.store.db:
            self.store.db.execute("UPDATE observations SET context_json='{}'")
        first = sync()
        self.assertEqual(first["context_enriched"], 1)
        self.assertEqual(first["updated_details"], 1)
        self.assertEqual(len(api.timeline_calls), 1)
        self.assertEqual(len(api.match_calls), 2)
        second = sync()
        self.assertEqual(second["duplicates"], 1)
        self.assertEqual(len(api.match_calls), 2)
        with self.store.db:
            self.store.db.execute("UPDATE observations SET context_json='{}'")
        third = sync(False)
        self.assertEqual(third["context_enriched"], 1)
        self.assertEqual(len(api.timeline_calls), 1)

    def test_migration_of_v2_keeps_context_unknown_and_restore_accepts_v2_and_v3(self):
        self.store.import_match("p1", sample_match())
        old = Path(self.tmp.name) / "old-v2.sqlite"
        self.store.backup(old)
        with sqlite3.connect(old) as db:
            db.execute("ALTER TABLE observations DROP COLUMN context_json")
            db.execute("PRAGMA user_version=2")
        db.close()
        restored = Path(self.tmp.name) / "restored.sqlite"
        restore_backup(old, restored)
        with PersonalStore(restored) as migrated:
            self.assertEqual(migrated.db.execute("PRAGMA user_version").fetchone()[0], 3)
            row = migrated.observations("p1")[0]
            self.assertEqual(row["context"], {})
            self.assertEqual(migrated.coverage("p1")["context_matches"], 0)
            new = Path(self.tmp.name) / "new-v3.sqlite"
            migrated.backup(new)
            self.assertTrue(Path(migrated.pre_migration_backup).is_file())
            with sqlite3.connect(migrated.pre_migration_backup) as before:
                self.assertEqual(before.execute("PRAGMA user_version").fetchone()[0], 2)
                self.assertEqual(before.execute("SELECT COUNT(*) FROM observations").fetchone()[0], 1)
        restore_backup(new, Path(self.tmp.name) / "restored-v3.sqlite")
        with sqlite3.connect(old) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)

    def test_backup_failure_prevents_migration_and_keeps_old_archive(self):
        self.store.import_match("p1", sample_match())
        old = Path(self.tmp.name) / "old-v2.sqlite"
        self.store.backup(old)
        with sqlite3.connect(old) as db:
            db.execute("ALTER TABLE observations DROP COLUMN context_json")
            db.execute("PRAGMA user_version=2")
        db.close()
        with patch("botlane.personal_store.os.replace", side_effect=OSError("fixture publication failure")):
            with self.assertRaisesRegex(ValueError, "backup automatico"):
                PersonalStore(old)
        with sqlite3.connect(old) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM observations").fetchone()[0], 1)
            self.assertNotIn("context_json", {r[1] for r in db.execute("PRAGMA table_info(observations)")})
        self.assertEqual(list(Path(self.tmp.name).glob("old-v2.before-schema3-*.sqlite")), [])

    def test_new_and_migrated_databases_do_not_keep_creating_snapshots(self):
        self.assertIsNone(self.store.pre_migration_backup)
        self.assertEqual(list(Path(self.tmp.name).glob("*.before-schema3-*.sqlite")), [])
        old = Path(self.tmp.name) / "old-v2.sqlite"
        self.store.backup(old)
        with sqlite3.connect(old) as db:
            db.execute("ALTER TABLE observations DROP COLUMN context_json")
            db.execute("PRAGMA user_version=2")
        db.close()
        with PersonalStore(old) as first:
            before = first.pre_migration_backup
        with PersonalStore(old) as second:
            self.assertIsNone(second.pre_migration_backup)
        self.assertEqual(list(Path(self.tmp.name).glob("old-v2.before-schema3-*.sqlite")), [Path(before)])
        # A separately restored old database at the same path receives a fresh
        # backup; the previously saved snapshot stays byte-for-byte unchanged.
        previous = Path(before).read_bytes()
        restore_backup(before, old)
        with PersonalStore(old) as restored:
            self.assertNotEqual(restored.pre_migration_backup, before)
        self.assertEqual(Path(before).read_bytes(), previous)

    def test_existing_backup_name_cannot_be_overwritten(self):
        old = Path(self.tmp.name) / "old-v2.sqlite"
        self.store.backup(old)
        with sqlite3.connect(old) as db:
            db.execute("ALTER TABLE observations DROP COLUMN context_json")
            db.execute("PRAGMA user_version=2")
        db.close()
        existing = Path(self.tmp.name) / "old-v2.before-schema3-collision.sqlite"
        existing.write_bytes(b"previous backup must remain unchanged")
        class FixedIdentifier:
            hex = "collision"
        with patch("botlane.personal_store.uuid.uuid4", return_value=FixedIdentifier()):
            with self.assertRaisesRegex(ValueError, "backup automatico"):
                PersonalStore(old)
        self.assertEqual(existing.read_bytes(), b"previous backup must remain unchanged")
        with sqlite3.connect(old) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
        db.close()


if __name__ == "__main__":
    unittest.main()
