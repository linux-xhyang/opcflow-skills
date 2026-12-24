import importlib.util
import io
from pathlib import Path
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('singleton', ROOT/'skills/herdr-flow-simple-orchestrator/scripts/check-worker-singleton.py')
singleton = importlib.util.module_from_spec(spec); spec.loader.exec_module(singleton)


class WorkerSingletonTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.workspace = str(Path(temp.name).resolve())
        self.worker = {'address':'t8', 'parent':'t1', 'state':'live', 'created_ms':42,
                       'labels':{'flow':'herdr-simple','workspace':self.workspace,'role':'reviewer','launch_digest':'old'},
                       'status':{'state':'idle'}}

    def decide(self, workers=None, **kwargs):
        return singleton.decide([self.worker] if workers is None else workers, 't1', self.workspace, 'reviewer', **kwargs)

    def test_parent_and_workspace_and_logical_role_define_identity(self):
        for field, value in (('parent','t2'), ('workspace',self.workspace+'/other'), ('role','tester')):
            worker = {**self.worker, 'labels':dict(self.worker['labels'])}
            if field == 'parent': worker[field]=value
            else: worker['labels'][field]=value
            with self.subTest(field=field): self.assertEqual(self.decide([worker])['decision'], 'create')
        self.worker['labels']['run']='another-business-run'
        self.assertEqual(self.decide()['terminal'], 't8')

    def test_busy_always_waits_including_configuration_change(self):
        self.worker['status']['state']='working'
        self.assertEqual(self.decide(launch_digest='new', result_handled=True)['decision'], 'wait')

    def test_prior_result_must_be_handled_before_reuse_or_replacement(self):
        self.assertEqual(self.decide(launch_digest='new')['decision'], 'collect')
        self.assertEqual(self.decide(launch_digest='new', result_handled=True)['decision'], 'replace_when_ready')

    def test_idle_and_done_use_supported_send_conditions(self):
        for state, expected in (('idle','idle'), ('done',None)):
            self.worker['status']['state']=state
            result=self.decide(launch_digest='old', result_handled=True)
            self.assertEqual((result['decision'],result['send_condition']),('reuse',expected))

    def test_duplicates_block_and_do_not_reserve_or_launch(self):
        result=self.decide([self.worker,{**self.worker,'address':'t9'}])
        self.assertEqual(result['decision'],'blocked')
        self.assertEqual(result['terminals'],['t8','t9'])

    def test_blocked_and_unknown_states_do_not_allow_delivery(self):
        for status, decision in (('blocked','inspect'), ('error','inspect'), (None,'blocked')):
            self.worker['status']=status
            self.assertEqual(self.decide(result_handled=True)['decision'],decision)

    def test_finished_releases_name_and_retains_history(self):
        self.worker['state']='finished'
        self.assertEqual(self.decide()['decision'],'create')

    def test_name_is_stable_unique_across_parent_workspace_role(self):
        name=self.decide([])['name']
        self.assertLessEqual(len(name),32)
        self.assertEqual(name,singleton.worker_name('t1',self.workspace,'reviewer'))
        for parent, workspace, role in (('t2',self.workspace,'reviewer'),('t1',self.workspace+'/x','reviewer'),('t1',self.workspace,'tester')):
            self.assertNotEqual(name,singleton.worker_name(parent,workspace,role))

    def test_live_name_conflict_with_other_identity_blocks(self):
        self.worker['name']=self.decide([])['name'];self.worker['parent']='other'
        self.assertEqual(self.decide()['decision'],'blocked')

    def test_new_names_show_role_and_fit_core_limit(self):
        for role in singleton.ROLES:
            with self.subTest(role=role):
                name = singleton.worker_name('t1', self.workspace, role)
                self.assertRegex(name, rf'^hs-{role}-[0-9a-f]{{16}}$')
                self.assertLessEqual(len(name), 32)

    def test_old_hash_name_is_preserved_when_reusing_or_waiting(self):
        old_name = 'hs-' + 'a' * 24
        self.worker['name'] = old_name
        for state, handled, decision in (
            ('idle', False, 'collect'), ('idle', True, 'reuse'),
            ('done', True, 'reuse'), ('working', True, 'wait'),
            ('blocked', True, 'inspect'),
        ):
            with self.subTest(state=state, handled=handled):
                self.worker['status'] = {'state': state}
                result = self.decide(launch_digest='old', result_handled=handled)
                self.assertEqual(result['decision'], decision)
                self.assertEqual(result['terminal'], 't8')
                self.assertEqual(result['name'], old_name)

    def test_new_name_uses_canonical_workspace_for_symlink_alias(self):
        alias = Path(self.workspace) / 'same-workspace'
        alias.symlink_to(self.workspace, target_is_directory=True)
        self.assertEqual(
            singleton.worker_name('t1', alias, 'reviewer'),
            singleton.worker_name('t1', self.workspace, 'reviewer'),
        )

    def test_legacy_stage_names_and_explicit_role_precedence(self):
        del self.worker['labels']['role']
        self.worker['labels']['stage']='review-r1'
        self.assertEqual(self.decide()['terminal'],'t8')
        self.worker['labels']['role']='reviewer';self.worker['labels']['stage']='test-r1'
        self.assertEqual(self.decide()['terminal'],'t8')
        self.assertEqual(singleton._role({'stage':'test-r1'}),'tester')
        self.assertEqual(singleton._role({'role':'research'}),'researcher')

    def test_ambiguous_legacy_worker_requires_inspection(self):
        del self.worker['labels']['workspace']
        self.assertEqual(self.decide()['decision'],'blocked')

    def test_coordinator_is_not_a_worker_and_has_no_singleton_slot(self):
        # The Coordinator is an entry, not a role worker: it has no slot and is never adopted.
        self.assertEqual(singleton.ROLES, ('researcher', 'document', 'scope', 'developer', 'reviewer', 'tester'))
        with self.assertRaisesRegex(ValueError, 'invalid logical role'):
            singleton.decide([], 't1', self.workspace, 'coordinator')
        with mock.patch('sys.stderr', io.StringIO()):
            for args in (['check', '--coordinator', 't1', '--workspace', self.workspace, '--role', 'coordinator'],
                         ['check', '--coordinator', 't1', '--workspace', self.workspace, '--role', 'dev']):
                with self.subTest(args=args), self.assertRaises(SystemExit) as raised:
                    singleton.main(args)
                self.assertEqual(raised.exception.code, 2)
        self.worker['labels']['role'] = 'coordinator'
        self.assertEqual(self.decide()['decision'], 'blocked')

    def test_worker_labels_use_the_seven_role_names(self):
        for role in singleton.ROLES:
            self.assertEqual(singleton._role({'role': role}), role)
        for unknown in ('dev', 'review', 'test', 'coordinator'):
            self.assertNotIn(singleton._role({'role': unknown}), singleton.ROLES)

    def test_check_canonicalizes_parent_and_only_reads_core(self):
        calls=[]
        def hc(*args):
            calls.append(args)
            if args==('get','parent-name'):return {'address':'t1','state':'live'}
            if args==('ls','--all'):return {'terminals':[{'address':'t8','state':'live'}]}
            return self.worker
        with mock.patch.object(singleton,'_hc',side_effect=hc):
            result=singleton.check_role('parent-name',self.workspace,'reviewer')
        self.assertEqual(result['parent'],'t1')
        self.assertTrue(all(call[0] in ('ls','get') for call in calls))
