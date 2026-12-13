"""Headless regression contracts; the Qt integration tests cover interaction when available."""
import ast
from pathlib import Path
import unittest
from botlane.client_status import client_status

ROOT=Path(__file__).resolve().parents[1]
CODE=(ROOT/'desktop.py').read_text(encoding='utf-8')
WINDOW=next(n for n in ast.parse(CODE).body if isinstance(n,ast.ClassDef) and n.name=='Window')
METHODS={n.name:ast.get_source_segment(CODE,n) for n in WINDOW.body if isinstance(n,ast.FunctionDef)}

class AutoOnlyTests(unittest.TestCase):
    def test_removed_manual_controls_and_paths(self):
        for name in ('toggle_manual','toggle_lcu','load_example','draft_changed'):
            self.assertNotIn(name,METHODS)
        for name in ('manual_toggle','manual_actions','example_button','apply_lcu_button','lcu_follow','pick_subtitle','inference_notice','result_summary'):
            self.assertNotIn('self.'+name,CODE)
        self.assertNotIn('setEditable(True)',METHODS['_build_draft'])
        self.assertIn('combo.hide()',METHODS['_build_draft'])
        self.assertIn('self.bans.setReadOnly(True)',METHODS['_build_draft'])
    def test_always_on_and_guarded_by_live_phase(self):
        self.assertIn("save_client_settings({'auto_connect':True})",METHODS['restore_client_settings'])
        self.assertIn('self.lcu_timer.start()',METHODS['restore_client_settings'])
        self.assertIn("self._lcu_snapshot.get('phase')!='ChampSelect':return",METHODS['calculate'])
        self.assertIn('self.apply_lcu()',METHODS['receive_lcu'])
        self.assertNotIn('self.calculate()',METHODS['auto_calculate'])
        self.assertIn('self.clear_live_draft()',METHODS['receive_lcu'])
        self.assertIn('self.clear_live_draft()',METHODS['invalidate_lcu'])
        self.assertIn('self.clear_live_draft()',METHODS['lcu_failed'])
    def test_override_options_only_from_visible_enemies(self):
        self.assertIn("for champion in visible['enemy_options']",METHODS['receive_lcu'])
        self.assertIn('enemy_adc=self.live_enemy_adc.currentData()',METHODS['apply_lcu'])
        self.assertIn('other.blockSignals(True);_select(other,None)',METHODS['live_roles_changed'])
        self.assertIn('live.setEnabled(self._lcu_managed and live.count()>1)',METHODS['update_draft_context'])
    def test_status_text_and_distinct_colors(self):
        keys=['waiting','Matchmaking','ReadyCheck','ChampSelect','InProgress','error']
        states=[client_status(k) for k in keys]
        self.assertEqual(len(set(x['color'] for x in states)),len(keys))
        self.assertEqual(client_status('ChampSelect')['label'],'Champion select')
        self.assertEqual(client_status('InProgress')['label'],'In partita')
        self.assertEqual(client_status('unexpected')['label'],'Client online')
        for state in states:
            self.assertRegex(state['color'],r'^#[0-9a-f]{6}$');self.assertTrue(state['empty'])

if __name__=='__main__':unittest.main()
