"""One-pass lane-stat import and automatic rescan repair: synthetic data only.

These regression checks ensure a NEW player's first synchronization already
stores the 15-minute metrics; the manual "backfill" command is not needed.
"""
from pathlib import Path
import tempfile
import unittest

from botlane.personal_store import PersonalStore
from botlane.riot_client import sync_player, backfill_timeline_15
from fixtures_personal import PUUID_ADC, sample_match, sample_timeline


class RealisticAPI:
    def __init__(self, *, n=2, timestamp=900207):
        self.ids = [f'EUW1_{910000000+i}' for i in range(n)]
        self.timestamp = timestamp
        self.match_calls = []
        self.timeline_calls = []
    def resolve_account(self, game_name, tag_line, platform):
        return {'puuid': PUUID_ADC, 'gameName': game_name, 'tagLine': tag_line}
    def match_ids(self, puuid, platform, *, start, count, **kw):
        return self.ids[start:start+count]
    def match(self, mid, platform):
        self.match_calls.append(mid)
        return sample_match(mid)
    def timeline(self, mid, platform):
        self.timeline_calls.append(mid)
        return sample_timeline(mid, timestamp=self.timestamp)
    def mastery(self, puuid, platform):
        return []


class SyncMetricsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = PersonalStore(Path(self.tmp.name)/'history.sqlite')
        self.player = self.db.save_player({
            'display_name': 'Synthetic', 'game_name': 'Synthetic',
            'tag_line': 'TEST', 'platform': 'EUW1'})
    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()
    def sync(self, api, *, with_timelines=True):
        return sync_player(self.db, self.player['id'], 'synthetic-only',
                           client=api, with_timelines=with_timelines,
                           max_matches=10, start=0, end_time=1799000000)

    def test_new_profile_first_sync_has_lane_stats_no_second_recovery(self):
        api = RealisticAPI(n=2, timestamp=900231)
        report = self.sync(api)
        self.assertEqual(report['status'], 'completed')
        self.assertTrue(report['timelines_requested'])
        self.assertEqual(report['imported'], 2)
        self.assertEqual(report['lane15_attempted'], 2)
        self.assertEqual(report['lane15_available'], 2)
        self.assertEqual(report['lane15_complete'], 2)
        self.assertEqual(report['lane15_added'], 2)
        self.assertEqual(report['lane15_missing'], 0)
        self.assertEqual(report['coverage']['timeline_matches'], 2)
        self.assertEqual(report['coverage']['timeline_15_matches'], 2)
        for row in self.db.observations(self.player['id']):
            self.assertEqual(row['metrics']['gold_diff_15'], 200.0)
            self.assertEqual(row['metrics']['cs_diff_15'], 5.0)
            self.assertEqual(row['metrics']['xp_diff_15'], 100.0)
        self.assertEqual(len(api.timeline_calls), 2)
        # A normal refresh does not re-download already-complete timelines.
        repeat = self.sync(api)
        self.assertEqual(repeat['imported'], 0)
        self.assertEqual(repeat['duplicates'], 2)
        self.assertEqual(len(api.timeline_calls), 2)

    def test_opt_out_then_rescan_with_timelines_enriches_existing_history(self):
        api = RealisticAPI(n=1)
        without = self.sync(api, with_timelines=False)
        self.assertFalse(without['timelines_requested'])
        self.assertEqual(without['lane15_attempted'], 0)
        self.assertEqual(without['coverage']['timeline_15_matches'], 0)
        self.assertEqual(len(api.timeline_calls), 0)
        with_lane = self.sync(api, with_timelines=True)
        self.assertEqual(with_lane['updated_timeline'], 1)
        self.assertEqual(with_lane['lane15_available'], 1)
        self.assertEqual(with_lane['coverage']['timeline_15_matches'], 1)
        self.assertEqual(with_lane['coverage']['total_matches'], 1)

    def test_old_timeline_with_missing_lane_is_rechecked_in_normal_sync(self):
        api = RealisticAPI(n=1, timestamp=600000)
        first = self.sync(api)
        self.assertEqual(first['status'], 'partial')
        self.assertEqual(first['lane15_missing'], 1)
        self.assertEqual(first['coverage']['timeline_15_matches'], 0)
        self.assertTrue(first['warnings'])
        api.timestamp = 900207
        second = self.sync(api)
        self.assertEqual(second['lane15_rechecked'], 1)
        self.assertEqual(second['updated_timeline'], 1)
        self.assertEqual(second['lane15_added'], 1)
        self.assertEqual(second['coverage']['timeline_15_matches'], 1)
        self.assertEqual(second['coverage']['total_matches'], 1)
        self.assertEqual(len(api.timeline_calls), 2)
        third = self.sync(api)
        self.assertEqual(third['duplicates'], 1)
        self.assertEqual(len(api.timeline_calls), 2)

    def test_genuinely_missing_frame_not_fabricated_and_retry_bounded(self):
        api = RealisticAPI(n=1, timestamp=600000)
        first = self.sync(api)
        self.assertEqual(first['lane15_missing'], 1)
        self.assertEqual(first['coverage']['timeline_15_matches'], 0)
        second = self.sync(api)
        self.assertEqual(second['lane15_rechecked'], 1)
        self.assertEqual(second['lane15_missing'], 1)
        third = self.sync(api)
        self.assertEqual(third['duplicates'], 1)
        self.assertEqual(len(api.timeline_calls), 2)
        # The manual recovery remains independently usable if Riot changes.
        api.timestamp = 900231
        repair = backfill_timeline_15(self.db, self.player['id'], 'synthetic-only',
                                      client=api, max_matches=1)
        self.assertEqual(repair['updated_timeline'], 1)
        self.assertEqual(repair['coverage']['timeline_15_matches'], 1)

    def test_unrelated_role_does_not_trigger_lane15_diagnostic(self):
        api = RealisticAPI(n=1)
        original_match = api.match
        def top_match(mid, platform):
            body = original_match(mid, platform)
            body['info']['participants'][3]['teamPosition'] = 'UNKNOWN'
            return body
        api.match = top_match
        result = self.sync(api)
        self.assertEqual(result['lane15_attempted'], 0)
        self.assertEqual(result['lane15_missing'], 0)
        self.assertEqual(result['status'], 'completed')

if __name__ == '__main__':
    unittest.main()
