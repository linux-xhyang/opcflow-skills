from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]


class WheelInstallationTest(unittest.TestCase):
    def test_locked_wheel_installs_offline_on_supported_python_versions(self) -> None:
        uv = shutil.which("uv")
        self.assertIsNotNone(uv, "uv is required for the packaging acceptance test")
        cache_result = subprocess.run(
            [uv, "cache", "dir"],
            capture_output=True,
            check=False,
            text=True,
        )
        self.assertEqual(cache_result.returncode, 0, cache_result.stderr)
        uv_cache = cache_result.stdout.strip()

        interpreters = {
            "3.11": shutil.which("python3.11"),
            "3.12": shutil.which("python3.12"),
        }
        self.assertNotIn(None, interpreters.values())

        with tempfile.TemporaryDirectory() as directory:
            isolated_root = Path(directory)
            project = isolated_root / "project"
            project.mkdir()
            for filename in (
                "pyproject.toml",
                "uv.lock",
                "README.md",
                "acceptance-manifest.json",
            ):
                shutil.copy2(REPO_ROOT / filename, project / filename)
            shutil.copy2(REPO_ROOT / "deploy-herdr.sh", project / "deploy-herdr.sh")
            shutil.copytree(REPO_ROOT / "src", project / "src")
            shutil.copytree(REPO_ROOT / "tests", project / "tests")
            shutil.copytree(REPO_ROOT / "config", project / "config")
            shutil.copytree(
                REPO_ROOT / "docs" / "herdr-flow",
                project / "docs" / "herdr-flow",
            )

            env = os.environ.copy()
            env.pop("PYTHONHOME", None)
            env.pop("PYTHONPATH", None)
            env.update(
                {
                    "HOME": str(isolated_root / "home"),
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "UV_CACHE_DIR": uv_cache,
                    "UV_OFFLINE": "1",
                    "UV_PYTHON_DOWNLOADS": "never",
                    "XDG_CONFIG_HOME": str(isolated_root / "config"),
                    "XDG_DATA_HOME": str(isolated_root / "data"),
                    "XDG_STATE_HOME": str(isolated_root / "state"),
                }
            )

            self._run(
                [uv, "lock", "--check", "--offline"],
                cwd=project,
                env=env,
            )
            distribution = isolated_root / "dist"
            self._run(
                [
                    uv,
                    "build",
                    "--wheel",
                    "--offline",
                    "--out-dir",
                    str(distribution),
                ],
                cwd=project,
                env=env,
            )
            wheels = list(distribution.glob("herdr_flow-*.whl"))
            self.assertEqual(len(wheels), 1)

            for expected_version, interpreter in interpreters.items():
                with self.subTest(python=expected_version):
                    virtualenv = isolated_root / f"venv-{expected_version}"
                    self._run(
                        [
                            uv,
                            "venv",
                            "--python",
                            interpreter,
                            "--no-python-downloads",
                            str(virtualenv),
                        ],
                        cwd=isolated_root,
                        env=env,
                    )
                    python = virtualenv / "bin" / "python"
                    self._run(
                        [
                            uv,
                            "pip",
                            "install",
                            "--python",
                            str(python),
                            "--offline",
                            str(wheels[0]),
                        ],
                        cwd=isolated_root,
                        env=env,
                    )
                    result = self._run(
                        [
                            str(virtualenv / "bin" / "herdr-flow"),
                            "--version",
                            "--json",
                        ],
                        cwd=isolated_root,
                        env=env,
                    )
                    payload = json.loads(result.stdout)
                    self.assertEqual(payload["version"], "0.1.0")
                    self.assertTrue(
                        payload["interpreter"]["version"].startswith(
                            f"{expected_version}."
                        )
                    )
                    dependency = self._run(
                        [
                            str(python),
                            "-c",
                            (
                                "import herdr_flow, json, yaml; "
                                "from herdr_flow.configuration import load_configuration; "
                                "print(json.dumps({"
                                "'yaml': yaml.__version__, "
                                "'module': herdr_flow.__file__}))"
                            ),
                        ],
                        cwd=isolated_root,
                        env=env,
                    )
                    dependency_payload = json.loads(dependency.stdout)
                    self.assertEqual(dependency_payload["yaml"], "6.0.3")
                    self.assertIn(
                        virtualenv.resolve(),
                        Path(dependency_payload["module"]).resolve().parents,
                    )
                    provider = isolated_root / f"traecli-{expected_version}"
                    provider.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                    provider.chmod(0o700)
                    source = isolated_root / f"source-{expected_version}"
                    attempt = isolated_root / f"attempt-{expected_version}"
                    source.mkdir()
                    attempt.mkdir()
                    launch = self._run(
                        [
                            str(python),
                            "-c",
                            (
                                "import json, sys, tomllib; "
                                "from pathlib import Path; "
                                "from herdr_flow.agent_launcher import ("
                                "ProviderLaunchProfile, ProviderLauncher, "
                                "TraeExecutionPolicy); "
                                "provider, source, attempt = ("
                                "Path(value).resolve() for value in sys.argv[1:]); "
                                "profile = ProviderLaunchProfile("
                                "provider='traex', executable=provider, model='fixture', "
                                "launch_profile='embedded', "
                                "permission_profile='analyzer-read-only', "
                                "sandbox='workspace-write', permission_mode='default', "
                                "approval_policy='never', allowed_tools=(), "
                                "disallowed_tools=('Write','Edit','Bash','Agent','Task'), "
                                "credential_environment=(), automatic_eligible=True); "
                                "policy = TraeExecutionPolicy.for_paths("
                                "role='analyzer', working_directory=attempt, "
                                "source_roots=(source,), writable_roots=(attempt,)); "
                                "argv = ProviderLauncher.build_trae_argv("
                                "profile, working_directory=attempt, "
                                "writable_roots=(attempt,), execution_policy=policy); "
                                "overrides = [argv[index + 1] for index, value in "
                                "enumerate(argv[:-1]) if value == '-c' and "
                                "argv[index + 1].startswith("
                                "'mcp_servers.herdr_flow_builtin=')]; "
                                "server = tomllib.loads(overrides[0])"
                                "['mcp_servers']['herdr_flow_builtin']; "
                                "print(json.dumps(server))"
                            ),
                            str(provider),
                            str(source),
                            str(attempt),
                        ],
                        cwd=isolated_root,
                        env=env,
                    )
                    server = json.loads(launch.stdout)
                    self.assertEqual(
                        server["env"],
                        {
                            "HERDR_FLOW_ROLE": "analyzer",
                            "HERDR_FLOW_SOURCE_ROOTS": json.dumps(
                                [str(source.resolve())], separators=(",", ":")
                            ),
                        },
                    )
                    server_environment = {
                        "HOME": env["HOME"],
                        "PATH": env["PATH"],
                        "TRAE_HOME": str(isolated_root / "trae-home"),
                        **server["env"],
                    }
                    initialized = subprocess.run(
                        [server["command"], *server["args"]],
                        cwd=attempt,
                        env=server_environment,
                        input=(
                            '{"jsonrpc":"2.0","id":1,"method":"initialize"}\n'
                        ),
                        capture_output=True,
                        check=False,
                        text=True,
                    )
                    self.assertEqual(
                        initialized.returncode,
                        0,
                        "installed built-in MCP failed to start in the minimal "
                        f"Provider environment:\n{initialized.stderr}",
                    )
                    initialized_payload = json.loads(initialized.stdout)
                    self.assertEqual(
                        initialized_payload["result"]["serverInfo"],
                        {
                            "name": "herdr-flow",
                            "version": "herdr-flow.provider-tools@1",
                        },
                    )
                    self._run(
                        [
                            str(python),
                            "-m",
                            "unittest",
                            "tests.test_cli_version",
                            "tests.test_deterministic_primitives",
                            "tests.test_configuration",
                            "tests.test_configuration_doctor",
                            "tests.test_portable_configuration",
                            "tests.test_run_store",
                            "tests.test_run_store_records",
                            "tests.test_run_store_inspection",
                            "tests.test_run_store_faults",
                            "tests.test_control",
                            "tests.test_herdr_connection",
                            "tests.test_herdr_adapter",
                            "tests.test_herdr_fake_core",
                            "tests.test_herdr_live_core",
                            "tests.test_workspace",
                            "tests.test_workspace_set",
                            "tests.test_provider_launcher",
                            "tests.test_providers",
                            "tests.test_workflow",
                            "tests.test_artifacts",
                            "tests.test_gates",
                            "tests.test_stage_executor",
                            "tests.test_bug_loop",
                            "tests.test_shared_contracts",
                            "tests.test_future_workflow_seams",
                            "tests.test_acceptance",
                            "tests.test_deployment.DeploymentPreflightTest",
                            "tests.test_deployment.DeploymentTransactionTest.test_deploy_installs_managed_files_and_switches_current_last",
                            "tests.test_deployment.DeploymentOperabilityTest.test_doctor_is_read_only_and_reports_integrity_without_host_paths",
                            "tests.test_deployment.DeploymentCliTest",
                            "tests.test_deployment.OfflineReleaseBuilderTest",
                            "tests.test_deploy_script",
                        ],
                        cwd=project,
                        env=env,
                    )

    def _run(
        self,
        command: list[str | None],
        *,
        cwd: Path,
        env: dict[str, str],
    ) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            command,
            cwd=cwd,
            env=env,
            capture_output=True,
            check=False,
            text=True,
        )
        self.assertEqual(
            result.returncode,
            0,
            f"command failed: {command!r}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}",
        )
        return result


if __name__ == "__main__":
    unittest.main()
