import unittest
from copy import deepcopy
from botlane.draft_client import visible_draft
from botlane.lcu import sanitize_session

CATALOGUE = [dict(id='Ashe',key=22),dict(id='Leona',key=89),dict(id='Caitlyn',key=51),
             dict(id='Lux',key=99),dict(id='Draven',key=119)]

def snapshot():
    raw={'myTeam':[{'cellId':0,'assignedPosition':'bottom','championId':22},
                   {'cellId':1,'assignedPosition':'utility','championId':89}],
         'theirTeam':[{'cellId':5,'championId':51},{'cellId':6,'championId':99}],
         'actions':[[{'type':'pick','completed':True,'actorCellId':0,'championId':22},
                     {'type':'pick','completed':True,'actorCellId':1,'championId':89},
                     {'type':'pick','completed':True,'actorCellId':5,'championId':51},
                     {'type':'pick','completed':True,'actorCellId':6,'championId':99},
                     {'type':'ban','completed':True,'actorCellId':2,'championId':119}]]}
    return {'connected':True,'phase':'ChampSelect','queue_id':420,
            'session':sanitize_session(raw,ranked_verified=True)}

class VisibleDraftTests(unittest.TestCase):
    def test_locked_allies_bans_and_explicit_enemy_roles(self):
        draft=visible_draft(snapshot(),CATALOGUE,enemy_adc='Caitlyn',enemy_support='Lux')
        self.assertTrue(draft['available'])
        self.assertEqual((draft['ally_adc'],draft['ally_support']),('Ashe','Leona'))
        self.assertEqual(draft['bans'],['Draven'])
        self.assertEqual(draft['enemy_adc'],'Caitlyn')

    def test_enemy_roles_never_guessed_even_for_obvious_champions(self):
        draft=visible_draft(snapshot(),CATALOGUE)
        self.assertIsNone(draft['enemy_adc']);self.assertIsNone(draft['enemy_support'])
        self.assertEqual(draft['enemy_options'],['Caitlyn','Lux'])

    def test_hovers_and_unlocked_opponents_are_not_suggested(self):
        data=snapshot();data['session']['allies'][0]['locked']=False
        data['session']['enemies'][0]['locked']=False
        draft=visible_draft(data,CATALOGUE)
        self.assertIsNone(draft['ally_adc']);self.assertNotIn('Caitlyn',draft['enemy_options'])

    def test_invalid_assignments_rejected(self):
        with self.assertRaises(ValueError):visible_draft(snapshot(),CATALOGUE,enemy_adc='Ashe')
        with self.assertRaises(ValueError):visible_draft(snapshot(),CATALOGUE,enemy_adc='Lux',enemy_support='Lux')

    def test_stale_session_and_unverified_queues_do_not_populate(self):
        for field,value in [('phase','InProgress'),('queue_id',450),('queue_id',True),('connected',False)]:
            data=snapshot();data[field]=value
            draft=visible_draft(data,CATALOGUE)
            self.assertFalse(draft['available']);self.assertIsNone(draft['ally_adc'])

    def test_normal_draft_400_has_same_pick_filtering_but_no_role_guesses(self):
        data=snapshot();data['queue_id']=400
        draft=visible_draft(data,CATALOGUE)
        self.assertTrue(draft['available'])
        self.assertEqual(draft['enemy_options'],['Caitlyn','Lux'])
        self.assertIsNone(draft['enemy_adc'])
        self.assertIsNone(draft['enemy_support'])
        self.assertEqual(draft['bans'],['Draven'])

    def test_unknown_champion_does_not_substitute_other_pick(self):
        data=snapshot();data['session']['enemies'][0]['champion_id']=999999
        draft=visible_draft(data,CATALOGUE)
        self.assertEqual(draft['enemy_options'],['Lux']);self.assertTrue(draft['warnings'])

    def test_champion_swap_uses_current_visible_team_choice(self):
        data=snapshot()
        data['session']['allies'][0]['champion_id']=89
        data['session']['allies'][1]['champion_id']=22
        draft=visible_draft(data,CATALOGUE)
        self.assertEqual((draft['ally_adc'],draft['ally_support']),('Leona','Ashe'))

    def test_pick_ban_conflict_disables_application(self):
        data=snapshot();data['session']['bans'].append(51)
        self.assertFalse(visible_draft(data,CATALOGUE)['available'])

    def test_all_locked_roles_are_unavailable_even_without_enemy_lane_assignment(self):
        data=snapshot();data['session']['allies'].append({'cell_id':2,'champion_id':119,'locked':True,'role':'jungle'})
        data['session']['bans']=[]
        draft=visible_draft(data,CATALOGUE)
        self.assertIn('Draven',draft['taken']);self.assertIn('Caitlyn',draft['taken'])
        self.assertIsNone(draft['enemy_adc'])

    def test_automatic_roles_use_only_locked_visible_picks(self):
        data=snapshot();data['session']['enemies'][1]['locked']=False
        draft=visible_draft(data,CATALOGUE,auto_roles=True)
        self.assertEqual(draft['enemy_adc'],'Caitlyn')
        self.assertIsNone(draft['enemy_support'])
        self.assertEqual(draft['role_inference']['visible_count'],1)

    def test_normal_draft_auto_adc_with_ambiguous_support(self):
        data=snapshot();data['queue_id']=400
        draft=visible_draft(data,CATALOGUE,auto_roles=True)
        self.assertEqual(draft['enemy_adc'],'Caitlyn')
        self.assertIsNone(draft['enemy_support'])
        self.assertEqual(draft['role_inference']['assignments']['support']['suggested_champion'],'Lux')
        self.assertFalse(draft['role_inference']['calibrated'])

    def test_auto_roles_respect_manual_selection_and_visible_only_boundary(self):
        draft=visible_draft(snapshot(),CATALOGUE,enemy_support='Lux',auto_roles=True)
        self.assertEqual(draft['enemy_adc'],'Caitlyn');self.assertEqual(draft['enemy_support'],'Lux')
        self.assertEqual(draft['role_inference']['assignments']['support']['confidence'],'manual')
        with self.assertRaises(ValueError):
            visible_draft(snapshot(),CATALOGUE,enemy_support='Leona',auto_roles=True)

    def test_automatic_roles_leave_non_champselect_empty(self):
        data=snapshot();data['phase']='Lobby'
        draft=visible_draft(data,CATALOGUE,auto_roles=True)
        self.assertFalse(draft['available']);self.assertIsNone(draft['role_inference'])

    def test_client_enemy_role_fields_do_not_override_inference(self):
        data=snapshot();data['session']['enemies'][0]['role']='support'
        data['session']['enemies'][1]['role']='bottom'
        draft=visible_draft(data,CATALOGUE,auto_roles=True)
        self.assertEqual(draft['enemy_adc'],'Caitlyn')
        self.assertIsNone(draft['enemy_support'])

    def test_auto_role_flag_requires_boolean(self):
        with self.assertRaises(ValueError):visible_draft(snapshot(),CATALOGUE,auto_roles='yes')
