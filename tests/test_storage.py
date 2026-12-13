"""Synthetic fixtures only. None of these fixtures is bundled as real match data."""
import copy
import json
import unittest
from botlane.storage import connect,import_match,exact_stats,export_aggregates,wilson

def fixture(match_id='EUW1_10001',duration=1800):
    people=[]
    names=[('Aatrox','LeeSin','Ahri','Samira','Nautilus'),('Garen','Amumu','Annie','Caitlyn','Lux')]
    for team,nameset in zip((100,200),names):
        for role,name in zip(('TOP','JUNGLE','MIDDLE','BOTTOM','UTILITY'),nameset):
            people.append({'participantId':len(people)+1,'teamId':team,'teamPosition':role,'championName':name,
                           'win':team==100,'puuid':'SYNTHETIC_PRIVATE_ID','riotIdGameName':'SYNTHETIC_NAME'})
    match={'metadata':{'matchId':match_id},'info':{'queueId':420,'gameDuration':duration,'gameVersion':'16.24.123.45',
                                              'gameStartTimestamp':1797000000000,'participants':people}}
    frames={str(i):{'totalGold':4000,'minionsKilled':100,'jungleMinionsKilled':0,'xp':5000} for i in range(1,11)}
    frames['4']={'totalGold':4500,'minionsKilled':120,'jungleMinionsKilled':2,'xp':5500}
    timeline={'metadata':{'matchId':match_id},'info':{'frames':[{'timestamp':900000,'participantFrames':frames}]}}
    return match,timeline

class StorageTests(unittest.TestCase):
    def setUp(self):self.db=connect(':memory:');self.match,self.timeline=fixture()
    def tearDown(self):self.db.close()
    def stats(self,**kwargs):
        args=dict(adc='Samira',support='Nautilus',enemy_adc='Caitlyn',enemy_support='Lux',patch='16.24',platform='EUW1')
        args.update(kwargs);return exact_stats(self.db,**args)
    def test_import_one_game_two_orientations(self):
        self.assertEqual(import_match(self.db,self.match,self.timeline),'imported')
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM games').fetchone()[0],1)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM lanes').fetchone()[0],2)
        self.assertEqual(self.stats()['n'],1)
    def test_duplicate_not_double_counted(self):
        import_match(self.db,self.match);self.assertEqual(import_match(self.db,self.match),'duplicate')
        self.assertEqual(self.stats()['n'],1)
    def test_later_timeline_upgrades_without_duplication(self):
        import_match(self.db,self.match)
        self.assertEqual(self.stats()['timeline_n'],0)
        self.assertEqual(import_match(self.db,self.match,self.timeline),'updated_timeline')
        self.assertEqual(self.stats()['n'],1);self.assertEqual(self.stats()['timeline_n'],1)
    def test_lane_metrics_sign_and_cs(self):
        import_match(self.db,self.match,self.timeline);s=self.stats()
        self.assertEqual(s['gold_diff_15'],500);self.assertEqual(s['cs_diff_15'],22);self.assertEqual(s['xp_diff_15'],500)
        mirror=self.stats(adc='Caitlyn',support='Lux',enemy_adc='Samira',enemy_support='Nautilus')
        self.assertEqual(mirror['gold_diff_15'],-500);self.assertEqual(mirror['wins'],0)
    def test_unknown_rank_not_fabricated(self):
        import_match(self.db,self.match);self.assertEqual(self.stats()['rank_band'],'unknown')
    def test_privacy_no_personal_ids_persisted(self):
        import_match(self.db,self.match,self.timeline);dump='\n'.join(self.db.iterdump())
        for token in ('SYNTHETIC_PRIVATE_ID','SYNTHETIC_NAME','EUW1_10001'):
            self.assertNotIn(token,dump)
    def test_wrong_queue_skipped(self):
        self.match['info']['queueId']=440;self.assertEqual(import_match(self.db,self.match),'skipped_queue')
    def test_short_match_threshold(self):
        self.match['info']['gameDuration']=240;self.assertEqual(import_match(self.db,self.match),'skipped_short')
    def test_missing_role_not_guessed(self):
        self.match['info']['participants'][3]['teamPosition']='';self.assertEqual(import_match(self.db,self.match),'skipped_roles')
    def test_patch_filter(self):
        import_match(self.db,self.match);self.assertEqual(self.stats(patch='16.23')['n'],0)
    def test_region_filter(self):
        import_match(self.db,self.match);self.assertEqual(self.stats(platform='NA1')['n'],0)
    def test_early_result_not_excluded_for_missing_15_minute(self):
        self.match['info']['gameDuration']=800;import_match(self.db,self.match,self.timeline)
        self.assertEqual(self.stats()['n'],1);self.assertEqual(self.stats()['timeline_n'],0)
    def test_frame_far_from_minute_15_not_used(self):
        self.timeline['info']['frames'][0]['timestamp']=1000000;import_match(self.db,self.match,self.timeline)
        self.assertEqual(self.stats()['timeline_n'],0)
    def test_wrong_timeline_rejected_atomically(self):
        self.timeline['metadata']['matchId']='EUW1_999'
        with self.assertRaises(ValueError):import_match(self.db,self.match,self.timeline)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM games').fetchone()[0],0)
    def test_inconsistent_win_rejected(self):
        self.match['info']['participants'][4]['win']=False
        with self.assertRaises(ValueError):import_match(self.db,self.match)
    def test_missing_patch_rejected(self):
        self.match['info']['gameVersion']=''
        with self.assertRaises(ValueError):import_match(self.db,self.match)
    def test_empty_stats_no_fake_winrate(self):
        row=self.stats();self.assertEqual(row['n'],0);self.assertIsNone(row['raw_win_rate']);self.assertIsNone(row['wilson95'])
    def test_wilson_small_sample_uncertainty(self):
        low,high=wilson(1,1);self.assertLess(low,.21);self.assertAlmostEqual(high,1)
    def test_smoothed_rate_not_one_hundred(self):
        import_match(self.db,self.match);self.assertAlmostEqual(self.stats()['smoothed_win_rate'],2/3)
    def test_export_uses_unique_match_count(self):
        import_match(self.db,self.match,self.timeline);p=export_aggregates(self.db,'16.24','EUW1')
        self.assertEqual(p['unique_matches'],1);self.assertEqual(len(p['rows']),2)
        self.assertEqual(p['kind'],'botlane-iq-descriptive-stats')
        json.dumps(p,allow_nan=False)
    def test_side_filter(self):
        import_match(self.db,self.match);self.assertEqual(self.stats(side=100)['n'],1);self.assertEqual(self.stats(side=200)['n'],0)

if __name__=='__main__':unittest.main()
