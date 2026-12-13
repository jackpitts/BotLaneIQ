"""Regression tests for real-world Riot frame drift and backfill without data loss."""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from botlane.timeline_frames import frame_near_15
from botlane.personal_store import PersonalStore
from botlane.riot_client import backfill_timeline_15, RiotError, SyncCancelled
from fixtures_personal import PUUID_ADC, sample_match, sample_timeline

class FakeAPI:
    def __init__(self):
        self.matches=[]
        self.timelines=[]
        self.fail_mid=None
        self.fail_code=None
    def match(self, mid, platform):
        self.matches.append((mid,platform))
        if mid==self.fail_mid:
            if self.fail_code=='cancelled': raise SyncCancelled()
            raise RiotError('Synthetic error',code=self.fail_code or 'network',status=429)
        return sample_match(mid)
    def timeline(self, mid, platform):
        self.timelines.append((mid,platform))
        return sample_timeline(mid,timestamp=900231)

class FrameSelectionTests(unittest.TestCase):
    def test_real_riot_timestamp_900207_is_selected(self):
        self.assertEqual(frame_near_15([{'timestamp':840200},{'timestamp':900207}])['timestamp'],900207)
    def test_nearest_prefers_earlier_on_a_tie(self):
        self.assertEqual(frame_near_15([{'timestamp':890000},{'timestamp':910000}])['timestamp'],890000)
    def test_larger_drift_allowed_but_not_very_far(self):
        self.assertEqual(frame_near_15([{'timestamp':913235}])['timestamp'],913235)
        self.assertIsNone(frame_near_15([{'timestamp':820000},{'timestamp':980000}]))
    def test_invalid_timestamp_fails(self):
        for time in (None,float('nan'),True,-1,'900207'):
            with self.subTest(time=time):
                with self.assertRaises(ValueError):
                    frame_near_15([{'timestamp':time}])

class BackfillTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.store=PersonalStore(Path(self.temp.name)/'profiles.sqlite')
        self.player=self.store.save_player({'display_name':'Synthetic', 'game_name':'Synthetic',
                                              'tag_line':'TEST', 'platform':'EUW1','puuid':PUUID_ADC})
        self.api=FakeAPI()
    def tearDown(self):
        self.store.close()
        self.temp.cleanup()
    def seed(self,count,with_bad_timeline=False):
        for n in range(count):
            mid=f'EUW1_{900001000+n}'
            raw=sample_match(mid)
            if with_bad_timeline:
                # Reproduces old importer: timeline is marked present but the
                # timestamp was outside the old [895000,900000] window.
                self.store.import_match(self.player['id'],raw,sample_timeline(mid,timestamp=900231))
                with self.store.db:
                    self.store.db.execute('UPDATE observations SET metrics_json=REPLACE(metrics_json, \'"gold_diff_15":200.0\', \'"gold_diff_15":null\') WHERE match_id=?', (mid,))
                    self.store.db.execute('UPDATE observations SET metrics_json=REPLACE(metrics_json, \'"xp_diff_15":100.0\', \'"xp_diff_15":null\') WHERE match_id=?', (mid,))
                    self.store.db.execute('UPDATE observations SET metrics_json=REPLACE(metrics_json, \'"cs_diff_15":5.0\', \'"cs_diff_15":null\') WHERE match_id=?', (mid,))
            else:
                self.store.import_match(self.player['id'],raw)
    def test_timestamp_fix_populates_stats_from_realistic_frame(self):
        mid='EUW1_900001001'
        self.store.import_match(self.player['id'],sample_match(mid),sample_timeline(mid,timestamp=900207))
        self.assertEqual(self.store.coverage(self.player['id'])['timeline_15_matches'],1)
    def test_backfill_increments_15_without_duplicating_matches(self):
        self.seed(3)
        a=backfill_timeline_15(self.store,self.player['id'],'synthetic',max_matches=2,client=self.api)
        self.assertEqual(a['updated_timeline'],2)
        self.assertEqual(a['remaining'],1)
        self.assertEqual(a['coverage']['total_matches'],3)
        b=backfill_timeline_15(self.store,self.player['id'],'synthetic',max_matches=5,client=self.api)
        self.assertEqual(b['updated_timeline'],1)
        self.assertEqual(b['remaining'],0)
        self.assertEqual(b['coverage']['timeline_15_matches'],3)
        self.assertEqual(self.store.coverage(self.player['id'])['unique_matches'],3)
        c=backfill_timeline_15(self.store,self.player['id'],'synthetic',client=self.api)
        self.assertEqual(c['selected'],0)
        self.assertEqual(len(self.api.matches),3)
    def test_old_has_timeline_true_and_missing_15_is_repairable(self):
        # Import with a 10-minute frame (has_timeline true, no 15-minute metrics).
        mid='EUW1_900001023'
        self.store.import_match(self.player['id'],sample_match(mid),sample_timeline(mid,timestamp=600000))
        self.assertEqual(self.store.coverage(self.player['id'])['timeline_15_matches'],0)
        a=backfill_timeline_15(self.store,self.player['id'],'synthetic',client=self.api)
        self.assertEqual(a['updated_timeline'],1)
        self.assertEqual(a['coverage']['timeline_15_matches'],1)
    def test_retryable_error_preserves_unprocessed_matches_for_resume(self):
        self.seed(3)
        self.api.fail_mid='EUW1_900001001';self.api.fail_code='rate_limited'
        a=backfill_timeline_15(self.store,self.player['id'],'synthetic',client=self.api)
        self.assertEqual(a['status'],'partial')
        self.assertEqual(a['updated_timeline'],1)
        self.assertEqual(a['remaining'],2)
        self.api.fail_mid=None
        b=backfill_timeline_15(self.store,self.player['id'],'synthetic',client=self.api)
        self.assertEqual(b['updated_timeline'],2)
        self.assertEqual(b['remaining'],0)
        self.assertEqual(b['coverage']['total_matches'],3)
    def test_cancel_does_not_consume_first_record(self):
        self.seed(2)
        flag=threading.Event();flag.set()
        a=backfill_timeline_15(self.store,self.player['id'],'synthetic',client=self.api,cancel=flag)
        self.assertEqual(a['status'],'cancelled')
        self.assertEqual(a['remaining'],2)
        self.assertEqual(len(self.api.matches),0)

class ServiceJobTests(unittest.TestCase):
    def test_backfill_job_does_not_change_snapshot_cursor(self):
        import time
        from fixtures_personal import service_with_test_profiles
        with tempfile.TemporaryDirectory() as tmp:
            service=service_with_test_profiles(tmp)
            pid=service.state()['players'][0]['id']
            with service.store() as db:
                db.set_setting('sync_cursor:'+pid,{'next_start':137,'end_time':1796000123})
            result={'status':'completed','scanned':1,'updated_timeline':1,'coverage':{}}
            with patch('botlane.riot_client.backfill_timeline_15',return_value=result) as mocked:
                jobid=service.start_backfill_15(pid,'SYNTHETIC_KEY',50)
                deadline=time.monotonic()+3
                while time.monotonic()<deadline and service.job(jobid)['status']=='running':
                    time.sleep(.005)
                job=service.job(jobid)
                self.assertEqual(job['status'],'done')
                self.assertEqual(job['result']['updated_timeline'],1)
                self.assertEqual(mocked.call_args.kwargs['max_matches'],50)
                with service.store() as db:
                    self.assertEqual(db.get_setting('sync_cursor:'+pid),
                                     {'next_start':137,'end_time':1796000123})
            service.shutdown()

if __name__=='__main__': unittest.main()
