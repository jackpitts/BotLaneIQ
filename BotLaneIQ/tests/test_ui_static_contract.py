"""Static test: synchronization UI has no legacy repair action.

Can run without Qt installed. Does not replace testing the actual Windows app.
"""
import ast
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]

class AccountUIContractTests(unittest.TestCase):
    def test_account_sync_keeps_auto_timeline_without_manual_recovery(self):
        code = (ROOT / 'desktop.py').read_text(encoding='utf-8')
        module = ast.parse(code)
        cls = next(node for node in module.body if isinstance(node, ast.ClassDef) and node.name == 'Window')
        functions = {n.name: n for n in cls.body if isinstance(n, ast.FunctionDef)}
        self.assertIn('_build_accounts', functions)
        self.assertIn('start_sync', functions)
        self.assertIn('poll_sync', functions)
        self.assertNotIn('start_repair_15', functions)
        self.assertNotIn('repair_button', code)
        self.assertNotIn('repair15', code)
        self.assertNotIn('Recupera metriche 15′', code)
        build = ast.get_source_segment(code, functions['_build_accounts'])
        self.assertIn('Timeline + metriche corsia 15′ (automatico)', build)
        self.assertIn("row.addWidget(self.sync_button)", build)
        self.assertIn("row.addWidget(self.cancel_button)", build)
        self.assertIn("self.with_timelines.setChecked(True)", build)
        start = ast.get_source_segment(code, functions['start_sync'])
        self.assertIn('self.with_timelines.isChecked()', start)
        self.assertIn('self.sync_button.setEnabled(False)', start)
        poll = ast.get_source_segment(code, functions['poll_sync'])
        self.assertIn('self.sync_button.setEnabled(True)', poll)

class ClientStatusUIContractTests(unittest.TestCase):
    def test_header_status_has_only_dot_and_state(self):
        code = (ROOT / 'desktop.py').read_text(encoding='utf-8')
        module = ast.parse(code)
        cls = next(node for node in module.body if isinstance(node, ast.ClassDef) and node.name == 'Window')
        functions = {n.name: n for n in cls.body if isinstance(n, ast.FunctionDef)}
        init = ast.get_source_segment(code, functions['__init__'])
        self.assertNotIn('statusCaption', init)
        self.assertNotIn('LEAGUE OF LEGENDS', init)
        self.assertIn('status_row.addWidget(self.status_dot', init)
        self.assertIn('status_row.addWidget(self.connection_status', init)
        self.assertNotIn('statusCaption', (ROOT / 'botlane/ui_widgets.py').read_text(encoding='utf-8'))
        update = ast.get_source_segment(code, functions['set_client_status'])
        self.assertIn("self.connection_status.setText(state['label'])", update)
        self.assertIn("state['color']", update)

if __name__ == '__main__':
    unittest.main()
