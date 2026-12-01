from pathlib import Path
import io
import json
import sys
import tempfile
import unittest
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import agent_launcher as launcher
from tests.test_agent_runtime_policy import BASE


class AgentLauncherTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = self.root / 'global.toml'
        self.config.write_text(BASE)
        self.env = mock.patch.dict('os.environ', {}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    def call(self, command, *args):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch('sys.stdout', out), mock.patch('sys.stderr', err):
            code = launcher.main([command, '--workspace', str(self.root), '--global-config', str(self.config), *args])
        return code, json.loads(out.getvalue() or 'null'), json.loads(err.getvalue() or 'null')

    def test_show_and_resolve_do_not_launch_or_query_core(self):
        with mock.patch('subprocess.run', side_effect=AssertionError('must not spawn')), \
             mock.patch('os.execvp', side_effect=AssertionError('must not exec')):
            self.assertEqual(self.call('show')[0], 0)
            self.assertEqual(self.call('resolve', '--role', 'developer')[1]['model'], 'codex-role')

    def test_launch_dry_run_checks_command_without_exec(self):
        with mock.patch('shutil.which', return_value='/bin/codex'), mock.patch('os.execvp') as execute:
            code, result, _ = self.call('launch', '--role', 'developer', '--dry-run')
        self.assertEqual(code, 0)
        self.assertEqual(result['argv'], ['codex', '--model', 'codex-role', '--bypass'])
        execute.assert_not_called()

    def test_label_role_and_workspace_override_template_and_report_directory(self):
        source = self.root / 'source'; source.mkdir()
        (source / '.herdr').mkdir()
        (source / '.herdr/agents_role.toml').write_text('schema_version=3\n[roles.researcher]\nmodel="source-only"')
        terminal = {'labels': {'flow':'herdr-simple','role':'researcher','workspace':str(source)}}
        result = launcher.effective_role('reviewer', self.root, self.config, terminal)
        self.assertEqual((result['role'], result['workspace'], result['model']), ('researcher', str(source.resolve()), 'source-only'))

    def test_missing_executable_fails_before_exec(self):
        with mock.patch('shutil.which', return_value=None), mock.patch('os.execvp') as execute:
            code, _, err = self.call('launch', '--role', 'developer')
        self.assertEqual(code, 2)
        self.assertIn('unavailable', err['error'])
        execute.assert_not_called()

    def test_launch_uses_literal_argv_and_sets_worker_role(self):
        # Shell metacharacters must stay a single model argument.
        model = 'literal-$(touch /tmp/never)-`id`'
        self.config.write_text(BASE.replace('codex-role', model))
        with mock.patch('shutil.which', return_value='/bin/codex'), mock.patch('os.execvp', side_effect=SystemExit(99)) as execute:
            with self.assertRaises(SystemExit):
                self.call('launch', '--role', 'developer')
        execute.assert_called_once_with('codex', ['codex', '--model', model, '--bypass'])
        self.assertEqual(launcher.os.environ['OPCFLOW_AGENT_ROLE'], 'developer')

    def test_configuration_race_or_wrong_labels_refuses_exec(self):
        resolved = launcher.effective_role('developer', self.root, self.config)
        for changed in ({'launch_digest':'changed'}, {'agent':'wrong'}, {'model':'wrong'}):
            labels = {'flow':'herdr-simple', 'role':'developer', 'workspace':str(self.root),
                      'launch_digest':resolved['launch_digest'], 'agent':resolved['agent'], 'model':resolved['model']}
            labels.update(changed)
            with self.subTest(changed=changed), mock.patch.dict('os.environ', {'HC_TERMINAL_ID':'t8'}), \
                 mock.patch.object(launcher, 'core_terminal', return_value={'labels': labels}), \
                 mock.patch('shutil.which', return_value='/bin/codex'), mock.patch('os.execvp') as execute:
                self.assertEqual(self.call('launch', '--role', 'developer')[0], 2)
                execute.assert_not_called()

    def test_labelled_worker_executes_correct_role(self):
        resolved = launcher.effective_role('researcher', self.root, self.config)
        labels = {'flow':'herdr-simple', 'role':'researcher', 'workspace':str(self.root),
                  'launch_digest':resolved['launch_digest'], 'agent':'codex', 'model':resolved['model']}
        with mock.patch.dict('os.environ', {'HC_TERMINAL_ID':'t8'}), \
             mock.patch.object(launcher, 'core_terminal', return_value={'labels':labels}), \
             mock.patch('shutil.which', return_value='/bin/codex'), mock.patch('os.execvp', side_effect=SystemExit(99)) as execute:
            with self.assertRaises(SystemExit):
                self.call('launch', '--role', 'reviewer')
        self.assertEqual(execute.call_args.args[1], resolved['argv'])

    def test_native_exec_integration_uses_a_fake_cli_and_never_shell_expands_model(self):
        import subprocess
        # This process replaces the launcher with a local fake CLI, not a real agent request.
        payload = 'import json,os,sys; print(json.dumps({"args":sys.argv[1:],"role":os.environ.get("OPCFLOW_AGENT_ROLE")}))'
        model = 'literal-$(touch never)-`id`'
        self.config.write_text('schema_version=3\n[defaults]\nagent="fake"\n[agents.fake]\ncommand='+json.dumps([sys.executable, '-c', payload])+ '\nmodel_args=["--model"]\nbypass_args=["--bypass"]\nmodel='+json.dumps(model))
        result = subprocess.run([sys.executable, str(Path(launcher.__file__)), 'launch', '--role', 'tester',
                                 '--workspace', str(self.root), '--global-config', str(self.config)],
                                env={'PATH': launcher.os.defpath}, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {'args':['--model',model,'--bypass'], 'role':'tester'})
        self.assertFalse((self.root/'never').exists())

    def test_old_commands_are_not_exposed(self):
        with mock.patch('sys.stderr', io.StringIO()):
            for command in ('set','next','apply','task','notify','collect','pool-control','policy-set'):
                with self.subTest(command=command), self.assertRaises(SystemExit):
                    launcher.main([command])
