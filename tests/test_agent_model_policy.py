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

    def test_label_role_and_workspace_must_agree_with_command_role(self):
        source = self.root / 'source'; source.mkdir()
        (source / '.herdr').mkdir()
        (source / '.herdr/agents_role.toml').write_text('schema_version=3\n[roles.researcher]\nmodel="source-only"')
        labels = {'flow':'herdr-simple','role':'researcher','workspace':str(source)}
        # Agreement keeps the labelled workspace and its project configuration.
        result = launcher.effective_role('researcher', self.root, self.config, {'labels': labels})
        self.assertEqual((result['role'], result['workspace'], result['model']), ('researcher', str(source.resolve()), 'source-only'))
        # A label never silently selects a role different from the command that was run.
        for command_role in ('reviewer', 'developer', 'coordinator'):
            with self.subTest(command_role=command_role), self.assertRaisesRegex(launcher.PolicyError, 'differs from Simple Flow label role|not a Simple Flow worker'):
                launcher.effective_role(command_role, self.root, self.config, {'labels': labels})

    def test_worker_labels_must_name_a_worker_role(self):
        for labels in ({'flow':'herdr-simple','workspace':str(self.root)},
                       {'flow':'herdr-simple','role':'coordinator','workspace':str(self.root)}):
            with self.subTest(labels=labels), self.assertRaises(launcher.PolicyError):
                launcher.effective_role('developer', self.root, self.config, {'labels': labels})

    def test_known_core_template_must_agree_with_command_role(self):
        for template, role in (('developer','developer'), ('dev','developer'), ('review','reviewer'), ('reviewer','reviewer'), ('test','tester')):
            with self.subTest(template=template):
                # A canonical worker template is started by a Coordinator; a legacy
                # name only inspects a pre-migration terminal.
                terminal = {'template': template}
                if template in launcher.WORKER_TEMPLATES:
                    terminal.update(parent='t9', labels={'flow':'herdr-simple','role':role,'workspace':str(self.root)})
                self.assertEqual(launcher.effective_role(role, self.root, self.config, terminal)['role'], role)
                with self.assertRaisesRegex(launcher.PolicyError, 'differs from'):
                    launcher.effective_role('tester' if role != 'tester' else 'document', self.root, self.config, terminal)
        # A worker launched through the Coordinator template is rejected, with or without worker labels.
        for terminal in ({'template':'coordinator'}, {'template':'coordinator','parent':None},
                         {'template':'coordinator','labels':{'flow':'herdr-simple','role':'developer','workspace':str(self.root)}}):
            with self.subTest(terminal=terminal), self.assertRaises(launcher.PolicyError):
                launcher.effective_role('developer', self.root, self.config, terminal)

    def test_worker_template_requires_a_coordinator_parent_and_worker_labels(self):
        resolved = launcher.effective_role('developer', self.root, self.config)
        labels = {'flow':'herdr-simple', 'role':'developer', 'workspace':str(self.root),
                  'launch_digest':resolved['launch_digest'], 'agent':'codex', 'model':resolved['model']}
        started = {'template':'developer', 'parent':'t9', 'labels':labels}
        self.assertEqual(launcher.effective_role('developer', self.root, self.config, started)['role'], 'developer')
        for terminal in ({'template':'developer', 'labels':labels},            # no parent
                         {'template':'developer', 'parent':'t9'},             # no labels
                         {'template':'developer'},                            # neither
                         {'template':'developer', 'parent':'t9', 'labels':{'flow':'other', 'role':'developer', 'workspace':str(self.root)}}):
            with self.subTest(terminal=terminal), self.assertRaisesRegex(launcher.PolicyError, 'requires a Coordinator parent|requires Simple Flow worker labels'):
                launcher.effective_role('developer', self.root, self.config, terminal)
        # An orphaned worker-template launch never reaches the CLI.
        with mock.patch.dict('os.environ', {'HC_TERMINAL_ID':'t8'}), \
             mock.patch.object(launcher, 'core_terminal', return_value={'template':'developer', 'parent':None, 'labels':labels}), \
             mock.patch('shutil.which', return_value='/bin/codex'), mock.patch('os.execvp') as execute:
            self.assertEqual(self.call('launch', '--role', 'developer')[0], 2)
        execute.assert_not_called()
        # Direct launches without a template, with a custom template, or with a
        # legacy template name keep their previous behavior.
        for terminal in (None, {'parent':None}, {'template':'my-custom-template', 'parent':None}, {'template':'dev', 'parent':None}):
            with self.subTest(terminal=terminal):
                self.assertEqual(launcher.effective_role('developer', self.root, self.config, terminal)['role'], 'developer')

    def test_unknown_or_missing_core_template_is_not_guessed(self):
        for terminal in (None, {}, {'template':None}, {'template':'my-custom-template'}, {'template':['developer']}):
            with self.subTest(terminal=terminal):
                self.assertEqual(launcher.effective_role('developer', self.root, self.config, terminal)['role'], 'developer')

    def test_no_parent_coordinator_template_uses_coordinator_configuration(self):
        resolved = launcher.resolve_role(launcher.load_config(self.root, self.config), 'coordinator')
        for terminal in ({'template':'coordinator', 'parent':None}, {'template':'coordinator'}, {'template':None, 'parent':None}):
            with self.subTest(terminal=terminal):
                result = launcher.effective_role('coordinator', self.root, self.config, terminal)
                self.assertEqual((result['role'], result['launch_digest']), ('coordinator', resolved['launch_digest']))
        with mock.patch.dict('os.environ', {'HC_TERMINAL_ID':'t1'}), \
             mock.patch.object(launcher, 'core_terminal', return_value={'template':'coordinator', 'parent':None}), \
             mock.patch('shutil.which', return_value='/bin/codex'), mock.patch('os.execvp', side_effect=SystemExit(99)) as execute:
            with self.assertRaises(SystemExit):
                self.call('launch', '--role', 'coordinator')
            self.assertEqual(execute.call_args.args[1], resolved['argv'])
            self.assertEqual(launcher.os.environ['OPCFLOW_AGENT_ROLE'], 'coordinator')

    def test_nested_coordinator_template_is_rejected(self):
        with self.assertRaisesRegex(launcher.PolicyError, 'nested Coordinator'):
            launcher.effective_role('coordinator', self.root, self.config, {'template':'coordinator', 'parent':'t9'})
        with mock.patch.dict('os.environ', {'HC_TERMINAL_ID':'t1'}), \
             mock.patch.object(launcher, 'core_terminal', return_value={'template':'coordinator', 'parent':'t9'}), \
             mock.patch('shutil.which', return_value='/bin/codex'), mock.patch('os.execvp') as execute:
            self.assertEqual(self.call('launch', '--role', 'coordinator')[0], 2)
        execute.assert_not_called()

    def test_direct_coordinator_launch_without_template_metadata_is_preserved(self):
        # A user running the launcher directly keeps working, even inside a nested terminal.
        for terminal in (None, {'parent':'t9'}, {'template':None, 'parent':None}):
            with self.subTest(terminal=terminal):
                self.assertEqual(launcher.effective_role('coordinator', self.root, self.config, terminal)['role'], 'coordinator')

    def test_ambient_role_marker_never_selects_promotes_or_demotes_a_role(self):
        labels = {'flow': 'herdr-simple', 'role': 'developer', 'workspace': str(self.root)}
        verified = {'template': 'developer', 'parent': 't9', 'labels': labels}
        for ambient in ('scope', 'developer', 'coordinator', ''):
            with self.subTest(ambient=ambient), mock.patch.dict('os.environ', {'OPCFLOW_AGENT_ROLE': ambient}):
                # Verified Core metadata and the command role agree: the role is theirs.
                self.assertEqual(launcher.effective_role('developer', self.root, self.config, verified)['role'], 'developer')
                # The marker cannot replace missing Core evidence for a worker template.
                for terminal in ({'template': 'developer', 'parent': 't9'}, {'template': 'developer'}):
                    with self.subTest(terminal=terminal), self.assertRaisesRegex(
                            launcher.PolicyError, 'requires Simple Flow worker labels|requires a Coordinator parent'):
                        launcher.effective_role('developer', self.root, self.config, terminal)
                # Without Core context the command role stands; the marker selects nothing.
                self.assertEqual(launcher.effective_role('developer', self.root, self.config, None)['role'], 'developer')
                # The marker cannot override a disagreeing label or command role.
                with self.assertRaisesRegex(launcher.PolicyError, 'differs from Simple Flow label role'):
                    launcher.effective_role('scope', self.root, self.config, verified)
                with self.assertRaisesRegex(launcher.PolicyError, 'not a Simple Flow worker'):
                    launcher.effective_role('coordinator', self.root, self.config, verified)
                # An ordinary session stays a Coordinator whatever the marker says.
                for terminal in (None, {'parent': None}, {'template': None, 'parent': None},
                                 {'template': 'coordinator', 'parent': None}):
                    with self.subTest(coordinator=terminal):
                        self.assertEqual(launcher.effective_role('coordinator', self.root, self.config, terminal)['role'],
                                         'coordinator')
                with self.assertRaisesRegex(launcher.PolicyError, 'not a Simple Flow worker'):
                    launcher.effective_role('coordinator', self.root, self.config, verified)

    def test_ambient_role_marker_is_replaced_by_the_verified_launch_role(self):
        resolved = launcher.effective_role('developer', self.root, self.config)
        labels = {'flow': 'herdr-simple', 'role': 'developer', 'workspace': str(self.root),
                  'launch_digest': resolved['launch_digest'], 'agent': resolved['agent'], 'model': resolved['model']}
        with mock.patch.dict('os.environ', {'HC_TERMINAL_ID': 't8', 'OPCFLOW_AGENT_ROLE': 'scope'}), \
             mock.patch.object(launcher, 'core_terminal', return_value={
                 'labels': labels, 'template': 'developer', 'parent': 't9'}), \
             mock.patch('shutil.which', return_value='/bin/codex'), mock.patch('os.execvp') as execute:
            self.assertEqual(self.call('launch', '--role', 'developer')[0], 0)
            execute.assert_called_once_with('codex', resolved['argv'])
            # The stale marker is replaced by the verified launch role before exec.
            self.assertEqual(launcher.os.environ['OPCFLOW_AGENT_ROLE'], 'developer')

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

    def test_labelled_worker_executes_its_own_role(self):
        resolved = launcher.effective_role('developer', self.root, self.config)
        labels = {'flow':'herdr-simple', 'role':'developer', 'workspace':str(self.root),
                  'launch_digest':resolved['launch_digest'], 'agent':'codex', 'model':resolved['model']}
        for template in (None, 'developer', 'dev'):
            # A legacy template name is accepted only when its canonical role matches the label.
            with self.subTest(template=template), mock.patch.dict('os.environ', {'HC_TERMINAL_ID':'t8'}), \
                 mock.patch.object(launcher, 'core_terminal', return_value={'labels':labels, 'template':template, 'parent':'t9'}), \
                 mock.patch('shutil.which', return_value='/bin/codex'), mock.patch('os.execvp', side_effect=SystemExit(99)) as execute:
                with self.assertRaises(SystemExit):
                    self.call('launch', '--role', 'developer')
            self.assertEqual(execute.call_args.args[1], resolved['argv'])
        for template, command_role in (('review', 'developer'), ('developer', 'reviewer'), (None, 'reviewer')):
            with self.subTest(template=template, command_role=command_role), \
                 mock.patch.dict('os.environ', {'HC_TERMINAL_ID':'t8'}), \
                 mock.patch.object(launcher, 'core_terminal', return_value={'labels':labels, 'template':template, 'parent':'t9'}), \
                 mock.patch('shutil.which', return_value='/bin/codex'), mock.patch('os.execvp') as execute:
                self.assertEqual(self.call('launch', '--role', command_role)[0], 2)
            execute.assert_not_called()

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

    def test_start_coordinator_invokes_core_template_from_actual_cwd(self):
        # The menu wrapper adds no role, model, label, parent or host of its own.
        folder = str(self.root / 'space with \'quote\' and $dollar')
        with mock.patch('os.getcwd', return_value=folder), \
             mock.patch('os.execvp', side_effect=SystemExit(99)) as execute, \
             mock.patch.object(launcher, 'load_config', side_effect=AssertionError('must not load config')), \
             mock.patch.object(launcher, 'effective_role', side_effect=AssertionError('must not resolve a role')), \
             mock.patch.object(launcher, 'core_terminal', side_effect=AssertionError('must not query Core')), \
             mock.patch.object(launcher, 'validate_executable', side_effect=AssertionError('must not look up executables')), \
             mock.patch('shutil.which', side_effect=AssertionError('must not look up executables')), \
             mock.patch('subprocess.run', side_effect=AssertionError('must not spawn')):
            with self.assertRaises(SystemExit):
                launcher.main(['start-coordinator'])
        execute.assert_called_once_with('hc', ['hc', 'run', '--bg', '--no-parent', '--cwd', folder,
                                               'coordinator', 'Ready. Wait for the user\'s first instruction.'])

    def test_start_coordinator_takes_no_options(self):
        for extra in (['--role', 'coordinator'], ['--workspace', '/tmp'], ['--model', 'x'], ['extra']):
            with self.subTest(extra=extra), mock.patch('os.execvp') as execute, \
                 mock.patch('sys.stderr', io.StringIO()):
                with self.assertRaises(SystemExit):
                    launcher.main(['start-coordinator', *extra])
            execute.assert_not_called()

    def test_start_coordinator_reports_startup_failures_as_structured_errors(self):
        # A missing `hc` and a working directory that no longer exists are both
        # OSError: report them like every other launcher failure, with exit 2.
        error = FileNotFoundError(2, 'No such file or directory')
        for source in ('execvp', 'getcwd'):
            folder = mock.patch('os.getcwd', return_value=str(self.root))
            failing = mock.patch('os.execvp' if source == 'execvp' else 'os.getcwd', side_effect=error)
            out, err = io.StringIO(), io.StringIO()
            # The subcommand takes no options, so it cannot go through `call`.
            with folder, failing, self.subTest(source=source), \
                 mock.patch('sys.stdout', out), mock.patch('sys.stderr', err):
                code = launcher.main(['start-coordinator'])
            self.assertEqual(code, 2)
            self.assertEqual(out.getvalue(), '')
            self.assertEqual(json.loads(err.getvalue()), {'error': str(error)})

    def test_old_commands_are_not_exposed(self):
        with mock.patch('sys.stderr', io.StringIO()):
            for command in ('set','next','apply','task','notify','collect','pool-control','policy-set'):
                with self.subTest(command=command), self.assertRaises(SystemExit):
                    launcher.main([command])
