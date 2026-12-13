"""Offline connection lifecycle tests; no Riot calls or real credentials."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from botlane.app_service import AppService
from botlane.client_connection import (CLIENT_SETTING_KEY, MAX_ASSOCIATED_INSTALLS,
                                      MAX_CONNECTION_ATTEMPTS, REQUEST_TIMEOUT_SECONDS,
                                      MAX_MANIFEST_BYTES, find_lockfile, load_client_settings,
                                      lockfile_candidates, read_client_snapshot,
                                      validate_client_settings)
from botlane.lcu import LCUError, read_lockfile


class ClientConnectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.app = AppService(self.root / "app")
        self.league = self.root / "Custom installation" / "League of Legends"
        self.league.mkdir(parents=True)
        self.lockfile = self.league / "lockfile"
        self.program_data = self.root / "ProgramData"
        self.manifest = self.program_data / "Riot Games" / "RiotClientInstalls.json"
        self.manifest.parent.mkdir(parents=True)

    def tearDown(self):
        self.app.shutdown()
        self.tmp.cleanup()

    def write_lockfile(self, port=51234, secret="synthetic-test-secret"):
        self.lockfile.write_text(f"LeagueClient:4242:{port}:{secret}:https", encoding="utf-8")

    def write_manifest(self, data=None):
        if data is None:
            data = {"associated_client": {str(self.league / "LeagueClient.exe"): "unused-RiotClientServices.exe"}}
        self.manifest.write_text(json.dumps(data), encoding="utf-8")

    def test_default_auto_connect_needs_no_saved_credentials(self):
        self.assertEqual(self.app.client_settings(), {"lockfile_path": "", "ca_file": "", "auto_connect": True})

    def test_custom_path_and_disabled_follow_survive_restart_while_client_closed(self):
        self.app.save_client_settings({"lockfile_path": str(self.lockfile), "auto_connect": False})
        reopened = AppService(self.root / "app")
        try:
            saved = reopened.client_settings()
            self.assertEqual(saved["lockfile_path"], str(self.lockfile))
            self.assertFalse(saved["auto_connect"])
            state = read_client_snapshot(saved, windows=False)
            self.assertFalse(state["connected"])
            self.assertEqual(state["phase"], "WaitingForClient")
            self.assertEqual(reopened.client_settings(), saved)
        finally:
            reopened.shutdown()

    def test_partial_save_preserves_ca_and_path(self):
        self.app.save_client_settings({"lockfile_path": str(self.lockfile), "ca_file": str(self.root / "riot.pem")})
        saved = self.app.save_client_settings({"auto_connect": False})
        self.assertEqual(saved["ca_file"], str(self.root / "riot.pem"))
        self.assertEqual(saved["lockfile_path"], str(self.lockfile))

    def test_credentials_and_ports_are_rejected_before_storage(self):
        previous = self.app.client_settings()
        for data in ({"password": "synthetic-test-secret"}, {"port": 51234}, {"api_key": "RGAPI-test"},
                     {"auto_connect": 1}, {"lockfile_path": "LeagueClient:4242:51234:secret:https"},
                     {"lockfile_path": "https://example.invalid/lockfile"}, {"lockfile_path": "relative/lockfile"},
                     {"lockfile_path": "\\\\server\\League\\lockfile"}, {"ca_file": "//server/ca.pem"}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.app.save_client_settings(data)
            self.assertEqual(self.app.client_settings(), previous)

    def test_corrupt_field_does_not_break_other_preferences_or_expose_unknown_fields(self):
        result = load_client_settings({"auto_connect": False, "lockfile_path": 123, "other": "discarded"})
        self.assertEqual(result, {"lockfile_path": "", "ca_file": "", "auto_connect": False})

    def test_windows_path_validation_is_portable_and_directory_can_be_missing(self):
        path = r"D:\Games\League of Legends\lockfile"
        self.assertEqual(validate_client_settings({"lockfile_path": path})["lockfile_path"], path)
        with self.assertRaises(ValueError):
            validate_client_settings({"lockfile_path": r"D:\Games\LeagueClient.exe"})

    def test_explicit_path_has_priority_over_manifest(self):
        self.write_lockfile()
        other = self.root / "Other League"
        other.mkdir()
        (other / "lockfile").write_text("not read by discovery", encoding="utf-8")
        self.write_manifest({"associated_client": {str(other / "LeagueClient.exe"): "unused"}})
        found = find_lockfile({"lockfile_path": str(self.lockfile)},
                              windows=True, environ={"PROGRAMDATA": str(self.program_data)})
        self.assertEqual(found, {"path": str(self.lockfile), "source": "saved"})

    def test_manifest_locates_custom_drive_without_scanning(self):
        self.write_lockfile()
        self.write_manifest()
        with patch.object(Path, "rglob", side_effect=AssertionError("No recursive scanning")):
            found = find_lockfile(windows=True, environ={"PROGRAMDATA": str(self.program_data)})
        self.assertEqual(found, {"path": str(self.lockfile), "source": "riot_manifest"})

    def test_manifest_directory_variant_requires_league_executable(self):
        self.write_lockfile()
        self.write_manifest({"associated_client": {str(self.league) + "/": "unused"}})
        env = {"PROGRAMDATA": str(self.program_data)}
        self.assertIsNone(find_lockfile(windows=True, environ=env))
        (self.league / "LeagueClient.exe").write_bytes(b"synthetic executable marker")
        self.assertEqual(find_lockfile(windows=True, environ=env)["path"], str(self.lockfile))

    def test_absent_saved_path_is_retained_while_discovery_can_find_reinstalled_client(self):
        self.write_lockfile()
        self.write_manifest()
        saved_path = str(self.root / "Old League" / "lockfile")
        settings = {"lockfile_path": saved_path}
        found = find_lockfile(settings, windows=True, environ={"PROGRAMDATA": str(self.program_data)})
        self.assertEqual(found["path"], str(self.lockfile))
        self.assertEqual(settings["lockfile_path"], saved_path)

    def test_manifest_never_exposes_or_follows_non_league_entries(self):
        self.write_manifest({"associated_client": {str(self.league / "VALORANT.exe"): "secret-value",
                                                   r"\\server\League\LeagueClient.exe": "private"},
                             "rc_live": "secret-other-value"})
        items = lockfile_candidates(windows=True, environ={"PROGRAMDATA": str(self.program_data)})
        self.assertNotIn("secret", json.dumps(items))
        self.assertFalse(any(c["source"] == "riot_manifest" for c in items))

    def test_malformed_and_oversized_manifest_ignored(self):
        for raw in ("{", "[]", "x" * (MAX_MANIFEST_BYTES + 1), json.dumps({"associated_client": []}),
                    json.dumps({"associated_client": {str(i): "x" for i in range(MAX_ASSOCIATED_INSTALLS + 1)}})):
            self.manifest.write_text(raw, encoding="utf-8")
            result = lockfile_candidates(windows=True, environ={"PROGRAMDATA": str(self.program_data)})
            self.assertFalse(any(c["source"] == "riot_manifest" for c in result))

    def test_oversized_lockfile_is_not_selected(self):
        self.lockfile.write_bytes(b"x" * 8193)
        self.assertIsNone(find_lockfile({"lockfile_path": str(self.lockfile)}, windows=False))

    def test_candidate_budget_and_deduplication(self):
        self.write_manifest({"associated_client": {str(self.root / str(i) / "LeagueClient.exe"): "x" for i in range(64)}})
        items = lockfile_candidates(windows=True, environ={"PROGRAMDATA": str(self.program_data)})
        self.assertLessEqual(len(items), 32)
        self.assertEqual(len(items), len({c["path"].casefold() for c in items}))

    def test_wait_does_not_construct_network_client(self):
        with patch("botlane.client_connection.LCUClient") as client:
            result = read_client_snapshot({"lockfile_path": str(self.lockfile)}, windows=False)
            self.assertEqual(result["connection"]["state"], "waiting")
            client.assert_not_called()

    def test_open_restart_rotated_lockfile_is_read_fresh_and_never_saved(self):
        self.app.save_client_settings({"lockfile_path": str(self.lockfile)})
        calls = []

        class FakeClient:
            def __init__(_, path, ca_file, timeout):
                conn = read_lockfile(path)
                calls.append((conn.port, conn.password, str(ca_file)))
            def snapshot(_):
                return {"connected": True, "phase": "Lobby", "session": None}

        with patch("botlane.client_connection.LCUClient", FakeClient):
            self.assertFalse(read_client_snapshot(self.app.client_settings(), windows=False)["connected"])
            self.write_lockfile(secret="synthetic-first-secret")
            self.assertTrue(read_client_snapshot(self.app.client_settings(), windows=False)["connected"])
            self.lockfile.unlink()
            self.assertFalse(read_client_snapshot(self.app.client_settings(), windows=False)["connected"])
            self.write_lockfile(port=51235, secret="synthetic-rotated-secret")
            result = read_client_snapshot(self.app.client_settings(), windows=False)
        self.assertTrue(result["connected"])
        self.assertEqual([(p, s) for p, s, _ in calls], [(51234, "synthetic-first-secret"), (51235, "synthetic-rotated-secret")])
        self.assertTrue(all(ca.endswith("riotgames.pem") for _, _, ca in calls))
        self.assertNotIn("secret", json.dumps(result))
        with self.app.store() as db:
            stored = json.dumps(db.get_setting(CLIENT_SETTING_KEY))
        self.assertNotIn("secret", stored)
        self.assertNotIn("51234", stored)
        self.assertNotIn("51235", stored)

    def test_explicit_ca_and_manual_read_when_follow_off(self):
        self.write_lockfile()
        ca_path = str(self.root / "specific.pem")
        with patch("botlane.client_connection.LCUClient") as client:
            client.return_value.snapshot.return_value = {"connected": True, "phase": "Lobby", "session": None}
            read_client_snapshot({"lockfile_path": str(self.lockfile), "ca_file": ca_path, "auto_connect": False}, windows=False)
            client.assert_called_once_with(str(self.lockfile), ca_file=ca_path, timeout=REQUEST_TIMEOUT_SECONDS)

    def test_connection_error_does_not_reset_remembered_settings(self):
        self.write_lockfile()
        self.app.save_client_settings({"lockfile_path": str(self.lockfile)})
        before = self.app.client_settings()
        with patch("botlane.client_connection.LCUClient", side_effect=LCUError("safe error", code="connection")):
            with self.assertRaises(LCUError):
                read_client_snapshot(before, windows=False)
        self.assertEqual(self.app.client_settings(), before)

    def test_existing_orphaned_saved_lockfile_falls_back_to_live_manifest_path(self):
        self.write_lockfile()
        self.write_manifest()
        orphan = self.root / "Old installation" / "lockfile"
        orphan.parent.mkdir()
        orphan.write_text("orphaned lockfile", encoding="utf-8")
        self.app.save_client_settings({"lockfile_path": str(orphan)})
        original = self.app.client_settings()
        calls = []

        class FakeClient:
            def __init__(_, path, ca_file, timeout):
                calls.append((path, timeout))
                if path == str(orphan):
                    raise LCUError("Sessione LCU scaduta.", code="authorization")
            def snapshot(_):
                return {"connected": True, "phase": "Lobby", "session": None}

        with patch("botlane.client_connection.LCUClient", FakeClient):
            result = read_client_snapshot(original, windows=True, environ={"PROGRAMDATA": str(self.program_data)})
        self.assertEqual([path for path, _ in calls], [str(orphan), str(self.lockfile)])
        self.assertTrue(all(timeout == REQUEST_TIMEOUT_SECONDS for _, timeout in calls))
        self.assertEqual(result["connection"], {"state": "connected", "path": str(self.lockfile), "source": "riot_manifest"})
        self.assertEqual(self.app.client_settings(), original)

    def test_fallback_is_bounded_and_all_failures_remain_errors(self):
        paths = []
        for n in range(8):
            install = self.root / f"League {n}"
            install.mkdir()
            (install / "lockfile").write_text("synthetic stale file", encoding="utf-8")
            paths.append(str(install / "LeagueClient.exe"))
        self.write_manifest({"associated_client": {p: "unused" for p in paths}})
        with patch("botlane.client_connection.LCUClient", side_effect=LCUError("Client locale non raggiungibile.", code="connection")) as client:
            with self.assertRaises(LCUError) as caught:
                read_client_snapshot(windows=True, environ={"PROGRAMDATA": str(self.program_data)})
        self.assertEqual(client.call_count, MAX_CONNECTION_ATTEMPTS)
        self.assertEqual(caught.exception.code, "connection")

    def test_certificate_failure_is_terminal_even_with_another_candidate(self):
        self.write_lockfile()
        other = self.root / "Other installation" / "lockfile"
        other.parent.mkdir()
        other.write_text("other synthetic file", encoding="utf-8")
        self.write_manifest({"associated_client": {str(other.parent / "LeagueClient.exe"): "unused"}})
        with patch("botlane.client_connection.LCUClient", side_effect=LCUError("CA non valida.", code="certificate")) as client:
            with self.assertRaises(LCUError) as caught:
                read_client_snapshot({"lockfile_path": str(self.lockfile)}, windows=True, environ={"PROGRAMDATA": str(self.program_data)})
        self.assertEqual(client.call_count, 1)
        self.assertEqual(caught.exception.code, "certificate")


if __name__ == "__main__":
    unittest.main()
