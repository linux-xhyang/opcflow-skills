from pathlib import Path
import importlib.util
import io
import json
import unittest
from unittest import mock

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('parent_resolver', ROOT/'skills/herdr-flow-simple-orchestrator/scripts/resolve-current-parent.py')
resolver=importlib.util.module_from_spec(spec);spec.loader.exec_module(resolver)
import agent_launcher as launcher


class CurrentParentTest(unittest.TestCase):
    def test_core_context_works_for_any_agent_without_native_thread(self):
        for cli in ('codex','claude-code','traex','hermes'):
            out=io.StringIO()
            with mock.patch.object(resolver,'core_terminal',return_value={'address':'t1','state':'live','created_ms':7,'foreground':{'name':cli}}), mock.patch('sys.stdout',out):
                self.assertEqual(resolver.main([]),0)
            self.assertEqual(json.loads(out.getvalue())['address'],'t1')

    def test_missing_context_fails_without_searching_other_terminals(self):
        with mock.patch.dict('os.environ',{},clear=True), mock.patch('subprocess.run',return_value=mock.Mock(returncode=1,stdout='needs_target',stderr='')) as call:
            with self.assertRaisesRegex(ValueError,'unavailable'):
                launcher.core_terminal()
        self.assertEqual(call.call_args.args[0],['hc','get','--json'])

    def test_current_hc_environment_is_used_and_finished_is_rejected(self):
        with mock.patch.dict('os.environ',{'HC_TERMINAL_ID':'t8'},clear=True), mock.patch('subprocess.run',return_value=mock.Mock(returncode=0,stdout='{"address":"t8","state":"finished"}')) as call:
            with self.assertRaisesRegex(ValueError,'not live'):
                launcher.core_terminal()
        self.assertEqual(call.call_args.args[0],['hc','get','t8','--json'])
