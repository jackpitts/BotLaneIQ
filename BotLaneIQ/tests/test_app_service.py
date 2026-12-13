"""Application-level integration tests. All histories are explicitly synthetic.

No Riot API calls or credentials are used. Each test has an isolated data folder.
"""
import copy
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
import sqlite3
from unittest.mock import patch

from botlane.app_service import AppService
from botlane.personal_store import PersonalStore
from botlane.backup import restore_backup
from fixtures_personal import sample_match, sample_timeline, PUUID_ADC, PUUID_SUPPORT


DAY = 86_400_000
NOW = int(time.time() * 1000)


class AppServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.directory = Path(self.tmp.name)
        self.app = AppService(self.directory / 'app')
        self.adc = self.app.save_player({'display_name': 'Synthetic Carry', 'game_name': 'SyntheticCarry',
                                         'tag_line': 'TEST', 'platform': 'EUW1', 'puuid': PUUID_ADC})
        self.support = self.app.save_player({'display_name': 'Synthetic Support', 'game_name': 'SyntheticSupport',
                                             'tag_line': 'TEST', 'platform': 'EUW1', 'puuid': PUUID_SUPPORT})

    def tearDown(self):
        self.app.shutdown()
        self.tmp.cleanup()

    def _history(self, n=20, *, champion='Caitlyn', champion_id=51, start_index=0,
                 player_id=None, age_days=2):
        player_id = player_id or self.adc['id']
        with self.app.store() as store:
            for i in range(start_index, start_index+n):
                mid = f'EUW1_{910000000+i}'
                raw = sample_match(mid, start_ms=NOW-age_days*DAY-i*60000)
                own = raw['info']['participants'][3]
                own['championName'], own['championId'] = champion, champion_id
                if i % 2:
                    for part in raw['info']['participants']:
                        part['win'] = not part['win']
                store.import_match(player_id, raw, sample_timeline(mid), source='Synthetic application test')

    def _draft(self):
        return {'mode': 'adc', 'enemy_adc': 'Ezreal', 'enemy_support': 'Lux',
                'ally_support': 'Nautilus', 'bans': []}

    def test_fresh_install_starts_empty_and_remains_empty(self):
        root = self.directory / 'fresh'
        a = AppService(root)
        self.assertEqual(a.state()['players'], [])
        self.assertNotIn('adc_player', a.state()['preferences'])
        self.assertEqual(a.reference_matchups.summary()['matches'], 0)
        self.assertEqual(a.personal_matchups.summary()['matches'], 0)
        a.shutdown()
        b = AppService(root)
        self.assertEqual(b.state()['players'], [])
        b.shutdown()

    def test_profiles_pools_and_preferences_survive_reopening(self):
        self.app.save_pool(self.adc['id'], 'adc', ['Caitlyn', 'Jinx'])
        self.app.save_pool(self.support['id'], 'support', ['Lulu', 'Nautilus'])
        self.app.save_preferences({'adc_player': self.adc['id'], 'support_player': self.support['id'],
                                  'mode': 'duo', 'personalization': False})
        self._history()
        reopened = AppService(self.directory / 'app')
        state = reopened.state()
        players = {p['id']: p for p in state['players']}
        self.assertEqual(players[self.adc['id']]['pools']['adc']['champions'], ['Caitlyn', 'Jinx'])
        self.assertEqual(players[self.support['id']]['pools']['support']['champions'], ['Lulu', 'Nautilus'])
        self.assertEqual(state['preferences']['adc_player'], self.adc['id'])
        self.assertEqual(players[self.adc['id']]['coverage']['total_matches'], 20)
        reopened.shutdown()

    def test_selected_player_pool_is_used_and_request_cannot_override_it(self):
        self.app.save_pool(self.adc['id'], 'adc', ['Caitlyn'])
        self.app.save_pool(self.support['id'], 'adc', ['Jinx'])
        malicious = dict(self._draft(), adc_pool=['Ashe'])
        first = self.app.recommend(malicious, adc_player=self.adc['id'])
        second = self.app.recommend(malicious, adc_player=self.support['id'])
        self.assertEqual([r['adc'] for r in first['results']], ['Caitlyn'])
        self.assertEqual([r['adc'] for r in second['results']], ['Jinx'])

    def test_duo_pools_and_bans_apply_to_correct_roles(self):
        self.app.save_pool(self.adc['id'], 'adc', ['Caitlyn', 'Jinx'])
        self.app.save_pool(self.support['id'], 'support', ['Nautilus', 'Lulu'])
        result = self.app.recommend({'mode': 'duo', 'enemy_adc': 'Ezreal', 'enemy_support': 'Lux',
                                     'bans': ['Caitlyn']}, self.adc['id'], self.support['id'])
        self.assertEqual({r['adc'] for r in result['results']}, {'Jinx'})
        self.assertEqual({r['support'] for r in result['results']}, {'Nautilus', 'Lulu'})

    def test_explicit_empty_pool_yields_no_candidates_until_filter_disabled(self):
        self.app.save_pool(self.adc['id'], 'adc', [], enabled=True)
        empty = self.app.recommend(self._draft(), adc_player=self.adc['id'])
        self.assertEqual(empty['evaluated'], 0)
        self.assertEqual(empty['results'], [])
        self.app.save_pool(self.adc['id'], 'adc', [], enabled=False)
        self.assertGreater(self.app.recommend(self._draft(), adc_player=self.adc['id'])['evaluated'], 0)

    def test_fixed_ally_is_not_removed_by_a_different_personal_pool(self):
        self.app.save_pool(self.adc['id'], 'adc', ['Caitlyn'])
        self.app.save_pool(self.support['id'], 'support', [], enabled=True)
        result = self.app.recommend(self._draft(), self.adc['id'], self.support['id'])
        self.assertEqual(len(result['results']), 1)
        self.assertEqual(result['results'][0]['support'], 'Nautilus')

    def test_incorrect_pool_role_and_non_boolean_switches_are_rejected(self):
        with self.assertRaises(ValueError):
            self.app.save_pool(self.adc['id'], 'adc', ['Nautilus'])
        with self.assertRaises(ValueError):
            self.app.save_pool(self.adc['id'], 'adc', ['Caitlyn'], enabled='false')
        with self.assertRaises(ValueError):
            self.app.recommend(self._draft(), personalization='false')

    def test_manual_mastery_cannot_change_recommendations(self):
        for key in ('mastery_adc', 'mastery_support'):
            with self.assertRaisesRegex(ValueError, 'manuale'):
                self.app.recommend(dict(self._draft(), **{key: {'Caitlyn': 5}}))

    def test_legacy_import_keeps_pool_but_discards_manual_ratings(self):
        payload = {'schema_version': 1, 'kind': 'botlane-iq-profile',
                   'adc_pool': ['Caitlyn'], 'support_pool': ['Nautilus'],
                   'mastery_adc': {'Caitlyn': 5}, 'mastery_support': {'Nautilus': 1}}
        report = self.app.import_legacy_pool(self.adc['id'], payload)
        self.assertIn('non sono stati importati', report['notice'])
        p = self.app.performance(self.adc['id'])
        self.assertEqual(p['profiles'], [])
        result = self.app.recommend(self._draft(), adc_player=self.adc['id'], personalization=True)
        self.assertFalse(any(t['group'] == 'personal' for t in result['results'][0]['terms']))

    def test_imported_history_produces_automatic_profile_without_crossing_players(self):
        self._history()
        result = self.app.performance(self.adc['id'], now_ms=NOW)
        self.assertEqual(result['included_matches'], 20)
        self.assertTrue(result['synthetic'])
        self.assertEqual(result['profiles'][0]['champion'], 'Caitlyn')
        self.assertIsNotNone(result['profiles'][0]['score'])
        self.assertEqual(result['profiles'][0]['status'], 'provisional')
        self.assertEqual(self.app.performance(self.support['id'], now_ms=NOW)['profiles'], [])

    def test_asof_profile_excludes_later_matches_and_declares_coverage_scope(self):
        self._history(10, age_days=20)
        self._history(10, start_index=100, age_days=2)
        cutoff = NOW - 10*DAY
        report = self.app.performance(self.adc['id'], now_ms=cutoff)
        self.assertEqual(report['included_matches'], 10)
        self.assertTrue(all(p['last_played_ms'] <= cutoff for p in report['profiles']))
        self.assertIsNone(report['profiles'][0]['score'])  # No 12-game role reference yet.
        self.assertEqual(report.get('as_of_ms'), cutoff)
        self.assertIn('coverage_scope', report)

    def test_personalization_is_off_by_default_and_terms_reconcile(self):
        self._history()
        self.app.save_pool(self.adc['id'], 'adc', ['Caitlyn', 'Jinx'])
        actual = self.app.recommend(self._draft(), adc_player=self.adc['id'])
        baseline = self.app.engine.recommend(dict(self._draft(), adc_pool=['Caitlyn', 'Jinx']))
        self.assertFalse(actual['personalization_enabled'])
        self.assertEqual([(x['adc'], x['score']) for x in actual['results']],
                         [(x['adc'], x['score']) for x in baseline['results']])
        for item in actual['results']:
            self.assertFalse(any(t['group'] == 'personal' for t in item['terms']))
            self.assertAlmostEqual(item['score'], 50 + sum(t['points'] for t in item['terms']), places=2)

    def test_personalization_delta_is_bounded_even_for_extreme_profile(self):
        self.app.save_pool(self.adc['id'], 'adc', ['Caitlyn'])
        extreme = {'profiles': [{'champion': 'Caitlyn', 'role': 'adc', 'score': 100000,
                                 'confidence_value': 1000}]}
        with patch('botlane.app_service.build_profiles', return_value=extreme):
            result = self.app.recommend(self._draft(), adc_player=self.adc['id'], personalization=True)
        row = result['results'][0]
        automatic = [t for t in row['terms'] if t['group'] == 'personal']
        self.assertEqual(len(automatic), 1)
        self.assertLessEqual(abs(automatic[0]['points']), 5)
        self.assertLessEqual(abs(row['score'] - row['strategic_score']), 5.01)
        self.assertAlmostEqual(row['score'], 50+sum(t['points'] for t in row['terms']), places=2)

    def test_wrong_profile_cannot_receive_another_accounts_match(self):
        wrong = self.app.save_player({'display_name': 'Wrong account', 'game_name': 'Wrong',
                                     'tag_line': 'TEST', 'platform': 'EUW1', 'puuid': 'NOT_IN_FIXTURE'})
        path = self.directory / 'fixture.json'
        path.write_text(json.dumps(sample_match()), encoding='utf-8')
        report = self.app.import_files(wrong['id'], [str(path)])
        self.assertEqual(report['imported'], 0)
        self.assertEqual(len(report['errors']), 1)
        self.assertEqual(report['coverage']['total_matches'], 0)

    def test_file_import_deduplicates_and_can_later_add_timeline(self):
        game_path, timeline_path = self.directory/'match.json', self.directory/'timeline.json'
        game_path.write_text(json.dumps(sample_match()), encoding='utf-8')
        timeline_path.write_text(json.dumps(sample_timeline()), encoding='utf-8')
        a = self.app.import_files(self.adc['id'], [str(game_path)])
        b = self.app.import_files(self.adc['id'], [str(game_path)], [str(timeline_path)])
        self.assertEqual(a['imported'], 1)
        self.assertEqual(b['imported'], 0)
        self.assertEqual(b['results'][0]['status'], 'updated_timeline')
        self.assertEqual(b['coverage']['total_matches'], 1)
        self.assertEqual(b['coverage']['timeline_15_matches'], 1)

    def test_linked_account_identity_cannot_be_replaced_silently(self):
        self._history()
        with self.assertRaises(ValueError):
            self.app.save_player(dict(self.adc, puuid='OTHER_ACCOUNT'))
        with self.assertRaises(ValueError):
            self.app.save_player({'id': self.adc['id'], 'game_name': 'AnotherName'})
        self.assertEqual(self.app.performance(self.adc['id'])['included_matches'], 20)

    def test_backup_contains_saved_data_without_a_live_connection(self):
        self._history()
        self.app.save_pool(self.adc['id'], 'adc', ['Caitlyn'])
        backup = self.directory / 'backup.sqlite'
        self.app.backup(backup)
        store = PersonalStore(backup)
        try:
            self.assertEqual(store.coverage(self.adc['id'])['total_matches'], 20)
            self.assertEqual(store.get_pool(self.adc['id'], 'adc')['champions'], ['Caitlyn'])
        finally:
            store.close()

    def test_restore_replaces_only_after_validating_and_keeps_previous_copy(self):
        self._history()
        source = self.directory/'good-backup.sqlite'
        self.app.backup(source)
        destination = self.directory/'restore-target.sqlite'
        old = PersonalStore(destination)
        old.save_player({'display_name':'Old', 'game_name':'Old', 'tag_line':'TEST', 'platform':'EUW1'})
        old.close()
        restore_backup(source, destination)
        restored = PersonalStore(destination)
        try:
            self.assertEqual(restored.coverage(self.adc['id'])['total_matches'], 20)
        finally:
            restored.close()
        self.assertTrue(destination.with_suffix('.before-restore.sqlite').exists())

    def test_restore_invalid_bytes_leaves_existing_data_untouched(self):
        destination = self.directory/'valid.sqlite'
        self.app.backup(destination)
        before = destination.read_bytes()
        bad = self.directory/'damaged.sqlite'
        bad.write_bytes(b'Not a database')
        with self.assertRaises((ValueError, sqlite3.DatabaseError)):
            restore_backup(bad, destination)
        self.assertEqual(destination.read_bytes(), before)

    def test_restore_valid_sqlite_with_wrong_schema_cannot_replace_user_data(self):
        destination = self.directory/'valid.sqlite'
        self.app.backup(destination)
        before = destination.read_bytes()
        bad = self.directory/'wrong-schema.sqlite'
        with sqlite3.connect(bad) as db:
            for name in ('players','pools','observations','mastery','settings'):
                db.execute(f'CREATE TABLE {name} (unrelated_column TEXT)')
            db.execute('PRAGMA user_version=2')
        with self.assertRaises(ValueError):
            restore_backup(bad, destination)
        self.assertEqual(destination.read_bytes(), before)

    def _wait_job(self, job_id):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            job = self.app.job(job_id)
            if job['status'] not in ('running', 'cancelling'):
                return job
            threading.Event().wait(0.01)
        self.fail('Offline test worker did not finish in time')

    def test_sync_report_error_is_not_presented_as_success(self):
        report = {'status': 'error', 'errors': [{'message': 'Accesso negato'}],
                  'next_start': 0, 'end_time': 123, 'more_possible': True}
        with patch('botlane.riot_client.sync_player', return_value=report):
            job = self._wait_job(self.app.start_sync(self.adc['id'], 'SYNTHETIC-INVALID-KEY'))
        self.assertEqual(job['status'], 'error')
        self.assertEqual(job['result']['status'], 'error')

    def test_resume_reuses_persisted_history_snapshot_anchor(self):
        report = {'status': 'completed', 'errors': [], 'next_start': 100,
                  'end_time': 1796000000, 'more_possible': True}
        with patch('botlane.riot_client.sync_player', return_value=report):
            self._wait_job(self.app.start_sync(self.adc['id'], 'SYNTHETIC-INVALID-KEY'))
        reopened = AppService(self.directory/'app')
        try:
            with patch('botlane.riot_client.sync_player', return_value=dict(report, next_start=200)) as sync:
                job_id = reopened.start_sync(self.adc['id'], 'SYNTHETIC-INVALID-KEY', start=100)
                deadline = time.monotonic()+3
                while reopened.job(job_id)['status'] in ('running','cancelling') and time.monotonic()<deadline:
                    threading.Event().wait(0.01)
                self.assertEqual(sync.call_args.kwargs['end_time'], 1796000000)
                self.assertEqual(sync.call_args.kwargs['start'], 100)
        finally:
            reopened.shutdown()

    def test_trimmed_credential_is_redacted_from_unexpected_worker_error(self):
        key = 'SYNTHETIC-CREDENTIAL-FOR-REDACTION-TEST'
        def fake_sync(_db, _player, received_key, **kwargs):
            raise RuntimeError('Unexpected transport echo: '+received_key)
        with patch('botlane.riot_client.sync_player', side_effect=fake_sync):
            job = self._wait_job(self.app.start_sync(self.adc['id'], '  '+key+'  '))
        self.assertEqual(job['status'], 'error')
        self.assertNotIn(key, json.dumps(job))
        self.assertNotIn(key.encode(), self.app.db_path.read_bytes())


if __name__ == '__main__':
    unittest.main()
