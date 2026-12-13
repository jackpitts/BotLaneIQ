"""Offline regression tests for resumable batch boundaries and partial data."""
from pathlib import Path
import tempfile
import unittest

from botlane.personal_store import PersonalStore
from botlane.riot_client import sync_player, RiotError, SyncCancelled
from fixtures_personal import PUUID_ADC, sample_match, sample_timeline


class SnapshotAPI:
    def __init__(self):
        self.ids = ['EUW1_940000001', 'EUW1_940000002']
        self.fail_match = None
        self.fail_timeline = None
        self.failure_code = 'authorization'
        self.invalid_mastery = False
        self.pages = []

    def resolve_account(self, *args):
        return {'puuid': PUUID_ADC, 'gameName': 'Synthetic', 'tagLine': 'TEST'}

    def match_ids(self, puuid, platform, **kwargs):
        self.pages.append(kwargs)
        return self.ids[kwargs['start']:kwargs['start']+kwargs['count']]

    def match(self, mid, platform):
        if mid == self.fail_match:
            if self.failure_code == 'cancelled':
                raise SyncCancelled()
            raise RiotError('Synthetic failed request', code=self.failure_code,
                            status=404 if self.failure_code == 'not_found' else 403)
        return sample_match(mid)

    def timeline(self, mid, platform):
        if mid == self.fail_timeline:
            raise RiotError('Synthetic timeline failure', code=self.failure_code)
        return sample_timeline(mid)

    def mastery(self, puuid, platform):
        return [{'championId': 51, 'championPoints': -100}] if self.invalid_mastery else []


class SyncResumeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = PersonalStore(Path(self.tmp.name)/'profiles.sqlite')
        self.player = self.store.save_player({'display_name':'Synthetic', 'game_name':'Synthetic',
                                              'tag_line':'TEST', 'platform':'EUW1'})
        self.api = SnapshotAPI()

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def sync(self, **kwargs):
        return sync_player(self.store, self.player['id'], 'unused-not-a-key', client=self.api,
                           end_time=1799000000, **kwargs)

    def test_final_match_authorization_failure_does_not_skip_it_on_resume(self):
        self.api.fail_match = self.api.ids[-1]
        first = self.sync()
        self.assertEqual(first['imported'], 1)
        self.assertEqual(first['next_start'], 1)
        self.api.fail_match = None
        second = self.sync(start=first['next_start'])
        self.assertEqual(second['imported'], 1)
        self.assertEqual(second['next_start'], 2)
        self.assertFalse(second['more_possible'])
        self.assertEqual(self.store.coverage(self.player['id'])['total_matches'], 2)

    def test_network_failure_at_final_record_can_be_retried(self):
        self.api.fail_match = self.api.ids[-1]
        self.api.failure_code = 'network'
        first = self.sync()
        self.assertEqual(first['next_start'], 1)
        self.api.fail_match = None
        second = self.sync(start=first['next_start'])
        self.assertEqual(second['imported'], 1)

    def test_temporarily_unavailable_match_stops_at_retryable_index(self):
        self.api.fail_match = self.api.ids[0]
        self.api.failure_code = 'unavailable'
        result = self.sync()
        self.assertEqual(result['next_start'], 0)
        self.assertEqual(result['imported'], 0)
        self.assertEqual(result['scanned'], 1)

    def test_missing_match_advances_with_explicit_skip_not_an_endless_retry(self):
        self.api.fail_match = self.api.ids[-1]
        self.api.failure_code = 'not_found'
        result = self.sync()
        self.assertEqual(result['next_start'], 2)
        self.assertEqual(result['skipped'], 1)
        self.assertEqual(result['status'], 'partial')
        self.assertFalse(result['more_possible'])
        resumed = self.sync(start=result['next_start'])
        self.assertEqual(resumed['scanned'], 0)
        self.assertFalse(resumed['more_possible'])

    def test_failed_timeline_preserves_details_and_retryable_index(self):
        self.api.fail_timeline = self.api.ids[-1]
        self.api.failure_code = 'rate_limited'
        first = self.sync()
        self.assertEqual(first['imported'], 2)
        self.assertEqual(first['next_start'], 1)
        self.assertEqual(self.store.coverage(self.player['id'])['timeline_matches'], 1)
        self.api.fail_timeline = None
        second = self.sync(start=first['next_start'])
        self.assertEqual(second['updated_timeline'], 1)
        self.assertEqual(second['imported'], 0)
        self.assertEqual(self.store.coverage(self.player['id'])['total_matches'], 2)
        self.assertEqual(self.store.coverage(self.player['id'])['timeline_matches'], 2)

    def test_cancel_during_match_leaves_current_index_for_resume(self):
        self.api.fail_match = self.api.ids[-1]
        self.api.failure_code = 'cancelled'
        result = self.sync()
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(result['next_start'], 1)
        self.assertEqual(result['imported'], 1)

    def test_invalid_mastery_returns_partial_report_with_imports_intact(self):
        self.api.invalid_mastery = True
        result = self.sync()
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['imported'], 2)
        self.assertFalse(result['mastery_updated'])
        self.assertTrue(any(error['stage'] == 'mastery' for error in result['errors']))
        self.assertEqual(result['coverage']['total_matches'], 2)


if __name__ == '__main__':
    unittest.main()
