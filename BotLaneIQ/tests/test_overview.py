"""Pure geometry and view contract tests, plus optional offscreen GUI tests."""
from __future__ import annotations
import os
import ast
from pathlib import Path
import tempfile
import unittest
from importlib.util import find_spec
from unittest.mock import patch
from botlane.overview_layout import active_draft,dock_panel,candidate_title,compact_profile,demo_overview_rows
from botlane.overview_native import LeagueWindowTracker,is_league_executable
from botlane.app_service import AppService

ROOT=Path(__file__).resolve().parents[1]

class OverviewLayoutTests(unittest.TestCase):
    def test_prefers_left_like_reference(self):
        p=dock_panel((320,150,1600,880),(0,0,1920,1040))
        self.assertEqual(p['side'],'left');self.assertFalse(p['overlap'])
        self.assertEqual(p['x']+p['width'],312);self.assertEqual(p['y'],150)
    def test_right_if_left_is_too_small(self):
        p=dock_panel((0,100,1400,850),(0,0,1920,1040))
        self.assertEqual(p['side'],'right');self.assertEqual(p['x'],1408);self.assertFalse(p['overlap'])
    def test_shrinks_to_available_gutter(self):
        p=dock_panel((258,100,1510,800),(0,0,1760,900))
        self.assertEqual(p['side'],'left');self.assertTrue(222<=p['width']<270);self.assertFalse(p['overlap'])
    def test_maximized_client_stays_at_edge(self):
        p=dock_panel((0,0,1920,1040),(0,0,1920,1040))
        self.assertTrue(p['overlap']);self.assertEqual(p['x'],8);self.assertLessEqual(p['y']+p['height'],1032)
    def test_negative_monitor_coordinates_and_taskbar(self):
        p=dock_panel((-1600,220,-300,900),(-1920,40,0,920))
        self.assertLess(p['x'],0);self.assertGreaterEqual(p['x'],-1912);self.assertLessEqual(p['y']+p['height'],912)
    def test_scaled_display_rect(self):
        p=dock_panel((480,150,2100,1400),(0,0,2880,1560),preferred=(405,1005),minimum_width=333,gap=12)
        self.assertEqual(p['x']+p['width'],468);self.assertFalse(p['overlap'])
    def test_tiny_work_area_does_not_return_out_of_bounds(self):
        p=dock_panel((0,0,300,200),(0,0,300,200))
        self.assertGreaterEqual(p['x'],0);self.assertGreaterEqual(p['y'],0);self.assertLessEqual(p['x']+p['width'],300);self.assertLessEqual(p['y']+p['height'],200)
    def test_rejects_bad_rect(self):
        with self.assertRaises(ValueError):dock_panel((0,0,0,20),(0,0,100,100))
    def test_lifecycle_and_stale_guard(self):
        snap={'phase':'ChampSelect','connected':True,'queue_id':420,'session':{}}
        self.assertTrue(active_draft(snap,True,0,'ChampSelect'))
        self.assertTrue(active_draft(snap,True,15,'ChampSelect'))
        self.assertFalse(active_draft(snap,True,15.01,'ChampSelect'))
        self.assertFalse(active_draft(snap,False,0,'ChampSelect'))
        self.assertFalse(active_draft(snap,True,0,'error'))
        for phase in ('Lobby','Matchmaking','GameStart','InProgress','EndOfGame'):
            self.assertFalse(active_draft({**snap,'phase':phase},True,0,phase))
        self.assertFalse(active_draft({**snap,'connected':False},True,0,'ChampSelect'))
        self.assertFalse(active_draft({**snap,'queue_id':450},True,0,'ChampSelect'))
        self.assertFalse(active_draft({**snap,'session':None},True,0,'ChampSelect'))
        self.assertFalse(active_draft(None,True,0,'ChampSelect'))
    def test_titles_match_mode_and_show_duo(self):
        item={'adc':'Draven','support':'Leona'};names={'Draven':'Draven','Leona':'Leona'}
        self.assertEqual(candidate_title(item,names,'duo'),(('Draven','Leona'),'Draven + Leona'))
        self.assertEqual(candidate_title(item,names,'support'),(('Leona',),'Leona'))
        self.assertEqual(candidate_title({},names,'adc'),((),'—'))
    def test_observed_experience_not_win_probability(self):
        item={'support':'Leona','familiarity':{'support':{'recent90':27,'wins':16,'outcomes':27}}}
        self.assertEqual(compact_profile(item,'support'),'16V–11S · 27 /90g')
        self.assertNotIn('%',compact_profile(item,'support'))
        self.assertEqual(compact_profile({'adc':'Ashe'},'adc'),'Storico non disponibile')
    def test_exe_verification_exact_basename(self):
        self.assertTrue(is_league_executable(r'C:\Riot Games\League of Legends\LeagueClientUx.exe'))
        self.assertTrue(is_league_executable(r'D:\League\LEAGUECLIENT.EXE'))
        for invalid in ('League of Legends.exe','LeagueClientUxRender.exe','NotLeagueClient.exe','RiotClientServices.exe',''):
            self.assertFalse(is_league_executable(invalid))
    @unittest.skipIf(os.name=='nt','Test fallback non Windows')
    def test_native_fails_closed_outside_windows(self):
        self.assertIsNone(LeagueWindowTracker().target());self.assertFalse(LeagueWindowTracker().move_panel(1,0,0))
    def test_overview_preference_persists_without_history(self):
        with tempfile.TemporaryDirectory() as path:
            service=AppService(path)
            service.save_preferences({'overview_enabled':False});self.assertIs(AppService(path).state()['preferences']['overview_enabled'],False)
            with self.assertRaises(ValueError):service.save_preferences({'overview_enabled':'false'})
    def test_no_independent_client_or_ranking(self):
        code=(ROOT/'botlane'/'overview.py').read_text();ast.parse(code)
        for name in ('LCUClient','RiotClient','AppService','recommend('):self.assertNotIn(name,code)
        source=(ROOT/'desktop.py').read_text();ast.parse(source)
        self.assertIn('self._overview_tracker.move_panel(int(self.overview.winId())',source)
        self.assertIn('self.overview_timer.stop();self.overview.hide()',source)
        self.assertIn('if champion is not None and champion not in self._last_visible_enemies:return',source)
        native=(ROOT/'botlane'/'overview_native.py').read_text()
        self.assertIn('pid.value!=os.getpid():return False',native)

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
QT_AVAILABLE=find_spec('PySide6') is not None
if QT_AVAILABLE:
    from PySide6.QtWidgets import QApplication,QComboBox,QLabel
    from botlane.overview import OverviewWindow

@unittest.skipUnless(QT_AVAILABLE,'Qt non disponibile: panoramica grafica non eseguita')
class OverviewQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):self.window=OverviewWindow()
    def tearDown(self):self.window.hide();self.window.deleteLater();self.app.processEvents()
    def test_roles_mirror_original_without_emitting_changes(self):
        original={role:QComboBox() for role in ('adc','support')};labels={role:QLabel('Stima alta') for role in original}
        for combo in original.values():combo.addItem('Auto · Caitlyn',None);combo.addItem('Caitlyn','Caitlyn');combo.addItem('Lux','Lux')
        events=[];self.window.role_changed.connect(lambda r,c:events.append((r,c)))
        self.window.update_roles(original,labels,'adc','Con Nautilus');self.assertEqual(events,[])
        self.window.role_boxes['support'].setCurrentIndex(2);self.assertEqual(events,[('support','Lux')])
        original['support'].setCurrentIndex(2);self.window.update_roles(original,labels,'adc','Con Nautilus');self.assertEqual(len(events),1)
    def test_real_render_and_empty_reset(self):
        rows=[{'adc':c,'support':'Leona','score':52.1-i,'known_slots':4,'terms':[],'rule_evidence':[]} for i,c in enumerate(('Draven','Jinx','Ashe'))]
        self.window.update_results(rows,{},'adc','');self.window.show();self.app.processEvents()
        self.assertFalse(self.window.grab().isNull())
        text=' '.join(x.text() for x in self.window.findChildren(QLabel));self.assertIn('DRAVEN',text);self.assertIn('/100',text);self.assertIn('JINX',text)
        self.window.clear_content();self.app.processEvents();self.assertEqual(self.window._rows,[])
    def test_widgets_are_reused_and_latest_rows_used_for_details(self):
        import copy
        rows=demo_overview_rows();self.window.update_results(rows,{},'duo','');self.window.show();self.app.processEvents()
        art=self.window.hero_art;cards=tuple(self.window.alternatives);latest=copy.deepcopy(rows);latest[3]['score']=40
        self.window.update_results(latest,{},'duo','');self.assertIs(self.window.hero_art,art);self.assertEqual(tuple(self.window.alternatives),cards);self.assertIs(self.window._rows,latest)
        events=[];self.window.detail_requested.connect(lambda i,r:events.append((i,r)));cards[0].click();self.assertIs(events[0][1],latest)
    def test_narrow_panel_and_text_tooltips(self):
        self.window.resize(224,676);self.window.update_results(demo_overview_rows(),{'MissFortune':'Miss Fortune','Renata':'Renata Glasc'},'duo','');self.window.show();self.app.processEvents()
        self.assertFalse(self.window.grab().isNull());self.assertTrue(self.window.strength.toolTip());self.assertEqual(self.window.hero_art.champions,('Draven','Leona'))
        self.assertLessEqual(self.window.scroll.widget().width(),self.window.scroll.viewport().width())
    def test_demo_is_labelled_and_no_live_detail_signal(self):
        demo=OverviewWindow(preview=True);demo.update_results(demo_overview_rows(),{},'duo','');demo.show();self.app.processEvents()
        events=[];demo.detail_requested.connect(lambda *args:events.append(args));demo._detail(0)
        self.assertEqual(events,[]);self.assertFalse(demo.mode.isEnabled());self.assertIn('demo',demo.draft_caption.text().lower());demo.hide();demo.deleteLater()
    def test_reference_layout_single_and_duo_at_two_widths(self):
        rows=demo_overview_rows();names={'MissFortune':'Miss Fortune','Renata':'Renata Glasc'}
        for width in (224,286):
            for mode in ('adc','duo','support'):
                self.window.resize(width,676);self.window.update_results(rows,names,mode,'');self.window.show();self.app.processEvents()
                first,second=self.window.alternatives
                self.assertEqual(first.y(),second.y());self.assertLess(first.geometry().right(),second.geometry().left())
                self.assertEqual(self.window.hero_art.geometry(),self.window.hero_card.rect())
                self.assertFalse(self.window.mode.isVisible());self.assertFalse(self.window.enemy_controls.isVisible())
                for card in self.window.alternatives:
                    self.assertLess(card.title.geometry().bottom(),card.score.geometry().top())
                    self.assertLessEqual(card.score.geometry().right(),card.width())
                    self.assertLessEqual(card.score.geometry().bottom(),card.height())
                self.assertFalse(self.window.grab().isNull())
    def test_preview_mode_changes_only_preview(self):
        demo=OverviewWindow(preview=True);events=[];demo.mode_changed.connect(events.append)
        demo.update_results(demo_overview_rows(),{},'adc','');demo._change_mode('duo')
        self.assertEqual(events,[]);self.assertEqual(demo.hero_art.champions,('Draven','Leona'));demo.deleteLater()
    def test_dismiss_is_separate_from_main_application(self):
        events=[];self.window.dismissed.connect(lambda:events.append(True));self.window.show();self.window.close();self.assertFalse(self.window.isVisible());self.assertEqual(events,[True])

if __name__=='__main__':unittest.main()
