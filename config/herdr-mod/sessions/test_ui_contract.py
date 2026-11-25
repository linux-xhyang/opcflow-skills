"""Packaging contracts; behavior tests are in main.test.mjs and helper/tests."""
from pathlib import Path
import unittest

ROOT = Path(__file__).parent


class SessionsUiContractTest(unittest.TestCase):
    def test_live_mod_does_not_launch_python(self):
        for filename in ('main.js', 'session-backends.js', 'session-model.js'):
            source = (ROOT / filename).read_text()
            self.assertNotIn('python3', source)
            self.assertNotIn('REMOTE_SCANNER_BOOTSTRAP', source)
        self.assertIn('herdr-sessions', (ROOT / 'session-backends.js').read_text())

    def test_restore_is_structured_and_host_scoped(self):
        source = (ROOT / 'main.js').read_text()
        self.assertRegex(source, r'machine:\s*s\.machine')
        self.assertRegex(source, r'argv,\s*name:')
        self.assertIn('findOpen(s, terminals())', source)
        self.assertIn('cx.stop_propagation()', source)

    def test_helper_dependency_is_commit_pinned(self):
        cargo = (ROOT / 'helper/Cargo.toml').read_text()
        self.assertIn('rev = "a9e57b60388512bd53329a9ecb9e39fc665aa24a"', cargo)
        self.assertTrue((ROOT / 'helper/Cargo.lock').exists())
        self.assertTrue((ROOT / 'HOPBACK-LICENSE').exists())

    def test_existing_keyboard_entry_preserved(self):
        import json
        config = json.loads((ROOT.parents[1] / 'herdr-app/keys.json').read_text())
        self.assertEqual(config['global']['cmd-shift-h'], 'mod.open:sessions')

    def test_quick_continue_shares_the_same_host_and_identity_contract(self):
        for name in ('session-model.js', 'session-backends.js'):
            self.assertEqual((ROOT / name).read_text(), (ROOT.parent / 'sessions-continue' / name).read_text())


if __name__ == '__main__':
    unittest.main()
