"""Fast movement and stable content tests without a live client or Qt runtime."""
from __future__ import annotations
import ast
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from botlane.overview_layout import dock_panel,profile_rows,result_view_key,demo_overview_rows,overview_caption,overview_breakdown
from botlane.overview_native import LeagueWindowTracker
from test_overview_native_mock import FakeApi, MonitorInfo, c, w

ROOT=Path(__file__).resolve().parents[1]

class StableGeometryTests(unittest.TestCase):
    def test_retains_side_if_both_gutters_fit(self):
        work=(0,0,1920,1040);client=(320,100,1500,850)
        self.assertEqual(dock_panel(client,work)['side'],'left')
        p=dock_panel(client,work,previous_side='right')
        self.assertEqual(p['side'],'right');self.assertEqual(p['x'],1508)
    def test_changes_side_if_current_gutter_no_longer_fits(self):
        p=dock_panel((170,100,1500,850),(0,0,1920,1040),previous_side='left')
        self.assertEqual(p['side'],'right');self.assertFalse(p['overlap'])
    def test_narrowing_quantized_to_avoid_continuous_relayout(self):
        sizes=[]
        for x in range(268,275):
            p=dock_panel((x,100,1550,850),(0,0,1760,900),preferred=(286,676),minimum_width=224,previous_side='left',size_step=8)
            self.assertEqual(p['side'],'left');self.assertLessEqual(p['x']+p['width'],x-8);self.assertFalse(p['overlap']);sizes.append(p['width'])
        self.assertLessEqual(len(set(sizes)),2)
    def test_overlap_does_not_flip_sides_when_both_gutters_too_small(self):
        p=dock_panel((150,100,1780,850),(0,0,1920,1040),previous_side='right')
        self.assertTrue(p['overlap']);self.assertEqual(p['side'],'right')
    def test_higher_dpi_and_negative_coordinates(self):
        p=dock_panel((-1550,90,-300,900),(-1920,0,0,1040),preferred=(429,1014),minimum_width=336,gap=12,previous_side='left',size_step=12)
        self.assertGreaterEqual(p['x'],-1908);self.assertLessEqual(p['x']+p['width'],-1562);self.assertLessEqual(p['y']+p['height'],1028)

class ViewKeyTests(unittest.TestCase):
    def setUp(self):self.rows=demo_overview_rows();self.names={'MissFortune':'Miss Fortune','Renata':'Renata Glasc'}
    @staticmethod
    def advice(row):
        r=(row.get('rule_evidence') or [{}])[0]
        return {'strength':r.get('text',''),'risk':r.get('caution','')}
    def key(self,rows):return result_view_key(rows,self.names,'duo','',self.advice)
    def test_identical_recommendations_have_same_visible_key(self):
        self.assertEqual(self.key(self.rows),self.key(copy.deepcopy(self.rows)))
    def test_hidden_ranking_change_does_not_rebuild_cards(self):
        r=copy.deepcopy(self.rows);r[-1]['score']=40.0
        self.assertEqual(self.key(self.rows),self.key(r))
    def test_score_text_history_and_risk_are_part_of_key(self):
        for mutate in (lambda r:r[0].update(score=64.0),lambda r:r[0]['familiarity']['adc'].update(recent90=1),lambda r:r[0]['rule_evidence'][0].update(caution='Nuovo rischio')):
            r=copy.deepcopy(self.rows);mutate(r);self.assertNotEqual(self.key(self.rows),self.key(r))
    def test_demo_has_no_personal_ids_and_assets_exist(self):
        for row in self.rows:
            for role in ('adc','support'):self.assertTrue((ROOT/'data'/'portraits'/f'{row[role]}.png').is_file())
            self.assertNotIn('player_id',row);self.assertNotIn('match_id',row)
        self.assertIn('V',profile_rows(self.rows[0],'duo')['adc'][0]);self.assertNotIn('%',profile_rows(self.rows[0],'duo')['adc'][0])
    def test_breakdown_preserves_real_signed_terms_and_does_not_invent_strength(self):
        row={'terms':[{'group':'matchup','points':3.5},{'group':'lane','points':-2.0},{'group':'personal','points':.25},{'group':'mechanics','rule_id':'synergy:one','points':1.5},{'group':'mechanics','rule_id':'counter:two','points':-.7},{'group':'goal','points':2.0}]}
        self.assertEqual([x[1] for x in overview_breakdown(row)],[3.5,.25,-2.7,1.5]);self.assertIsNone(overview_breakdown({'terms':[]})[1][1])
    def test_breakdown_changes_invalidate_visible_key(self):
        copy_rows=copy.deepcopy(self.rows);copy_rows[0]['terms'][0]['points']=4.0
        self.assertNotEqual(self.key(self.rows),self.key(copy_rows))
    def test_unknown_roles_have_explicit_caption(self):
        self.assertEqual(overview_caption(False,0),'Blind pick');self.assertEqual(overview_caption(True,1),'Draft parziale');self.assertEqual(overview_caption(True,2),'Bot lane avversaria')

# Exercise the exact positioning method without importing the optional GUI.
TREE=ast.parse((ROOT/'desktop.py').read_text(encoding='utf-8'))
WINDOW=next(n for n in TREE.body if isinstance(n,ast.ClassDef) and n.name=='Window')
METHOD=next(n for n in WINDOW.body if isinstance(n,ast.FunctionDef) and n.name=='track_overview')
NS={'dock_panel':dock_panel}
exec(compile(ast.Module(body=[METHOD],type_ignores=[]),'<track_overview>','exec'),NS)
track_overview=NS['track_overview']

class Timer:
    def __init__(self):self.ms=16;self.stopped=False
    def interval(self):return self.ms
    def setInterval(self,x):self.ms=x
    def stop(self):self.stopped=True

class Panel:
    def __init__(self):self.detached=False;self.visible=True;self.size=(286,676);self.resizes=[];self.shows=0;self.hides=0
    def width(self):return self.size[0]
    def height(self):return self.size[1]
    def resize(self,*size):self.resizes.append(size);self.size=size
    def isVisible(self):return self.visible
    def show(self):self.visible=True;self.shows+=1
    def hide(self):self.visible=False;self.hides+=1

class MotionLoopTests(unittest.TestCase):
    def setUp(self):
        self.target={'hwnd':10,'client':(350,100,1500,900),'work':(0,0,1920,1040),'dpi':96,'foreground_is_league':True}
        self.moves=[];self.reset=0
        def move(p):self.moves.append(dict(p));return True
        def reset():self.reset+=1
        self.window=SimpleNamespace(_closing=False,_active_overview=lambda:True,_reset_overview_session=reset,_overview_dismissed=False,_overview_force=False,
            overview_enabled=SimpleNamespace(isChecked=lambda:True),overview=Panel(),overview_motion_timer=Timer(),_overview_tracker=SimpleNamespace(target=lambda:self.target),
            _overview_side=None,_overview_placement=None,_move_overview_native=move,_float_overview=lambda:None)
    def test_only_moves_when_geometry_changes(self):
        track_overview(self.window);self.assertEqual(len(self.moves),1);self.assertEqual(self.window.overview.resizes,[])
        for i in range(10):track_overview(self.window)
        self.assertEqual(len(self.moves),1)
        for x in range(351,401):
            self.target['client']=(x,100,x+1150,900);track_overview(self.window)
        self.assertEqual(len(self.moves),51);self.assertEqual(self.window.overview.resizes,[]);self.assertEqual(self.window.overview_motion_timer.ms,16)
    def test_narrower_gutter_resizes_only_on_size_change(self):
        self.window._overview_side='left';self.target['client']=(268,100,1550,850);self.target['work']=(0,0,1760,900)
        track_overview(self.window);self.assertEqual(len(self.window.overview.resizes),1)
        self.target['client']=(269,100,1551,850);track_overview(self.window)
        self.assertEqual(len(self.window.overview.resizes),1)
    def test_detached_window_is_never_repositioned(self):
        self.window.overview.detached=True
        for i in range(5):track_overview(self.window)
        self.assertEqual(self.moves,[]);self.assertEqual(self.window.overview.resizes,[]);self.assertEqual(self.window.overview_motion_timer.ms,100)
    def test_focus_loss_hides_and_slows_then_recovers(self):
        saved=self.target;track_overview(self.window);self.target=None;track_overview(self.window)
        self.assertFalse(self.window.overview.visible);self.assertEqual(self.window.overview_motion_timer.ms,100)
        self.target=saved;track_overview(self.window)
        self.assertTrue(self.window.overview.visible);self.assertEqual(self.window.overview_motion_timer.ms,16)
    def test_no_draft_resets_without_window_access(self):
        self.window._active_overview=lambda:False
        self.window._overview_tracker.target=lambda:self.fail('Unexpected native call')
        track_overview(self.window);self.assertEqual(self.reset,1)
    def test_dismissed_stops_timer(self):
        self.window._overview_dismissed=True;track_overview(self.window)
        self.assertFalse(self.window.overview.visible);self.assertTrue(self.window.overview_motion_timer.stopped)

class CachedNativeTrackerTests(unittest.TestCase):
    def setUp(self):
        self.api=FakeApi();self.tracker=LeagueWindowTracker();self.tracker._windows=lambda:(c,w,self.api,self.api,MonitorInfo,lambda fn:fn)
        self.calls=0;original=self.api.OpenProcess
        def open_process(*args):self.calls+=1;return original(*args)
        self.api.OpenProcess=open_process
    def test_fast_polling_reuses_identity_and_checks_each_rect(self):
        with patch('botlane.overview_native.time.monotonic',return_value=10.0):
            for x in range(320,380):
                self.api.windows[10]=(501,(x,100,1600,900));self.assertEqual(self.tracker.target()['client'][0],x)
            self.assertEqual(self.calls,1)
        with patch('botlane.overview_native.time.monotonic',return_value=11.1):self.assertIsNotNone(self.tracker.target())
        self.assertEqual(self.calls,2)
    def test_changed_process_and_unrelated_focus_are_checked(self):
        with patch('botlane.overview_native.time.monotonic',return_value=10):
            self.assertIsNotNone(self.tracker.target());self.api.windows[10]=(900,(320,100,1600,900));self.assertIsNone(self.tracker.target());self.assertEqual(self.calls,2)
    def test_minimized_window_not_cached_as_visible(self):
        with patch('botlane.overview_native.time.monotonic',return_value=10):
            self.assertIsNotNone(self.tracker.target());self.api.minimized.add(10);self.assertIsNone(self.tracker.target())

if __name__=='__main__':unittest.main()
