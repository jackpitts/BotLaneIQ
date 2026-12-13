"""Offscreen integration tests for the real Qt Widgets front end.

No Riot connection, credentials, native file dialogs or real player history.
Run with PySide6 installed; the stdlib-only test environment skips this module.
"""
from __future__ import annotations

from importlib.util import find_spec
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QT_AVAILABLE = find_spec("PySide6") is not None
if QT_AVAILABLE:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton, QSpinBox
    from botlane.app_service import AppService
    from desktop import PoolDialog, Window, _safe_json, _select
    from fixtures_personal import PUUID_ADC, sample_match, sample_timeline, service_with_test_profiles


@unittest.skipUnless(QT_AVAILABLE, "PySide6 non installato: test desktop non eseguiti")
class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = service_with_test_profiles(self.tmp.name)
        self.service.save_client_settings({'auto_connect':False})
        self.client_mock=patch('botlane.client_connection.read_client_snapshot',return_value={'connected':False,'phase':'WaitingForClient','session':None})
        self.client_mock.start();self.addCleanup(self.client_mock.stop)
        self.window = Window(self.service, dialogs=False)
        # Stop periodic polling for isolated deterministic tests; startup itself is exercised below.
        self.window.lcu_timer.stop();self.app.processEvents();self.wait_until(lambda:not self.window._workers)

    def live_example(self):
        from test_draft_client import snapshot
        w=self.window;data=snapshot();data['session']['allies'][0]['locked']=False
        data['session']['allies'][1]['champion_id']=111  # Nautilus
        _select(w.mode,'adc');w.receive_lcu(data);_select(w.live_enemy_support,'Lux');w.apply_lcu()

    def tearDown(self):
        self.window.close()
        self.wait_until(lambda: not self.window._workers)
        self.app.processEvents()
        self.tmp.cleanup()

    def wait_until(self, predicate, timeout=3):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(5)
        self.assertTrue(predicate(), "Il worker non ha terminato entro il limite.")
        self.app.processEvents()

    def player(self):
        return next(p for p in self.service.state()["players"] if p["id"] == self.window.account_combo.currentData())

    def test_startup_with_saved_profiles_and_no_manual_skill_controls(self):
        w = self.window
        self.assertIsNone(w.last_error)
        self.assertEqual(w.tabs.count(), 4)
        self.assertEqual(w.pages.currentIndex(),0)
        self.assertTrue(self.service.client_settings()['auto_connect'])
        self.assertIsNone(w.findChild(QPushButton,'manualMode'))
        self.assertIsNone(w.findChild(QPushButton,'applyLcu'))
        self.assertFalse(any(c.isEditable() for c in w.champ_boxes.values()))
        self.assertIsNone(w.findChild(QPushButton, "repair15"))
        self.assertTrue(w.with_timelines.isChecked())
        self.assertEqual(w.findChild(QPushButton, "startSync"), w.sync_button)
        self.assertEqual({p["game_name"].lower() for p in w.state["players"]}, {"democarry", "demosupport"})
        by_id = {p["id"]: p["game_name"] for p in w.state["players"]}
        self.assertEqual(by_id[w.adc_player.currentData()], "democarry")
        self.assertEqual(by_id[w.support_player.currentData()], "demosupport")
        self.assertEqual(w.riot_id.text(), "democarry#TEST")
        self.assertEqual(w.api_key.echoMode(), QLineEdit.EchoMode.Password)
        self.assertEqual(w.api_key.text(), "")
        self.assertFalse(w.personalization.isChecked())
        self.assertEqual(Path(w.ca_file.text()), Path(__file__).resolve().parents[1] / "data" / "riotgames.pem")
        self.assertTrue(Path(w.ca_file.text()).is_file())
        self.assertEqual(set(w.findChildren(QSpinBox)), {w.batch, w.offset})
        self.assertEqual(w.performance_table.rowCount(), 0)
        self.assertIn("Nessuna partita", w.performance_notice.text())
        self.assertNotIn("maestr", " ".join(c.objectName().lower() for c in w.findChildren(QLineEdit)))

    def test_account_saved_from_controls_survives_reopen(self):
        w = self.window
        _select(w.account_combo, None)
        w.display_name.setText("Profilo di collaudo")
        w.riot_id.setText("SYNTHETIC_USER#TEST")
        _select(w.platform, "EUW1")
        w.findChild(QPushButton, "saveAccount").click()
        self.assertIsNone(w.last_error)
        saved = w.account_combo.currentData()
        w.close()
        self.window = Window(AppService(self.tmp.name), dialogs=False)
        actual = next(p for p in self.window.state["players"] if p["id"] == saved)
        self.assertEqual(actual["game_name"], "SYNTHETIC_USER")
        self.assertEqual(actual["display_name"], "Profilo di collaudo")
        self.assertIsNone(actual["puuid"])

    def test_invalid_riot_id_reports_error_without_saving(self):
        self.window.riot_id.setText("missing-tag")
        self.window.save_account()
        self.assertIn("Nome#TAG", self.window.last_error)
        self.assertEqual(len(self.service.state()["players"]), 2)

    def test_pool_selection_is_explicit_and_persistent(self):
        pid = self.player()["id"]
        dialog = PoolDialog(self.service, pid, "adc", self.window)
        dialog.enabled.setChecked(True)
        for i in range(dialog.items.count()):
            item = dialog.items.item(i)
            item.setCheckState(Qt.CheckState.Checked if item.data(Qt.ItemDataRole.UserRole) == "Ashe" else Qt.CheckState.Unchecked)
        dialog.save()
        reopened = AppService(self.tmp.name)
        p = next(p for p in reopened.state()["players"] if p["id"] == pid)
        self.assertEqual(p["pools"]["adc"]["champions"], ["Ashe"])
        self.assertTrue(p["pools"]["adc"]["enabled"])
        reopened.shutdown()
        self.live_example()
        self.assertEqual({r["adc"] for r in self.window._recommendation_rows}, {"Ashe"})

    def test_pool_suggestions_without_history_preserve_user_selection(self):
        pid = self.player()["id"]
        self.service.save_pool(pid, "adc", ["Ashe"], enabled=True)
        dialog = PoolDialog(self.service, pid, "adc", self.window)
        before = [dialog.items.item(n).checkState() for n in range(dialog.items.count())]
        dialog.suggest()
        self.assertEqual(before, [dialog.items.item(n).checkState() for n in range(dialog.items.count())])
        self.assertIn("insufficienti", dialog.note.text())

    def test_draft_pool_status_follows_selected_profile_and_disabled_filter(self):
        w = self.window
        first, second = [p["id"] for p in self.service.state()["players"]]
        self.service.save_pool(first, "adc", ["Ashe", "Jhin"], enabled=True)
        self.service.save_pool(second, "adc", ["Jinx"], enabled=False)
        w.refresh_state()
        _select(w.adc_player, first)
        self.assertEqual(w.pool_buttons["adc"].text(), "Pool · 2")
        _select(w.adc_player, second)
        self.assertEqual(w.pool_buttons["adc"].text(), "Pool libero")
        self.assertIn("disattivato", w.pool_buttons["adc"].toolTip())
        self.service.save_pool(second, "adc", [], enabled=True)
        w.refresh_state()
        self.assertEqual(w.pool_buttons["adc"].text(), "Pool · 0")

    def test_live_draft_has_results_and_conditions(self):
        self.live_example()
        self.assertIsNone(self.window.last_error)
        self.assertGreater(self.window.results.rowCount(), 0)
        self.assertEqual({r["support"] for r in self.window._recommendation_rows}, {"Nautilus"})
        self.assertIn("non è una probabilità", self.window.result_details.toPlainText())
        self.assertIn("LIMITI E RISCHI", self.window.result_details.toPlainText())
        self.assertFalse(self.window.champ_boxes["ally_adc"].isEnabled())

    def test_client_visible_picks_apply_then_stale_phase_clears(self):
        from test_draft_client import snapshot
        w=self.window
        w.receive_lcu(snapshot())
        self.assertTrue(w.live_enemy_adc.isEnabled())
        self.assertEqual(w.live_enemy_adc.count(),3)
        self.assertIsNone(w.live_enemy_adc.currentData())
        _select(w.live_enemy_adc,'Caitlyn');_select(w.live_enemy_support,'Lux')
        w.apply_lcu()
        self.assertIsNone(w.last_error)
        self.assertEqual(w.champ_boxes['enemy_adc'].currentData(),'Caitlyn')
        self.assertEqual(w.champ_boxes['ally_support'].currentData(),'Leona')
        self.assertTrue(w._lcu_managed)
        self.assertGreater(w.results.rowCount(),0)
        w.receive_lcu({'connected':True,'phase':'InProgress','session':None})
        self.assertEqual(w.results.rowCount(),0)
        self.assertIsNone(w.champ_boxes['enemy_adc'].currentData())
        self.assertFalse(w.live_enemy_adc.isEnabled())

    def test_client_duplicate_role_mapping_releases_previous_override(self):
        from test_draft_client import snapshot
        w=self.window;w.receive_lcu(snapshot())
        _select(w.live_enemy_adc,'Lux');_select(w.live_enemy_support,'Lux')
        self.assertIsNone(w.live_enemy_adc.currentData())
        self.assertEqual(w.live_enemy_support.currentData(),'Lux')
        self.assertNotEqual(w.champ_boxes['enemy_adc'].currentData(),w.champ_boxes['enemy_support'].currentData())
        self.assertIsNone(w.last_error)

    def test_locked_requested_role_does_not_suggest_a_second_champion(self):
        from test_draft_client import snapshot
        w=self.window;_select(w.mode,'adc');w.receive_lcu(snapshot());w.apply_lcu()
        self.assertEqual(w.results.rowCount(),0)
        self.assertIn('già confermato',w.draft_notice.text())
        _select(w.mode,'duo');w.apply_lcu()
        self.assertEqual(w.results.rowCount(),1)
        self.assertEqual(w._recommendation_rows[0]['adc'],'Ashe')

    def test_flex_does_not_apply_solo_duo_performance_to_order(self):
        from test_draft_client import snapshot
        w=self.window;data=snapshot();data['queue_id']=440;w.personalization.setChecked(True)
        with patch.object(self.service,'recommend',wraps=self.service.recommend) as recommend:
            w.receive_lcu(data);w.apply_lcu()
            self.assertFalse(recommend.call_args.kwargs['personalization'])
        self.assertIn('Normal Draft/Flex',w.draft_notice.text())

    def test_client_follow_waits_for_closed_league_without_error(self):
        w=self.window
        waiting={'connected':False,'phase':'WaitingForClient','session':None,'notice':'In attesa di League.'}
        with patch('botlane.client_connection.read_client_snapshot',return_value=waiting) as client:
            w.poll_lcu();self.wait_until(lambda:not w._workers)
            client.assert_called_once()
        self.assertIsNone(w.last_error);self.assertEqual(w.connection_status.text(),'In attesa di League')
        self.assertEqual(w.results.rowCount(),0)

    def test_duo_analysis_empty_archive_displays_no_invented_rows(self):
        self.window.refresh_duo()
        self.assertIsNone(self.window.last_error)
        self.assertEqual(self.window.duo_table.rowCount(),0)
        self.assertIn('democarry',self.window.duo_notice.text())

    def test_evaluation_runs_in_worker_with_insufficient_history(self):
        self.window.evaluate_performance()
        self.wait_until(lambda:not self.window._workers)
        text=self.window.performance_details.toPlainText()
        self.assertIn('VERIFICA CRONOLOGICA',text)
        self.assertIn('insufficiente',text.lower())

    def test_client_expired_snapshot_is_never_applied(self):
        from test_draft_client import snapshot
        w=self.window;w.receive_lcu(snapshot());w._lcu_snapshot_at=time.monotonic()-16
        w.apply_lcu()
        self.assertIsNone(w._lcu_snapshot);self.assertEqual(w.results.rowCount(),0)
        self.assertIn('scaduta',w.live_notice.text())

    def test_fast_client_failure_releases_busy_flag(self):
        w=self.window;w.lockfile.setText('missing-lockfile')
        with patch('botlane.client_connection.read_client_snapshot',side_effect=RuntimeError('test failure')):
            w.read_lcu();self.wait_until(lambda:not w._workers)
        self.assertFalse(w._lcu_busy);self.assertTrue(w.lcu_button.isEnabled())

    def test_changed_connection_discards_delayed_snapshot(self):
        from test_draft_client import snapshot
        w=self.window;w.lockfile.setText('synthetic-lockfile')
        event=threading.Event()
        def delayed(*args,**kwargs):event.wait(2);return snapshot()
        with patch('botlane.client_connection.read_client_snapshot',side_effect=delayed):
            w.poll_lcu();w.lockfile.setText('new-synthetic-lockfile');event.set();self.wait_until(lambda:not w._workers)
        self.assertIsNone(w.champ_boxes['enemy_adc'].currentData())
        self.assertIsNone(w._lcu_snapshot);self.assertEqual(w.results.rowCount(),0)

    def test_changed_player_discards_old_evaluation_result(self):
        w=self.window;event=threading.Event()
        def delayed(pid):event.wait(2);return {'notice':'OUTDATED_RESULT'}
        with patch.object(self.service,'evaluate_player',side_effect=delayed):
            w.evaluate_performance();w.performance_combo.setCurrentIndex(1-w.performance_combo.currentIndex())
            event.set();self.wait_until(lambda:not w._workers)
        self.assertNotIn('OUTDATED_RESULT',w.performance_details.toPlainText())

    def test_official_outside_knowledge_opponent_and_bans_are_accepted(self):
        from test_draft_client import snapshot
        w=self.window;data=snapshot()
        self.assertIn('Aatrox',w.official);self.assertNotIn('Aatrox',w.champions)
        data['session']['allies'][0]['locked']=False;data['session']['allies'][1]['champion_id']=111
        data['session']['enemies'][0]['champion_id']=266;data['session']['bans']=[84,22]
        _select(w.mode,'adc');w.receive_lcu(data)
        _select(w.live_enemy_adc,'Aatrox');_select(w.live_enemy_support,'Lux')
        self.assertIsNone(w.last_error);self.assertGreater(w.results.rowCount(),0)
        self.assertNotIn('Ashe',{r['adc'] for r in w._recommendation_rows})
        self.assertIn('Aatrox',w.result_details.toPlainText())

    def test_inconsistent_live_draft_clears_previous_results(self):
        from test_draft_client import snapshot
        self.live_example();self.assertGreater(self.window.results.rowCount(),0)
        data=snapshot();data['session']['bans'].append(51);self.window.receive_lcu(data)
        self.assertEqual(self.window.results.rowCount(),0)
        self.assertEqual(self.window.result_details.toPlainText(),'')

    def test_enabled_empty_pool_is_not_silently_ignored(self):
        self.service.save_pool(self.player()["id"], "adc", [], enabled=True)
        self.live_example()
        self.assertIsNone(self.window.last_error)
        self.assertEqual(self.window.results.rowCount(), 0)
        self.assertIn("vuoto", self.window.draft_notice.text())

    def test_sparse_history_displays_no_invented_score(self):
        pid = self.player()["id"]
        with self.service.store() as store:
            store.save_player({"id": pid, "puuid": PUUID_ADC})
            store.import_match(pid, sample_match(), sample_timeline())
        self.window.refresh_state()
        table = self.window.performance_table
        self.assertEqual(table.rowCount(), 1)
        self.assertEqual(table.item(0, 0).text(), "Caitlyn")
        self.assertEqual(table.item(0, 2).text(), "Non stimabile")
        self.assertEqual(table.item(0, 4).text(), "1")
        self.assertIn("sintetici", self.window.performance_details.toPlainText())

    def test_sync_clears_key_and_displays_partial_status(self):
        w = self.window
        fake_key = "RGAPI-SYNTHETIC-NOT-A-REAL-KEY"
        w.api_key.setText(fake_key)
        w.batch.setValue(30)
        w.offset.setValue(100)
        with patch.object(self.service, "start_sync", return_value="synthetic-job") as start:
            w.start_sync()
        self.assertEqual(start.call_args.args[1:], (fake_key, 30, 100, True))
        self.assertEqual(w.api_key.text(), "")
        self.assertFalse(w.sync_button.isEnabled())
        with patch.object(self.service, "job", return_value={"status": "done", "progress": "Fine", "result": {"status": "partial", "api_key": fake_key, "puuid": "PRIVATE", "warnings": ["errore " + fake_key]}}):
            w.poll_sync()
        self.assertIn("partial", w.sync_status.text())
        self.assertNotIn(fake_key, w.sync_report.toPlainText())
        self.assertNotIn("PRIVATE", w.sync_report.toPlainText())
        self.assertTrue(w.sync_button.isEnabled())
        self.assertFalse(w.timer.isActive())
        self.assertNotIn(fake_key, json.dumps(self.service.state()))

    def test_sync_exception_clears_key_and_redacts_error(self):
        fake_key = "RGAPI-SYNTHETIC-NOT-A-REAL-KEY"
        self.window.api_key.setText(fake_key)
        with patch.object(self.service, "start_sync", side_effect=ValueError("Chiave rifiutata " + fake_key)):
            self.window.start_sync()
        self.assertEqual(self.window.api_key.text(), "")
        self.assertNotIn(fake_key, self.window.last_error)
        self.assertTrue(self.window.sync_button.isEnabled())

    def test_developer_portal_opens_only_on_explicit_click(self):
        with patch("desktop.QDesktopServices.openUrl", return_value=True) as open_url:
            self.window.refresh_state()
            open_url.assert_not_called()
            self.window.findChild(QPushButton, "developerPortal").click()
        self.assertEqual(open_url.call_count, 1)
        self.assertEqual(open_url.call_args.args[0].toString(), "https://developer.riotgames.com/")

    def test_sync_cursor_follows_account_and_recent_reset_is_explicit(self):
        first, second = self.service.state()["players"]
        with self.service.store() as store:
            store.set_setting("sync_cursor:" + first["id"], {"next_start": 100, "end_time": 1796000000})
            store.set_setting("sync_cursor:" + second["id"], {"next_start": 300, "end_time": 1796000100})
        self.window.refresh_state(selected_player=first["id"])
        self.assertEqual(self.window.offset.value(), 100)
        _select(self.window.account_combo, second["id"])
        self.assertEqual(self.window.offset.value(), 300)
        self.window.findChild(QPushButton, "recentMatches").click()
        self.assertEqual(self.window.offset.value(), 0)
        self.assertIn("più recenti", self.window.sync_cursor_info.text())
        self.window.api_key.setText("RGAPI-SYNTHETIC-KEY")
        with patch.object(self.service, "start_sync", return_value="synthetic-job") as start:
            self.window.start_sync()
        self.assertEqual(start.call_args.args[0], second["id"])
        self.assertEqual(start.call_args.args[3], 0)
        self.window.timer.stop()
        self.window._job_id = None
        _select(self.window.account_combo, first["id"])
        self.assertEqual(self.window.offset.value(), 100)
        _select(self.window.account_combo, second["id"])
        self.assertEqual(self.window.offset.value(), 300)

    def test_completed_sync_advances_offset_and_next_batch_reuses_snapshot(self):
        pid = self.player()["id"]
        snapshot_time = 1796000000
        with self.service.store() as store:
            store.set_setting("sync_cursor:" + pid, {"next_start": 100, "end_time": snapshot_time})
        self.window.refresh_state(selected_player=pid)
        report = {"status": "completed", "next_start": 200, "end_time": snapshot_time, "imported": 0}
        with patch("botlane.riot_client.sync_player", return_value=report) as sync:
            self.window.api_key.setText("RGAPI-SYNTHETIC-KEY")
            self.window.start_sync()
            first_job = self.window._job_id
            self.wait_until(lambda: self.service.job(first_job)["status"] == "done")
            self.window.poll_sync()
            self.assertEqual(self.window.offset.value(), 200)
            self.assertEqual(sync.call_args.kwargs["start"], 100)
            self.assertEqual(sync.call_args.kwargs["end_time"], snapshot_time)
            self.window.api_key.setText("RGAPI-SYNTHETIC-KEY")
            self.window.start_sync()
            second_job = self.window._job_id
            self.wait_until(lambda: self.service.job(second_job)["status"] == "done")
            self.window.poll_sync()
            self.assertEqual(sync.call_args.kwargs["start"], 200)
            self.assertEqual(sync.call_args.kwargs["end_time"], snapshot_time)
        self.window.close()
        self.window = Window(AppService(self.tmp.name), dialogs=False)
        _select(self.window.account_combo, pid)
        self.assertEqual(self.window.offset.value(), 200)

    def test_preferences_persist_with_personalization_default_opt_in(self):
        self.assertFalse(self.window.personalization.isChecked())
        self.window.personalization.setChecked(True)
        _select(self.window.mode, "support")
        self.window.close()
        self.window = Window(AppService(self.tmp.name), dialogs=False)
        self.assertTrue(self.window.personalization.isChecked())
        self.assertEqual(self.window.mode.currentData(), "support")

    def test_lcu_read_uses_worker_and_sanitizes_display(self):
        caller_thread = threading.get_ident()
        worker_threads = []
        self.window.lockfile.setText("/synthetic/League/lockfile")
        self.window.ca_file.setText("/synthetic/riot-ca.pem")
        def fake_snapshot(*args,**kwargs):
            worker_threads.append(threading.get_ident())
            return {"phase": "ChampSelect", "puuid": "DO-NOT-DISPLAY", "draft": {"visible_champions": [51, 99]}}
        with patch("botlane.client_connection.read_client_snapshot", side_effect=fake_snapshot) as client:
            self.window.read_lcu()
            self.wait_until(lambda: not self.window._workers)
            self.assertEqual(client.call_count,1)
            self.assertEqual(client.call_args.args[0]['lockfile_path'],'/synthetic/League/lockfile')
            self.assertEqual(client.call_args.args[0]['ca_file'],'/synthetic/riot-ca.pem')
        self.assertNotEqual(worker_threads, [caller_thread])
        self.assertEqual(len(worker_threads), 1)
        self.assertIn("ChampSelect", self.window.client_output.toPlainText())
        self.assertNotIn("DO-NOT-DISPLAY", self.window.client_output.toPlainText())
        self.assertTrue(self.window.lcu_button.isEnabled())

    def test_missing_lcu_lockfile_becomes_nonblocking_wait(self):
        with patch('botlane.client_connection.read_client_snapshot',return_value={'connected':False,'phase':'WaitingForClient','session':None}):
            self.window.read_lcu();self.wait_until(lambda:not self.window._workers)
        self.assertIsNone(self.window.last_error)
        self.assertEqual(self.window.connection_status.text(),'In attesa di League')

    def test_match_json_import_from_dialog_refreshes_performance(self):
        pid = self.player()["id"]
        with self.service.store() as store:
            store.save_player({"id": pid, "puuid": PUUID_ADC})
        match = Path(self.tmp.name) / "synthetic-match.json"
        timeline = Path(self.tmp.name) / "synthetic-timeline.json"
        match.write_text(json.dumps(sample_match()), encoding="utf-8")
        timeline.write_text(json.dumps(sample_timeline()), encoding="utf-8")
        with patch("desktop.QFileDialog.getOpenFileNames", side_effect=[([str(match)], "JSON"), ([str(timeline)], "JSON")]):
            self.window.import_matches()
            self.wait_until(lambda: not self.window._workers)
        self.assertIsNone(self.window.last_error)
        self.assertEqual(self.window.performance_table.rowCount(), 1)
        with self.service.store() as store:
            self.assertEqual(store.coverage(pid)["timeline_15_matches"], 1)
        self.assertEqual(json.loads(self.window.tools_output.toPlainText())["imported"], 1)

    def test_legacy_pool_import_keeps_choices_and_discards_ratings(self):
        legacy = Path(self.tmp.name) / "synthetic-legacy-profile.json"
        legacy.write_text(json.dumps({"schema_version": 1, "kind": "botlane-iq-profile", "adc_pool": ["Ashe"], "support_pool": ["Nautilus"], "mastery": {"Ashe": 10}}), encoding="utf-8")
        with patch("desktop.QFileDialog.getOpenFileName", return_value=(str(legacy), "JSON")):
            self.window.import_legacy()
        self.assertIsNone(self.window.last_error)
        self.assertEqual(self.player()["pools"]["adc"]["champions"], ["Ashe"])
        self.assertEqual(self.window.performance_table.rowCount(), 0)
        self.assertIn("non sono stati importati", self.window.tools_output.toPlainText())

    def test_backup_from_dialog_is_a_readable_persistent_archive(self):
        backup = Path(self.tmp.name) / "exported.sqlite"
        with patch("desktop.QFileDialog.getSaveFileName", return_value=(str(backup), "SQLite")):
            self.window.export_backup()
        self.assertIsNone(self.window.last_error)
        self.assertEqual(backup.read_bytes()[:16], b"SQLite format 3\x00")
        from botlane.personal_store import PersonalStore
        with PersonalStore(backup) as store:
            self.assertEqual(len(store.list_players()), 2)

    def test_pick_page_hides_technical_controls_and_details_are_readable(self):
        w=self.window;w.show();self.app.processEvents();self.live_example();self.app.processEvents()
        self.assertEqual(len(w._rendered_cards),3)
        self.assertFalse(w.api_key.isVisible());self.assertFalse(w.results.isVisible());self.assertFalse(w.client_output.isVisible())
        self.assertFalse(w.champ_boxes['enemy_adc'].isVisible());self.assertTrue(w.live_enemy_adc.isVisible())
        self.assertFalse(w.champ_boxes['ally_support'].isVisible())
        details=w.result_details.toPlainText()
        self.assertIn('PIANO DI CORSIA',details);self.assertIn('COPERTURA DEL MATCHUP',details)
        self.assertNotIn('"validated_patch"',details);self.assertNotIn('"mechanical"',details)
        w.toggle_settings();self.assertEqual(w.pages.currentIndex(),1)
        self.assertTrue(w.api_key.isVisible());w.toggle_settings();self.assertEqual(w.pages.currentIndex(),0)

    def test_enemy_role_correction_recalculates_without_button(self):
        w=self.window;self.live_example();before=w._recommendation_rows[0]['score']
        _select(w.live_enemy_adc,'Lux')
        self.wait_until(lambda:not w.draft_timer.isActive())
        self.assertIsNone(w.last_error);self.assertEqual(w.champ_boxes['enemy_adc'].currentData(),'Lux')
        self.assertIsNone(w.live_enemy_support.currentData())
        self.assertNotEqual(before,w._recommendation_rows[0]['score'])

    def test_automatic_role_assignment_and_manual_override_lifecycle(self):
        from test_draft_client import snapshot
        w=self.window;data=snapshot();data['draft_id']='draft-one';w.receive_lcu(data);w.apply_lcu()
        self.assertEqual(w.champ_boxes['enemy_adc'].currentData(),'Caitlyn')
        self.assertIsNone(w.champ_boxes['enemy_support'].currentData())
        self.assertIn('Stima',w.role_labels['enemy_adc'].text())
        _select(w.live_enemy_support,'Lux');w.apply_lcu()
        self.assertEqual(w.champ_boxes['enemy_support'].currentData(),'Lux')
        self.assertIn('Corretto',w.role_labels['enemy_support'].text())
        w.receive_lcu(data);w.apply_lcu();self.assertEqual(w.live_enemy_support.currentData(),'Lux')
        uncertain=snapshot();uncertain['draft_id']=None;w.receive_lcu(uncertain);w.apply_lcu()
        self.assertEqual(w._last_draft_id,'draft-one')
        next_draft=snapshot();next_draft['draft_id']='draft-two';w.receive_lcu(next_draft);w.apply_lcu()
        self.assertIsNone(w.live_enemy_support.currentData());self.assertIsNone(w.champ_boxes['enemy_support'].currentData())

    def test_leaving_draft_clears_all_overrides_and_picks(self):
        from test_draft_client import snapshot
        w=self.window;w.receive_lcu(snapshot());_select(w.live_enemy_support,'Lux')
        w.receive_lcu({'connected':True,'phase':'Lobby','session':None})
        self.assertIsNone(w.live_enemy_support.currentData());self.assertIsNone(w.champ_boxes['enemy_support'].currentData())
        self.assertEqual(w.results.rowCount(),0);self.assertEqual(w.connection_status.text(),'In lobby')
        self.assertFalse(w.live_enemy_support.isEnabled())

    def test_connection_path_survives_reopen_without_saving_bundled_ca_path(self):
        w=self.window;path=str(Path(self.tmp.name)/'League'/'lockfile');w.lockfile.setText(path);w.save_connection_fields()
        settings=self.service.client_settings();self.assertEqual(settings['lockfile_path'],path);self.assertEqual(settings['ca_file'],'')
        w.close();self.window=Window(AppService(self.tmp.name),dialogs=False)
        self.assertEqual(self.window.lockfile.text(),path);self.assertIsNone(self.window.last_error)

    def test_new_install_starts_following_and_waits_silently(self):
        with tempfile.TemporaryDirectory() as fresh:
            service=AppService(fresh)
            with patch('botlane.client_connection.read_client_snapshot',return_value={'connected':False,'phase':'WaitingForClient','session':None}):
                w=Window(service,dialogs=False);self.wait_until(lambda:bool(w._lcu_snapshot))
                self.assertTrue(w.service.client_settings()['auto_connect']);self.assertTrue(w.lcu_timer.isActive())
                self.assertIsNone(w.last_error)
                self.assertEqual(w.state['players'], [])
                self.assertEqual(w.riot_id.text(), '')
                self.assertIsNone(w.adc_player.currentData())
                self.assertIsNone(w.support_player.currentData())
                w.display_name.setText('Test player');w.riot_id.setText('Fixture#TEST')
                w.save_account()
                self.assertIsNone(w.last_error)
                self.assertEqual(len(w.service.state()['players']),1)
                w.close();self.wait_until(lambda:not w._workers)

    def test_closing_before_startup_poll_prevents_new_worker(self):
        with tempfile.TemporaryDirectory() as fresh:
            with patch('botlane.client_connection.read_client_snapshot') as client:
                w=Window(AppService(fresh),dialogs=False);w.close();self.app.processEvents()
                client.assert_not_called();self.assertFalse(w._workers)

    def test_locked_ally_without_strategic_profile_blocks_second_pick(self):
        from test_draft_client import snapshot
        w=self.window;data=snapshot();data['session']['allies'][0]['champion_id']=266
        _select(w.mode,'adc');w.receive_lcu(data);w.apply_lcu()
        self.assertEqual(w.results.rowCount(),0);self.assertEqual(w._rendered_cards,[])
        self.assertIn('Aatrox',w.draft_notice.text());self.assertEqual(w.ally_names['ally_adc'].text(),'Aatrox')

    def test_both_duo_profiles_and_incomplete_matchup_are_presented_honestly(self):
        from botlane.ui_widgets import RecommendationCard
        from PySide6.QtWidgets import QLabel
        item={'adc':'Ashe','support':'Leona','score':55,'known_slots':2,'terms':[],
              'personal_profiles':{'adc':{'score':52.5,'matches':20,'confidence':'LOW'},
                                   'support':{'score':48.1,'matches':12,'confidence':'MEDIUM'}}}
        card=RecommendationCard(item,0,{'Ashe':'Ashe','Leona':'Leona'},'duo',True)
        text=' '.join(x.text() for x in card.findChildren(QLabel))
        self.assertIn('Tuo ADC: 52.5',text);self.assertIn('Tuo support: 48.1',text)
        self.assertIn('affidabilità bassa',text);self.assertIn('affidabilità media',text)
        self.assertIn('Matchup da completare',text);self.assertNotIn('Matchup +0.0',text)
        card.deleteLater()

    def test_no_calculation_without_active_live_draft(self):
        w=self.window
        with patch.object(self.service,'recommend') as recommend:
            w.calculate();w.auto_calculate();recommend.assert_not_called()
        self.assertEqual(w.results.rowCount(),0)

    def test_client_status_changes_and_no_stale_cards(self):
        w=self.window;self.live_example()
        self.assertEqual(w.connection_status.text(),'Champion select');self.assertIn('#62ce99',w.status_dot.styleSheet())
        w.receive_lcu({'connected':True,'phase':'InProgress','session':None})
        self.assertEqual(w.connection_status.text(),'In partita');self.assertIn('#9d9de8',w.status_dot.styleSheet())
        self.assertEqual(w._recommendation_rows,[]);self.assertFalse(w.live_enemy_adc.isEnabled())

    def test_safe_report_removes_nested_credentials(self):
        rendered = _safe_json({"rows": [{"Authorization": "SECRET", "password": "LOCAL_SECRET", "champion": 51}], "error": "RGAPI-SYNTHETIC-KEY"})
        self.assertNotIn("SECRET", rendered)
        self.assertNotIn("RGAPI-", rendered)
        self.assertIn("champion", rendered)


if __name__ == "__main__":
    unittest.main()
