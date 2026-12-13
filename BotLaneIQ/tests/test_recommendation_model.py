"""Synthetic unit tests for the 0.5 model; never distributed as evidence."""
import unittest, tempfile, time, random
from pathlib import Path
from botlane.strategy_v5 import StrategicEngine
from botlane.familiarity import build_familiarity, apply_policy
from botlane.matchup_archive import MatchupArchive, DescriptiveIndex
from botlane.reference_model import fit_reference, prediction, features
from botlane.app_service import AppService
from fixtures_personal import sample_match
DAY=86400000
NOW=int(time.time()*1000)

class StrategyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.engine=StrategicEngine()
    def test_complete_plan_single_budget(self):
        rows=self.engine.recommend({'mode':'support','ally_adc':'Draven','enemy_adc':'Caitlyn','enemy_support':'Lux'},1000)['results']
        self.assertIn('Leona',[r['support'] for r in rows[:3]])
        for row in rows:
            self.assertTrue(row['lane_plan']['complete'])
            self.assertEqual(len([t for t in row['terms'] if t['group']=='matchup']),1)
            self.assertAlmostEqual(row['score'],50+sum(t['points'] for t in row['terms']),places=2)
            self.assertLessEqual(sum(abs(r['applied_points']) for r in row['rule_evidence']),4.53)
    def test_ban_and_partial(self):
        r=self.engine.recommend({'mode':'support','enemy_adc':'Kalista','bans':['Leona']},1000)['results']
        self.assertTrue(r)
        self.assertTrue(all(x['adc'] is None and x['support']!='Leona' for x in r))
        self.assertTrue(all(not x['lane_plan'] for x in r))
    def test_empty_enemy_no_counter_claim(self):
        rows=self.engine.recommend({'mode':'duo','ally_adc':'Draven','ally_support':'Leona'},10)['results']
        self.assertEqual(len(rows),1);self.assertFalse(any(t['group']=='matchup' for t in rows[0]['terms']))

class FamiliarityTests(unittest.TestCase):
    def rows(self,champ,n,age=1,synthetic=False):
        return [{'match_id':champ+str(i),'role':'support','champion':champ,'queue':420,'start_ms':NOW-(age+i)*DAY-1800000,'end_ms':NOW-(age+i)*DAY,'duration_seconds':1800,'patch':'16.24','win':i%2==0,'synthetic':synthetic} for i in range(n)]
    def test_recency_and_synthetic(self):
        p=build_familiarity(self.rows('Leona',27)+self.rows('Nami',20,200)+self.rows('Rakan',10,1,True),NOW)['support']
        self.assertEqual(p['leona']['status'],'practiced');self.assertEqual(p['nami']['status'],'historical');self.assertNotIn('rakan',p)
    def test_priority_bounded_and_no_score_inflation(self):
        rows=[{'adc':None,'support':'Nami','score':52},{'adc':None,'support':'Leona','score':51},{'adc':None,'support':'Poppy','score':48}]
        f=build_familiarity(self.rows('Leona',27)+self.rows('Poppy',20),NOW)
        self.assertEqual(apply_policy(rows,f,['support']),['support']);self.assertEqual([r['support'] for r in rows],['Leona','Nami','Poppy']);self.assertEqual(rows[0]['score'],51)
        apply_policy(rows,f,['support'],False);self.assertEqual(rows[0]['support'],'Nami')
    def test_far_comfort_not_forced(self):
        rows=[{'adc':None,'support':'Nami','score':55},{'adc':None,'support':'Leona','score':49}]
        self.assertEqual(apply_policy(rows,build_familiarity(self.rows('Leona',27),NOW),['support']),[]);self.assertEqual(rows[0]['support'],'Nami')
    def test_future_excluded(self):
        self.assertEqual(build_familiarity(self.rows('Leona',1,-2),NOW),{})

class ArchiveTests(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.archive=MatchupArchive(Path(self.tmp.name)/'reference.sqlite','reference_import')
    def tearDown(self):self.tmp.cleanup()
    def test_fixture_explicitly_excluded(self):self.assertEqual(self.archive.record(sample_match()),'skipped_synthetic');self.assertEqual(self.archive.summary()['matches'],0)
    def test_orientation_dedup_and_no_identifiers(self):
        # Exercise parser with the test flag removed in this isolated temp DB only.
        payload=sample_match();payload.pop('_synthetic');self.assertEqual(self.archive.record(payload),'imported');self.assertEqual(self.archive.record(payload),'duplicate')
        rows=self.archive.rows('EUW1','16.24');self.assertEqual(len(rows),1);self.assertNotIn('PUUID',str(rows));self.assertNotIn(payload['metadata']['matchId'],str(rows))
        index=DescriptiveIndex(rows,'EUW1','16.24','reference_import');self.assertEqual(index.describe('Caitlyn','Nautilus','Ezreal','Lux')['stats']['exact']['wins'],1);self.assertEqual(index.describe('Ezreal','Lux','Caitlyn','Nautilus')['stats']['exact']['wins'],0)
        self.assertEqual(self.archive.rows('EUW1','16.23'),[])
    def test_short_and_invalid_role(self):
        p=sample_match(duration=500);p.pop('_synthetic');self.assertEqual(self.archive.record(p),'skipped_duration')
        p=sample_match();p.pop('_synthetic');p['info']['participants'][4]['teamPosition']='BOTTOM';self.assertEqual(self.archive.record(p),'skipped_roles')
    def test_personal_context_orientation(self):
        a=MatchupArchive(Path(self.tmp.name)/'personal.sqlite','personal_history');p={'match_id':'EUW1_123','queue':420,'duration_seconds':1800,'start_ms':NOW-DAY,'patch':'16.24','win':False,'context':{'version':1,'team_id':200,'ally_adc':'Ezreal','ally_support':'Lux','enemy_adc':'Caitlyn','enemy_support':'Nautilus'}}
        self.assertEqual(a.record_observation(p),'imported');r=a.rows('EUW1','16.24')[0];self.assertEqual(r['blue_adc'],'Caitlyn');self.assertEqual(r['blue_win'],1)
        with self.assertRaises(ValueError):self.archive.record_observation(p)

class ReferenceTests(unittest.TestCase):
    def test_signed_symmetry(self):
        x=features('Draven','Leona','Ashe','Lux');y=features('Ashe','Lux','Draven','Leona');self.assertEqual(x,{k:-v for k,v in y.items()})
    def sample(self,n,signal=True):
        rng=random.Random(631);rows=[];adcs=['Ashe','Draven','Jinx','Caitlyn'];sups=['Leona','Lux','Nami','Pyke']
        for i in range(n):
            a,e=rng.sample(adcs,2);s,f=rng.sample(sups,2)
            strength=lambda x,y: 1 if adcs.index(x)%2==sups.index(y)%2 else -1
            p=.5+.22*(strength(a,s)-strength(e,f)) if signal else .5
            rows.append({'digest':str(i),'start_ms':i*1000,'platform':'EUW1','patch':'16.24','queue':420,'source':'reference_import','blue_adc':a,'blue_support':s,'red_adc':e,'red_support':f,'blue_win':int(rng.random()<p)})
        return rows
    def test_insufficient_model_rejected(self):
        m=fit_reference(self.sample(100),'EUW1','16.24');self.assertFalse(m['approved']);self.assertIsNone(prediction(m,'Ashe','Leona','Draven','Lux'))
    def test_chronological_signal_can_pass(self):
        m=fit_reference(self.sample(2200),'EUW1','16.24');self.assertTrue(m['approved'],m.get('metrics'));self.assertLess(m['train_last_ms'],m['test_first_ms']);self.assertEqual(m['test_n'],550);self.assertIsNotNone(prediction(m,'Ashe','Leona','Draven','Nami'));self.assertIsNone(prediction(m,'Unknown','Leona','Draven','Nami'))
    def test_random_noise_does_not_pass(self):self.assertFalse(fit_reference(self.sample(2200,False),'EUW1','16.24')['approved'])
    def test_mixed_context_rejected(self):
        r=self.sample(10);r[0]['patch']='16.23'
        with self.assertRaises(ValueError):fit_reference(r,'EUW1','16.24')
    def test_service_empty_reference_stays_off(self):
        with tempfile.TemporaryDirectory() as d:
            app=AppService(d);app.save_preferences({'reference_ranking':True});result=app.recommend({'mode':'support','ally_adc':'Draven','enemy_adc':'Caitlyn','enemy_support':'Lux'},limit=100)
            self.assertFalse(result['reference_ranking_applied']);self.assertEqual(app.matchup_status()['reference']['matches'],0);self.assertFalse(app.train_reference('EUW1','16.24')['approved']);app.shutdown()

class CollectorTests(unittest.TestCase):
    def test_ladder_route_no_credential_in_url(self):
        from botlane.riot_client import RiotClient
        from unittest.mock import patch
        with patch.object(RiotClient,'_get',return_value=[{'puuid':'fake'}]) as fetch:
            client=RiotClient('synthetic-key');self.assertEqual(client.ranked_entries('EUW1','GOLD','II',2),[{'puuid':'fake'}])
            fetch.assert_called_once_with('euw1.api.riotgames.com','/lol/league/v4/entries/RANKED_SOLO_5x5/GOLD/II?page=2','ranked_entries')
            with self.assertRaises(ValueError):client.ranked_entries('EUW1','GOLD','II',0)
    def test_bounded_ladder_dedup_and_no_identifiers(self):
        from botlane.reference_collect import collect_ladder
        class Fake:
            def ranked_entries(self,*args):return [{'puuid':'test-secret-A'},{'puuid':'test-secret-B'}]
            def match_ids(self,*args,**kwargs):return ['EUW1_123','EUW1_124']
            def match(self,mid,platform):
                p=sample_match(mid);p.pop('_synthetic');return p
        with tempfile.TemporaryDirectory() as d:
            app=AppService(d);r=collect_ladder(app,Fake(),'EUW1','GOLD','II',1,max_matches=3)
            self.assertEqual(r['counts']['imported'],2);self.assertEqual(r['scanned_unique'],2);self.assertEqual(r['next_page'],2)
            self.assertNotIn('test-secret',str(r));self.assertNotIn('test-secret',(Path(d)/'reference-collection-log.jsonl').read_text());app.shutdown()
    def test_no_puuid_fails_explicitly(self):
        from botlane.reference_collect import collect_ladder
        class Fake:
            def ranked_entries(self,*args):return [{'summonerId':'opaque'}]
        with tempfile.TemporaryDirectory() as d:
            app=AppService(d);r=collect_ladder(app,Fake(),'EUW1','GOLD','II',1)
            self.assertEqual(r['status'],'schema_unavailable');self.assertEqual(r['scanned_unique'],0);app.shutdown()
    def test_cancel_keeps_completed_rows(self):
        from botlane.reference_collect import collect_ladder
        from threading import Event
        event=Event()
        class Fake:
            def ranked_entries(self,*args):return [{'puuid':'one'}]
            def match_ids(self,*args,**kwargs):return ['EUW1_123','EUW1_124']
            def match(self,mid,platform):
                p=sample_match(mid);p.pop('_synthetic');return p
        with tempfile.TemporaryDirectory() as d:
            app=AppService(d);r=collect_ladder(app,Fake(),'EUW1','GOLD','II',1,progress=lambda *a:event.set(),cancel=event)
            self.assertEqual(r['status'],'cancelled');self.assertEqual(r['coverage']['matches'],1);app.shutdown()

if __name__=='__main__':unittest.main()
