from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import agent_launcher as policy


BASE = '''schema_version = 3
[defaults]
agent = "codex"
[agents.codex]
command = ["codex"]
model = "codex-default"
model_args = ["--model"]
bypass_args = ["--bypass"]
[agents.claude]
command = ["claude"]
model = "claude-default"
model_args = ["--model"]
bypass_args = ["--permission-mode", "bypassPermissions"]
[agents.custom]
command = ["custom"]
[roles.developer]
agent = "codex"
model = "codex-role"
skills = ["research"]
'''


class RuntimePolicyTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.global_path = self.root / 'global.toml'
        self.global_path.write_text(BASE)
        self.workspace = self.root / 'source'
        self.workspace.mkdir()

    def resolve(self, role='developer', project=None):
        if project is not None:
            path = self.workspace / '.herdr/agents_role.toml'
            path.parent.mkdir(exist_ok=True)
            path.write_text(project)
        return policy.resolve_role(policy.load_config(self.workspace, self.global_path), role)

    def test_same_agent_partial_override_inherits_role_model(self):
        result = self.resolve(project='schema_version=3\n[roles.developer]\nskills=[]\n')
        self.assertEqual((result['agent'], result['model'], result['skills']), ('codex', 'codex-role', []))

    def test_changed_agent_does_not_inherit_old_role_model(self):
        result = self.resolve(project='schema_version=3\n[roles.developer]\nagent="claude"\n')
        self.assertEqual((result['agent'], result['model']), ('claude', 'claude-default'))
        self.assertEqual(result['argv'], ['claude', '--model', 'claude-default', '--permission-mode', 'bypassPermissions'])

    def test_changed_agent_with_explicit_model_and_native_default(self):
        for model, expected in (('sonnet', 'sonnet'), ('', None)):
            with self.subTest(model=model):
                result = self.resolve(project=f'schema_version=3\n[roles.developer]\nagent="claude"\nmodel="{model}"\n')
                self.assertEqual(result['model'], expected)
                self.assertEqual('--model' in result['argv'], bool(expected))

    def test_default_role_and_agent_model(self):
        self.assertEqual(self.resolve('tester')['model'], 'codex-default')

    def test_skill_changes_reuse_cli_but_model_changes_change_launch_digest(self):
        first = self.resolve()
        skills = self.resolve(project='schema_version=3\n[roles.developer]\nskills=[]\n')
        model = self.resolve(project='schema_version=3\n[roles.developer]\nmodel="new"\n')
        self.assertEqual(first['launch_digest'], skills['launch_digest'])
        self.assertNotEqual(first['launch_digest'], model['launch_digest'])

    def test_profile_without_bypass_does_not_claim_bypass(self):
        result = self.resolve(project='schema_version=3\n[roles.developer]\nagent="custom"\n')
        self.assertEqual(result['argv'], ['custom'])
        self.assertFalse(result['bypass_requested'])

    def test_global_permission_default_preserves_cli_default(self):
        self.global_path.write_text(BASE.replace('agent = "codex"', 'agent = "codex"\npermission_mode="default"', 1))
        self.assertEqual(self.resolve()['argv'], ['codex', '--model', 'codex-role'])

    def test_project_machine_fields_are_rejected(self):
        for content in ('[agents.claude]\ncommand=["evil"]', '[defaults]\npermission_mode="bypass_permissions"',
                        '[roles.developer]\ncommand=["evil"]', '[roles.developer]\nprovider="secret"'):
            with self.subTest(content=content), self.assertRaises(policy.PolicyError):
                self.resolve(project='schema_version=3\n'+content)

    def test_unknown_role_agent_and_bad_skills_are_rejected(self):
        for content in ('[roles.reseacher]\nagent="codex"', '[roles.tester]\nagent="missing"',
                        '[roles.tester]\nskills=["../secret"]'):
            with self.subTest(content=content), self.assertRaises(policy.PolicyError):
                self.resolve(project='schema_version=3\n'+content)

    def test_legacy_and_malformed_configs_fail(self):
        for content in ('schema_version=2', 'schema_version=true', 'bad = ['):
            self.global_path.write_text(content)
            with self.subTest(content=content), self.assertRaises(policy.PolicyError):
                self.resolve()

    def test_missing_explicit_file_is_error(self):
        with self.assertRaises(policy.PolicyError):
            policy.load_config(self.workspace, self.root / 'missing')

    def test_canonical_workspace_uses_source_project(self):
        alias = self.root / 'alias'
        alias.symlink_to(self.workspace, target_is_directory=True)
        self.resolve(project='schema_version=3\n[roles.developer]\nmodel="source-model"\n')
        result = policy.resolve_role(policy.load_config(alias, self.global_path), 'developer')
        self.assertEqual((result['workspace'], result['model']), (str(self.workspace.resolve()), 'source-model'))

    def test_repo_defaults_and_legacy_migration_detection(self):
        with mock.patch.dict('os.environ', {'XDG_CONFIG_HOME': str(self.root)}, clear=True):
            config = policy.load_config(self.workspace)
            # Without a machine file the repository example is the source. Its
            # checked-in models may be pinned or omitted, so the expected model
            # comes from the example itself; pinned and native resolution are
            # covered by the dedicated fixtures above.
            self.assertEqual(config['global_source'], str(policy.EXAMPLE))
            example = policy._read(policy.EXAMPLE)
            expected = {'coordinator':'codex', 'researcher':'codex', 'scope':'codex',
                        'developer':'claude', 'reviewer':'claude', 'document':'traex', 'tester':'traex'}
            for role, agent in expected.items():
                result = policy.resolve_role(config, role)
                declared = example.get('roles', {}).get(role, {})
                model = declared.get('model', example['agents'][agent].get('model')) or None
                self.assertEqual((result['agent'], result['model']), (agent, model))
            old = self.root / 'opcflow/agent-model-policy.toml'
            old.parent.mkdir()
            old.write_text('old')
            with self.assertRaisesRegex(policy.PolicyError, 'migrate'):
                policy.load_config(self.workspace)

    def test_repo_codex_profile_isolates_each_interactive_launch_from_shared_daemon(self):
        with mock.patch.dict('os.environ', {'XDG_CONFIG_HOME': str(self.root)}, clear=True):
            config = policy.load_config(self.workspace)
        self.assertEqual(config['global_source'], str(policy.EXAMPLE))
        example = policy._read(policy.EXAMPLE)
        for role in ('coordinator', 'researcher', 'scope'):
            with self.subTest(role=role):
                result = policy.resolve_role(config, role)
                argv = result['argv']
                self.assertEqual(result['agent'], 'codex')
                # One standalone launch option, ahead of every other argument.
                self.assertEqual(argv.count('--no-daemon'), 1)
                self.assertEqual(argv[:3], ['codex', '--no-daemon', '--no-alt-screen'])
                # Model and permission arguments keep their meaning.
                model = example['roles'].get(role, {}).get('model')
                self.assertEqual(result['model'], model)
                self.assertEqual(argv.count('--model'), 1 if model else 0)
                if model:
                    self.assertEqual(argv[argv.index('--model') + 1], model)
                self.assertEqual(argv.count('--dangerously-bypass-approvals-and-sandbox'), 1)
                self.assertTrue(result['bypass_requested'])
        # Other CLIs in the same file are untouched.
        self.assertEqual(example['agents']['claude']['command'], ['claude'])
        self.assertEqual(example['agents']['traex']['command'], ['traex', '--no-daemon'])
        self.assertEqual(policy.resolve_role(config, 'developer')['argv'][:1], ['claude'])

    def test_read_is_side_effect_free(self):
        before = self.global_path.read_bytes()
        with mock.patch('subprocess.run', side_effect=AssertionError('must not spawn')):
            self.resolve()
        self.assertEqual(before, self.global_path.read_bytes())
