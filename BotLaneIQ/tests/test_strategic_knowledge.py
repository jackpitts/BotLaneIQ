"""Meaningful contracts for source coverage and conditional strategic scoring."""
import copy
import unittest
from botlane.engine import Engine, load_knowledge


class StrategicKnowledgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = Engine()

    def one(self, **draft):
        return self.engine.recommend(draft)['results'][0]

    def test_numeric_official_ids_survive_strategic_merge(self):
        self.assertEqual(self.engine.official['Ashe']['key'],22)
        self.assertIn('traits',self.engine.official['Ashe'])
        self.assertTrue(all(type(c['key']) is int for c in self.engine.official.values()))

    def test_knowledge_report_discloses_unreviewed_combinations(self):
        report=self.engine.knowledge_report()
        self.assertEqual(report['champion_profiles'],60)
        self.assertEqual(report['difficulty_profiles'],60)
        self.assertEqual(report['specific_synergies'],98)
        self.assertEqual(report['directed_counter_interactions'],73)
        self.assertEqual(report['possible_carry_support_pairs'],923)
        self.assertEqual(report['synergy_pairs_without_specific_review'],825)

    def test_actual_history_role_gaps_are_covered(self):
        pantheon=self.engine.recommend({'mode':'support','support_pool':['Pantheon']})
        self.assertEqual([x['support'] for x in pantheon['results']],['Pantheon'])
        self.assertFalse(self.engine.recommend({'mode':'adc','adc_pool':['Veigar']})['results'])
        veigar=self.engine.recommend({'mode':'adc','adc_pool':['Veigar'],'include_apc':True})
        self.assertEqual([x['adc'] for x in veigar['results']],['Veigar'])

    def test_taken_champions_across_roles_are_unavailable(self):
        result=self.engine.recommend({'mode':'support','support_pool':['Poppy','Leona'],'taken':['Poppy']})
        self.assertEqual([x['support'] for x in result['results']],['Leona'])
        result=self.engine.recommend({'mode':'adc','ally_support':'Leona','adc_pool':['Ashe'], 'taken':['Leona']})
        self.assertEqual(result['results'][0]['support'],'Leona')
        with self.assertRaises(ValueError):
            self.engine.recommend({'taken':['NotAChampion']})

    def test_specific_synergy_does_not_double_count_same_positive_family(self):
        result=self.one(ally_adc='Samira',ally_support='Nautilus')
        specific=next(t for t in result['terms'] if t.get('rule_id')=='synergy:Samira:Nautilus')
        generic=next(t for t in result['terms'] if t['group']=='synergy' and t['family']=='engage')
        self.assertGreater(generic['generic_points'],0)
        self.assertEqual(generic['points'],max(0,round(generic['generic_points']-specific['points'],2)))
        self.assertEqual(generic['replaced_by'],['synergy:Samira:Nautilus'])

    def test_narrow_projectile_defence_preserves_range_disadvantage(self):
        result=self.one(ally_adc='Ashe',ally_support='Braum',enemy_adc='Caitlyn',enemy_support='Lux')
        generic=next(t for t in result['terms'] if t['group']=='matchup' and t['champions']==['Braum','Caitlyn'] and t['family']=='poke')
        self.assertLess(generic['generic_points'],0)
        self.assertEqual(generic['points'],generic['generic_points'])
        self.assertFalse(generic['replaced_by'])
        specific=next(t for t in result['terms'] if t.get('rule_id')=='counter:Braum:Caitlyn')
        self.assertGreater(specific['points'],0)

    def test_budget_is_absolute_and_reconciles_after_rounding(self):
        result=self.one(ally_adc='Sivir',ally_support='Morgana',enemy_adc='Ashe',enemy_support='Blitzcrank')
        mechanics=[t for t in result['terms'] if t['group']=='mechanics']
        self.assertGreater(sum(abs(t['requested_points']) for t in mechanics),8)
        self.assertLessEqual(round(sum(abs(t['points']) for t in mechanics),8),8)
        self.assertAlmostEqual(result['score'],50+sum(t['points'] for t in result['terms']),places=2)

    def test_deduplication_uses_capped_weights_and_keeps_generic_remainder(self):
        data=copy.deepcopy(self.engine.data);data['weights']['mechanics_cap']=0.5
        result=Engine(data).recommend({'ally_adc':'Samira','ally_support':'Nautilus'})['results'][0]
        generic=next(t for t in result['terms'] if t['group']=='synergy' and t['family']=='engage')
        specific=next(t for t in result['terms'] if t['group']=='mechanics')
        self.assertEqual(specific['points'],0.5)
        self.assertAlmostEqual(generic['points']+specific['points'],generic['generic_points'],places=2)

    def test_counter_sign_and_conditions_survive_reversal(self):
        own=self.one(ally_adc='Ashe',ally_support='Poppy',enemy_adc='Kalista')
        adverse=self.one(ally_adc='Kalista',ally_support='Lulu',enemy_support='Poppy')
        p=next(r for r in own['rule_evidence'] if r['id']=='counter:Poppy:Kalista')
        n=next(r for r in adverse['rule_evidence'] if r['id']=='counter:Poppy:Kalista')
        self.assertGreater(p['applied_points'],0);self.assertLess(n['applied_points'],0)
        self.assertFalse(p['conditions_observed']);self.assertTrue(p['conditions'])
        self.assertIsNone(p['validated_patch'])

    def test_unknown_pair_is_unreviewed_not_declared_even(self):
        result=self.one(ally_adc='Corki',ally_support='Zilean')
        self.assertEqual(result['knowledge_coverage']['specific_synergy'],'not_reviewed')
        self.assertTrue(any('senza regola' in w for w in result['warnings']))
        self.assertIsNone(result['difficulty']['coordination']['level'])

    def test_blind_pick_cannot_have_a_known_matchup_difficulty(self):
        result=self.one(ally_adc='Ashe',ally_support='TahmKench')
        self.assertEqual(result['difficulty']['matchup']['label'],'non valutabile')
        self.assertFalse(result['difficulty']['matchup']['draft_complete'])
        self.assertFalse(result['difficulty']['changes_score'])

    def test_champion_execution_requirements_do_not_penalize_score(self):
        draft={'ally_adc':'Draven','ally_support':'Leona','enemy_adc':'Caitlyn','enemy_support':'Lux'}
        original=self.engine.recommend(draft)['results'][0]
        data=copy.deepcopy(self.engine.data)
        for c in data['champions']:
            c['difficulty']['mechanical']=1;c['difficulty']['decision']=1
        modified=Engine(data).recommend(draft)['results'][0]
        self.assertEqual(original['score'],modified['score'])
        self.assertNotEqual(original['difficulty']['champions']['adc']['mechanical'],modified['difficulty']['champions']['adc']['mechanical'])

    def test_no_dash_counter_is_invented_for_ezreal_blink(self):
        self.assertFalse(any(r['a']=='Poppy' and r['b']=='Ezreal' for r in self.engine.data['counters']))
        result=self.one(ally_adc='Ashe',ally_support='Poppy',enemy_adc='Ezreal')
        self.assertFalse(any(r['id']=='counter:Poppy:Ezreal' for r in result['rule_evidence']))

    def test_all_rules_have_provenance_limitations_and_execution_conditions(self):
        for r in self.engine.data['synergies']+self.engine.data['counters']:
            with self.subTest(rule=r['id']):
                self.assertTrue(r['conditions']);self.assertTrue(r['abilities']);self.assertTrue(r['caution'])
                self.assertEqual(r['status'],'editorial_unvalidated')
                self.assertIsNone(r['validated_patch'])
                self.assertEqual(r['source_patch'],'16.24.1')
                self.assertTrue(all(u.startswith('https://www.leagueoflegends.com/') or u.startswith('https://ddragon.leagueoflegends.com/') for u in r['sources']))

    def test_corrupt_or_duplicate_editorial_inputs_are_rejected(self):
        for target in ('nan_trait','bool_trait','nan_weight','duplicate','invalid_family'):
            data=copy.deepcopy(self.engine.data)
            if target=='nan_trait':data['champions'][0]['traits']['poke']=float('nan')
            if target=='bool_trait':data['champions'][0]['traits']['poke']=True
            if target=='nan_weight':data['synergies'][0]['weight']=float('nan')
            if target=='duplicate':data['synergies'].append(copy.deepcopy(data['synergies'][0]))
            if target=='invalid_family':data['synergies'][0]['family']='invented'
            with self.subTest(target=target),self.assertRaises(ValueError):Engine(data)


if __name__=='__main__':unittest.main()
