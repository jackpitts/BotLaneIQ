import json
import random
import shutil
import subprocess
import unittest
from pathlib import Path
from botlane.engine import Engine,load_knowledge
ROOT=Path(__file__).resolve().parents[1]

class EngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.e=Engine()
    def test_catalogue_dimensions(self):
        data=load_knowledge();self.assertEqual(len(data['champions']),60)
        self.assertEqual(len(data['traits']),14)
        self.assertEqual(len(data['synergies']),98);self.assertEqual(len(data['counters']),73)
    def test_duo_returns_pairs(self):
        r=self.e.recommend({'mode':'duo','enemy_adc':'Caitlyn','enemy_support':'Lux'})
        self.assertTrue(all(x['adc'] and x['support'] for x in r['results']))
        self.assertEqual(r['evaluated'],736)
    def test_enemies_not_suggested(self):
        r=self.e.recommend({'enemy_adc':'Caitlyn','enemy_support':'Lux'},1000)
        self.assertTrue(all(not ({'Caitlyn','Lux'} & {x['adc'],x['support']}) for x in r['results']))
    def test_bans_not_suggested(self):
        r=self.e.recommend({'bans':['Nami','Lucian','Samira']},1000)
        self.assertTrue(all(not ({'Nami','Lucian','Samira'} & {x['adc'],x['support']}) for x in r['results']))
    def test_adc_mode_does_not_invent_support(self):
        r=self.e.recommend({'mode':'adc','enemy_adc':'Caitlyn','enemy_support':'Lux'})
        for x in r['results']:
            self.assertIsNone(x['support']);self.assertFalse(any(t['group']=='synergy' for t in x['terms']))
            self.assertEqual(x['known_slots'],3)
    def test_support_mode_does_not_invent_adc(self):
        r=self.e.recommend({'mode':'support','enemy_adc':'Caitlyn','enemy_support':'Lux'})
        self.assertTrue(all(x['adc'] is None for x in r['results']))
    def test_fixed_support_is_preserved(self):
        r=self.e.recommend({'mode':'adc','ally_support':'Nautilus'})
        self.assertTrue(all(x['support']=='Nautilus' for x in r['results']))
    def test_both_fixed_is_one_evaluation(self):
        r=self.e.recommend({'ally_adc':'Samira','ally_support':'Nautilus'})
        self.assertEqual(r['evaluated'],1)
    def test_empty_pool_means_all(self):
        self.assertEqual(self.e.recommend({'mode':'adc'})['evaluated'],24)
    def test_pool_filters(self):
        r=self.e.recommend({'adc_pool':['Jinx','Sivir'],'support_pool':['Lulu','Nami']},100)
        self.assertEqual(r['evaluated'],4)
    def test_empty_available_pool_is_empty(self):
        r=self.e.recommend({'mode':'adc','adc_pool':['Jinx'],'bans':['Jinx']})
        self.assertEqual(r['results'],[])
    def test_duplicate_slot_rejected(self):
        with self.assertRaises(ValueError):self.e.recommend({'enemy_adc':'Caitlyn','ally_adc':'Caitlyn'})
    def test_banned_fixed_rejected(self):
        with self.assertRaises(ValueError):self.e.recommend({'ally_support':'Nami','bans':['Nami']})
    def test_unknown_rejected(self):
        with self.assertRaises(ValueError):self.e.recommend({'enemy_adc':'NotAChampion'})
    def test_official_enemy_without_strategy_is_disclosed_and_omitted(self):
        candidate = next(c for c in self.e.official if c not in self.e.champs)
        result = self.e.recommend({'mode':'adc','enemy_adc':candidate})
        self.assertTrue(result['results'])
        for item in result['results']:
            self.assertTrue(any('quel confronto è omesso' in warning for warning in item['warnings']))
            self.assertFalse(any(term['group']=='matchup' for term in item['terms']))
            self.assertEqual(item['known_slots'],2)
    def test_ban_outside_strategic_catalogue_is_accepted(self):
        candidate = next(c for c in self.e.official if c not in self.e.champs)
        result = self.e.recommend({'mode':'adc','bans':[candidate]})
        self.assertEqual(result['evaluated'],24)
    def test_apc_opt_in(self):
        self.assertEqual(self.e.recommend({'mode':'adc','include_apc':True})['evaluated'],28)
    def test_two_seraphines_never_suggested(self):
        r=self.e.recommend({'include_apc':True,'adc_pool':['Seraphine'],'support_pool':['Seraphine']})
        self.assertEqual(r['results'],[])
    def test_specific_synergy(self):
        r=self.e.recommend({'ally_adc':'Samira','ally_support':'Nautilus'})['results'][0]
        self.assertTrue(any(t['group']=='mechanics' and t['points']>0 for t in r['terms']))
    def test_counter_sign_is_reversed(self):
        own=self.e.recommend({'ally_adc':'Jinx','ally_support':'Poppy','enemy_adc':'Kalista'})['results'][0]
        other=self.e.recommend({'ally_adc':'Kalista','ally_support':'Lulu','enemy_support':'Poppy'})['results'][0]
        self.assertTrue(any(t['group']=='mechanics' and t['points']>0 for t in own['terms']))
        self.assertTrue(any(t['group']=='mechanics' and t['points']<0 for t in other['terms']))
    def test_contributions_reconcile(self):
        for x in self.e.recommend({'enemy_adc':'Caitlyn','enemy_support':'Lux'},1000)['results']:
            self.assertAlmostEqual(50+sum(t['points'] for t in x['terms']),x['score'],places=2)
            self.assertGreaterEqual(x['score'],0);self.assertLessEqual(x['score'],100)
    def test_manual_mastery_is_removed(self):
        with self.assertRaises(ValueError):
            self.e.recommend({'mode':'adc','mastery_adc':{'Samira':5}})
    def test_invalid_mastery_rejected(self):
        for v in (0,6,2.5,True):
            with self.assertRaises(ValueError):self.e.recommend({'mastery_adc':{'Jinx':v}})
    def test_no_fake_statistics(self):
        x=self.e.recommend({'mode':'adc'})['results'][0]
        self.assertEqual(x['match_samples'],0);self.assertEqual(x['evidence'],'euristica non validata')
    def test_wrong_role_rejected(self):
        with self.assertRaises(ValueError):self.e.recommend({'ally_support':'Jinx'})
    def test_deterministic(self):
        d={'enemy_adc':'Caitlyn','enemy_support':'Lux'}
        self.assertEqual(self.e.recommend(d),self.e.recommend(d))
    def test_invalid_mode_goal_limit_apc(self):
        for d in ({'mode':'bad'},{'goal':'bad'},{'include_apc':'false'}):
            with self.assertRaises(ValueError):self.e.recommend(d)
        with self.assertRaises(ValueError):self.e.recommend({},0)

if __name__=='__main__':unittest.main()
