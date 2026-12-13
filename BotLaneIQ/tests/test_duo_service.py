import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from fixtures_personal import service_with_test_profiles


class Phase3ServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.app=service_with_test_profiles(self.tmp.name)
        self.players={p['game_name']:p for p in self.app.state()['players']}
    def tearDown(self):
        self.app.shutdown();self.tmp.cleanup()
    def test_preferences_partial_update_preserves_selected_players(self):
        before=self.app.state()['preferences']
        self.app.save_preferences({'goal':'safe'})
        after=self.app.state()['preferences']
        self.assertEqual(after['adc_player'],before['adc_player']);self.assertEqual(after['goal'],'safe')
    def test_invalid_preferences_rejected_before_save(self):
        for prefs in ({'include_apc':'false'},{'mode':'jungle'},{'goal':'kill'},{'adc_player':'unknown'}):
            with self.assertRaises(ValueError):self.app.save_preferences(prefs)
    def test_same_profile_cannot_be_a_shared_pair(self):
        pid=self.players['democarry']['id']
        with self.assertRaises(ValueError):self.app.duo_analysis(pid,pid)
        with self.assertRaises(ValueError):self.app.recommend({'mode':'duo'},pid,pid)
    def test_empty_duo_is_explicit_not_fake_successful_samples(self):
        report=self.app.duo_analysis(self.players['democarry']['id'],self.players['demosupport']['id'])
        self.assertEqual(report['verified_pairs'],[]);self.assertEqual(report['unverified_pairs'],[])
    def test_analysis_export_omits_all_ids_and_does_not_replace_database(self):
        with self.app.store() as store:
            p=self.players['democarry'];store.save_player({**p,'puuid':'private-puuid-test'})
        target=Path(self.tmp.name)/'analysis.json'
        self.app.export_analysis(target)
        text=target.read_text();data=json.loads(text)
        self.assertEqual(data['kind'],'botlane-analysis')
        for forbidden in ('private-puuid-test','"puuid"','"match_id"','"player_id"',self.players['democarry']['id']):
            self.assertNotIn(forbidden,text)
        with self.assertRaises(ValueError):self.app.export_analysis(self.app.db_path)
    def test_personal_ranking_is_bounded_and_shared_wins_do_not_add_bonus(self):
        p={'champion':'Ashe','role':'adc','score':90,'confidence_value':0.65}
        duo={'verified_pairs':[{'adc':'Ashe','support':'Leona','matches':100,'wins':100}],
             'unverified_pairs':[]}
        draft={'mode':'adc','ally_support':'Leona','enemy_adc':'Caitlyn','enemy_support':'Lux'}
        a=self.players['democarry']['id'];s=self.players['demosupport']['id']
        self.app.save_pool(a,'adc',['Ashe'],True)
        with patch('botlane.app_service.build_profiles',return_value={'profiles':[p]}),patch.object(self.app,'duo_analysis',return_value=duo):
            neutral=self.app.recommend(draft,a,s,False)['results'][0]
            personalized=self.app.recommend(draft,a,s,True)['results'][0]
        self.assertEqual(neutral['score'],neutral['strategic_score'])
        self.assertAlmostEqual(personalized['score']-neutral['score'],2.6,places=2)
        self.assertEqual(personalized['shared_history']['ranking_bonus'],0)
        self.assertIn('support',personalized['personal_profiles'])
        self.assertAlmostEqual(50+sum(t['points'] for t in personalized['terms']),personalized['score'],places=2)

    def test_synthetic_profile_never_changes_real_ranking(self):
        pid=self.players['democarry']['id'];self.app.save_pool(pid,'adc',['Ashe'],True)
        profile={'champion':'Ashe','role':'adc','score':100,'confidence_value':0.65,'synthetic':True}
        with patch('botlane.app_service.build_profiles',return_value={'profiles':[profile]}):
            result=self.app.recommend({'mode':'adc'},pid,personalization=True)['results'][0]
        self.assertEqual(result['personal_adjustment'],0)
        self.assertEqual(result['score'],result['strategic_score'])
        self.assertTrue(any('sintetici' in text for text in result['warnings']))
