import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

# tools/ is local (gitignored): the Duo install verifier is not published.
VERIFIER = Path(__file__).resolve().parents[1] / 'tools' / 'verify_workflow_install.py'
verifier = None
if VERIFIER.exists():
    _spec = importlib.util.spec_from_file_location('verify_workflow_install', VERIFIER)
    verifier = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(verifier)


def install(root, inventory, user=None):
    for folder in ('userdata', 'workflow-data'):
        (root / folder).mkdir(parents=True, exist_ok=True)
    (root / 'userdata' / 'state.json').write_text(json.dumps(user or {'settings': {'sound': True}}), encoding='utf-8')
    (root / 'workflow-data' / 'inventory.json').write_text(json.dumps(inventory), encoding='utf-8')


def journal(**flow):
    return {'craft_config': {'total_limit': 0}, 'workflow_config': {'max_currency': 0},
            'workflow': dict(status='paused', crafts=3, listings=[{'id': 'a'}], sales=[], events=[], **flow)}


@unittest.skipUnless(verifier, 'local tools/verify_workflow_install.py not present')
class InstallVerifierTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.old, self.new = Path(self.temp.name) / 'old', Path(self.temp.name) / 'new'

    def test_precheck_refuses_a_journal_left_active(self):
        install(self.old, journal())
        self.assertEqual(verifier.precheck(self.old)['crafts'], 3)
        install(self.old, {**journal(), 'workflow': {**journal()['workflow'], 'status': 'running'}})
        with self.assertRaises(ValueError):
            verifier.precheck(self.old)

    def test_only_an_empty_craft_events_list_may_be_added(self):
        install(self.old, journal())
        install(self.new, journal(craft_events=[]))
        self.assertEqual(verifier.compare(self.old, self.new)['added_fields'], ['craft_events'])
        install(self.new, journal(craft_events=[{'message': 'roll'}]))
        with self.assertRaises(ValueError):
            verifier.compare(self.old, self.new)
        install(self.new, journal(craft_events=[], performance={}))
        with self.assertRaises(ValueError):
            verifier.compare(self.old, self.new)

    def test_only_a_stable_craft_timing_setting_may_be_added(self):
        install(self.old, journal())
        added = journal(); added['workflow_config']['craft_timing'] = 'stable'
        install(self.new, added)
        self.assertEqual(verifier.compare(self.old, self.new)['added_settings'], ['craft_timing'])
        faster = journal(); faster['workflow_config']['craft_timing'] = 'mine'
        install(self.new, faster)
        with self.assertRaisesRegex(ValueError, 'workflow_config.craft_timing'):
            verifier.compare(self.old, self.new)
        other = journal(); other['workflow_config'].update(craft_timing='stable', extra=1)
        install(self.new, other)
        with self.assertRaisesRegex(ValueError, 'workflow_config.extra'):
            verifier.compare(self.old, self.new)
        changed = journal(); changed['workflow_config']['max_currency'] = 5
        install(self.new, changed)
        with self.assertRaisesRegex(ValueError, 'workflow_config.max_currency'):
            verifier.compare(self.old, self.new)

    def test_any_changed_value_is_rejected(self):
        install(self.old, journal())
        changed = journal(craft_events=[]); changed['workflow']['crafts'] = 4
        install(self.new, changed)
        with self.assertRaisesRegex(ValueError, 'workflow.crafts'):
            verifier.compare(self.old, self.new)
        limits = journal(); limits['craft_config']['total_limit'] = 100
        install(self.new, limits)
        with self.assertRaisesRegex(ValueError, 'craft_config'):
            verifier.compare(self.old, self.new)
        install(self.new, journal(), user={'settings': {'sound': False}})
        with self.assertRaisesRegex(ValueError, 'Userdata'):
            verifier.compare(self.old, self.new)


if __name__ == '__main__':
    unittest.main()
