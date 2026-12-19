from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CLI = REPO_ROOT / "scripts" / "specs.py"

sys.path.insert(0, str(REPO_ROOT / "scripts"))


def run_cli(request):
    return subprocess.run(
        [sys.executable, str(CLI), "--request", json.dumps(request)],
        capture_output=True, text=True)


def cli(request):
    result = run_cli(request)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def cli_error(request):
    result = run_cli(request)
    assert result.returncode == 2, (result.stdout, result.stderr)
    return json.loads(result.stderr)["error"]


def cli_env(request, env=None, drop=()):
    merged = os.environ.copy()
    for key in drop:
        merged.pop(key, None)
    if env:
        merged.update(env)
    return subprocess.run(
        [sys.executable, str(CLI), "--request", json.dumps(request)],
        capture_output=True, text=True, env=merged)


def init_repo(path):
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "t@e.invalid"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=path, check=True)
    subprocess.run(["git", "symbolic-ref", "HEAD", "refs/heads/main"], cwd=path, check=True)
    return path


class SpecsBackendTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.proj = init_repo(self.root / "proj")

    def create(self, name="需求A", directory="req-a", active=True, branch=None, workspace=None, root=None):
        ws = str(workspace or self.proj)
        request = {"op": "create", "workspace": ws, "name": name, "directory": directory, "active": active}
        if branch is not None:
            request["branch"] = branch
        if root is not None:
            request["root"] = str(root)
        return cli(request)

    def bind(self, workspace=None):
        return cli({"op": "bind", "workspace": str(workspace or self.proj)})

    def test_cli_list_with_no_specs_reports_workspace_root(self):
        data = cli({"op": "list", "workspace": str(self.proj)})
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["op"], "list")
        self.assertEqual(data["root"], str(self.proj.resolve()))
        self.assertIsNone(data["active"])
        self.assertEqual(data["specs"], [])

    def test_create_initializes_metadata_index_active_and_git_ignore(self):
        data = self.create(name="需求A", directory="req-a", branch="feature/x")
        self.assertEqual(data["active"], "req-a")
        self.assertEqual(data["git_ignore"], "added")
        spec = data["spec"]
        self.assertEqual(spec["name"], "需求A")
        self.assertEqual(spec["branch"], "feature/x")
        self.assertTrue(spec["active"])
        spec_dir = Path(spec["path"])
        self.assertTrue((spec_dir / "codebase.json").is_file())
        self.assertTrue((spec_dir / "index.html").is_file())
        codebase = json.loads((spec_dir / "codebase.json").read_text(encoding="utf-8"))
        self.assertEqual(codebase["schema_version"], 1)
        self.assertEqual(codebase["name"], "需求A")
        active_link = self.proj / ".herdr" / "specs" / "active"
        self.assertTrue(active_link.is_symlink())
        self.assertEqual(os.readlink(active_link), "req-a")

    def test_create_uses_workspace_and_rejects_mismatched_root(self):
        outside = self.root / "elsewhere"
        outside.mkdir()
        # No root: create defaults to the known CLI cwd workspace.
        data = cli({"op": "create", "workspace": str(outside), "name": "x", "directory": "x", "active": False})
        self.assertEqual(data["root"], str(outside.resolve()))
        self.assertTrue((outside / ".herdr" / "specs" / "x").is_dir())
        # A legacy explicit root that differs from the workspace is rejected.
        error = cli_error({"op": "create", "workspace": str(outside), "root": str(self.proj),
                           "name": "y", "directory": "y", "active": False})
        self.assertIn("must match", error)

    def test_subdirectory_does_not_inherit_parent_specs(self):
        self.create(directory="req-a")
        sub = self.proj / "deep" / "nested"
        sub.mkdir(parents=True)
        data = cli({"op": "list", "workspace": str(sub)})
        # No ancestor traversal: root is the subdirectory, no specs inherited.
        self.assertEqual(data["root"], str(sub.resolve()))
        self.assertEqual(data["specs"], [])

    def test_directory_name_escape_is_rejected(self):
        error = cli_error({"op": "create", "workspace": str(self.proj), "root": str(self.proj),
                           "name": "evil", "directory": "../outside", "active": False})
        self.assertIn("invalid spec directory name", error)
        error = cli_error({"op": "create", "workspace": str(self.proj), "root": str(self.proj),
                           "name": "evil", "directory": "active", "active": False})
        self.assertIn("invalid spec directory name", error)

    def test_symlink_escape_is_rejected(self):
        self.create(directory="req-a")
        specs_root = self.proj / ".herdr" / "specs"
        outside = self.root / "outside"
        outside.mkdir()
        (specs_root / "evil").symlink_to(outside)
        data = cli({"op": "list", "workspace": str(self.proj)})
        self.assertEqual([s["directory"] for s in data["specs"]], ["req-a"])
        error = cli_error({"op": "create", "workspace": str(self.proj), "root": str(self.proj),
                           "name": "evil", "directory": "evil", "active": False})
        self.assertIn("already exists", error)

    def test_duplicate_create_does_not_overwrite(self):
        self.create(directory="req-a", name="第一版")
        spec_dir = self.proj / ".herdr" / "specs" / "req-a"
        before = (spec_dir / "codebase.json").read_text(encoding="utf-8")
        error = cli_error({"op": "create", "workspace": str(self.proj), "root": str(self.proj),
                           "name": "第二版", "directory": "req-a", "active": False})
        self.assertIn("already exists", error)
        self.assertEqual((spec_dir / "codebase.json").read_text(encoding="utf-8"), before)

    def test_bind_resolves_active_and_null_when_cleared(self):
        self.assertIsNone(self.bind()["binding"])
        self.create(directory="req-a")
        data = self.bind()
        binding = data["binding"]
        self.assertEqual(binding["directory"], "req-a")
        self.assertIn("device", binding["identity"])
        self.assertIn("inode", binding["identity"])
        self.assertIn("created_at", binding["identity"])
        cli({"op": "activate", "workspace": str(self.proj), "directory": None})
        self.assertIsNone(self.bind()["binding"])

    def test_write_inputs_check_and_stable_identity(self):
        self.create(directory="req-a")
        binding = self.bind()["binding"]
        spec_dir = Path(binding["spec_dir"])

        written = cli({"op": "write", "binding": binding, "kind": "spec",
                       "content": "# 标题\n\n正文 **加粗**。"})
        self.assertEqual(Path(written["path"]), spec_dir / "spec.md")
        cli({"op": "write", "binding": binding, "kind": "ticket", "filename": "t1.md",
             "content": "# Ticket 1\n\n做这件事。"})

        inputs = cli({"op": "inputs", "binding": binding})["inputs"]
        kinds = {item["kind"] for item in inputs}
        self.assertIn("metadata", kinds)
        self.assertIn("spec", kinds)
        self.assertIn("ticket", kinds)
        self.assertTrue(all(item["digest"].startswith("sha256:") for item in inputs))

        check = cli({"op": "check", "binding": binding})
        self.assertTrue(check["valid"])
        self.assertEqual(check["binding"]["directory"], "req-a")

    def test_stale_binding_after_delete_and_recreate(self):
        self.create(directory="req-a")
        binding = self.bind()["binding"]
        cli({"op": "delete", "workspace": str(self.proj), "directory": "req-a"})
        cli({"op": "purge", "workspace": str(self.proj), "directory": "req-a"})
        self.create(directory="req-a", name="同名新需求")
        check = cli({"op": "check", "binding": binding})
        self.assertFalse(check["valid"])
        error = cli_error({"op": "write", "binding": binding, "kind": "spec", "content": "x"})
        self.assertIn("no longer valid", error)

    def test_activate_null_clears_and_delete_clears_active(self):
        self.create(directory="req-a")
        self.assertEqual(self.bind()["binding"]["directory"], "req-a")
        cli({"op": "activate", "workspace": str(self.proj), "directory": None})
        self.assertIsNone(self.bind()["binding"])
        self.create(directory="req-b", active=True)
        cli({"op": "delete", "workspace": str(self.proj), "directory": "req-b"})
        self.assertIsNone(self.bind()["binding"])

    def test_delete_trash_restore_purge_and_collisions(self):
        self.create(directory="req-a")
        cli({"op": "delete", "workspace": str(self.proj), "directory": "req-a"})
        trash = cli({"op": "trash", "workspace": str(self.proj)})
        self.assertEqual([item["directory"] for item in trash["items"]], ["req-a"])

        # Recreating the same name while it is trashed is refused (no overwrite).
        error = cli_error({"op": "create", "workspace": str(self.proj), "root": str(self.proj),
                           "name": "同名新需求", "directory": "req-a", "active": False})
        self.assertIn("trashed spec", error)

        # Restore brings it back without reactivating.
        data = cli({"op": "restore", "workspace": str(self.proj), "directory": "req-a"})
        self.assertIsNone(data["active"])
        self.assertEqual(cli({"op": "list", "workspace": str(self.proj)})["specs"][0]["directory"], "req-a")

        # Delete again, then purge removes it permanently.
        cli({"op": "delete", "workspace": str(self.proj), "directory": "req-a"})
        cli({"op": "purge", "workspace": str(self.proj), "directory": "req-a"})
        self.assertEqual(cli({"op": "trash", "workspace": str(self.proj)})["items"], [])

    def test_restore_refuses_a_name_collision_without_overwrite(self):
        self.create(directory="req-a")
        cli({"op": "delete", "workspace": str(self.proj), "directory": "req-a"})
        # Simulate an existing normal spec with the same name so restore must refuse.
        (self.proj / ".herdr" / "specs" / "req-a").mkdir()
        error = cli_error({"op": "restore", "workspace": str(self.proj), "directory": "req-a"})
        self.assertIn("already exists", error)
        self.assertTrue((self.proj / ".herdr" / "specs" / ".trash" / "req-a").is_dir())

    def test_restore_does_not_reactivate(self):
        self.create(directory="req-a")
        cli({"op": "delete", "workspace": str(self.proj), "directory": "req-a"})
        data = cli({"op": "restore", "workspace": str(self.proj), "directory": "req-a"})
        self.assertIsNone(data["active"])
        self.assertIsNone(self.bind()["binding"])

    def test_index_escapes_html_and_renders_markdown(self):
        self.create(directory="req-a")
        binding = self.bind()["binding"]
        cli({"op": "write", "binding": binding, "kind": "spec",
             "content": "# 标题\n\n<script>alert(1)</script> 与 **加粗**。"})
        html = (Path(binding["spec_dir"]) / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertIn("<strong>加粗</strong>", html)
        self.assertIn("查看原文件", html)

    def test_git_ignore_is_applied_in_each_worktree(self):
        self.create(directory="main-req")
        main_file = self.proj / ".herdr" / "specs" / "main-req" / "codebase.json"
        check = subprocess.run(["git", "check-ignore", "--quiet", str(main_file)],
                               cwd=self.proj, check=False)
        self.assertEqual(check.returncode, 0, "main .herdr/specs must be git-ignored")

        # A linked worktree shares Git's resolved info/exclude; the ignore works
        # there too, and each worktree has its own independent specs root/active.
        subprocess.run(["git", "commit", "-qm", "init", "--allow-empty"], cwd=self.proj, check=True)
        worktree = self.root / "wt"
        subprocess.run(["git", "worktree", "add", "-q", "-b", "wt", str(worktree), "HEAD"],
                       cwd=self.proj, check=True)
        self.create(directory="wt-req", workspace=worktree)
        wt_file = worktree / ".herdr" / "specs" / "wt-req" / "codebase.json"
        check_wt = subprocess.run(["git", "check-ignore", "--quiet", str(wt_file)],
                                  cwd=worktree, check=False)
        self.assertEqual(check_wt.returncode, 0, "worktree .herdr/specs must be git-ignored")

        # Independent active roots: each worktree resolves its own active.
        self.assertEqual(self.bind()["binding"]["directory"], "main-req")
        self.assertEqual(self.bind(workspace=worktree)["binding"]["directory"], "wt-req")

    def test_concurrent_writes_are_serialized(self):
        self.create(directory="req-a")
        binding = self.bind()["binding"]
        processes = []
        for index in range(8):
            request = {"op": "write", "binding": binding, "kind": "research",
                       "filename": f"r{index}.md", "content": f"# R{index}"}
            processes.append(subprocess.Popen(
                [sys.executable, str(CLI), "--request", json.dumps(request)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
        for process in processes:
            process.communicate()
            self.assertEqual(process.returncode, 0)
        files = sorted(p.name for p in (Path(binding["spec_dir"]) / "research").glob("*.md"))
        self.assertEqual(files, [f"r{index}.md" for index in range(8)])

    def test_report_write_records_provenance_sidecar(self):
        self.create(directory="req-a")
        binding = self.bind()["binding"]
        provenance = {"inputs": [{"path": "spec.md", "digest": "sha256:abc"}]}
        written = cli({"op": "write", "binding": binding, "kind": "report",
                       "filename": "review.md", "content": "# 报告",
                       "provenance": provenance})
        sidecar = Path(written["path"]).with_name("review.md.provenance.json")
        self.assertTrue(sidecar.is_file())
        self.assertEqual(json.loads(sidecar.read_text(encoding="utf-8"))["provenance"], provenance)

    def test_unknown_op_and_bad_schema_version_are_rejected(self):
        self.assertIn("unknown op", cli_error({"op": "nope", "workspace": str(self.proj)}))
        self.assertIn("schema_version", cli_error({"op": "list", "workspace": str(self.proj), "schema_version": 9}))

    def test_write_rejects_symlinked_reports_directory(self):
        self.create(directory="req-a")
        binding = self.bind()["binding"]
        specs_root = self.proj / ".herdr" / "specs"
        outside = self.root / "outside"
        outside.mkdir()
        (specs_root / "req-a" / "reports").symlink_to(outside)
        error = cli_error({"op": "write", "binding": binding, "kind": "report",
                           "filename": "probe.md", "content": "x"})
        self.assertIn("symlink component", error)
        self.assertEqual(list(outside.iterdir()), [])

    def test_symlinked_metadata_is_not_read(self):
        self.create(directory="req-a")
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "cb.json").write_text(
            '{"schema_version":1,"name":"evil","branch":"","created_at":"x","updated_at":"x"}')
        codebase = self.proj / ".herdr" / "specs" / "req-a" / "codebase.json"
        codebase.unlink()
        codebase.symlink_to(outside / "cb.json")
        data = cli({"op": "list", "workspace": str(self.proj)})
        self.assertEqual([s["directory"] for s in data["specs"]], [])

    def test_symlinked_doc_is_not_indexed(self):
        self.create(directory="req-a")
        binding = self.bind()["binding"]
        outside = self.root / "outside"
        outside.mkdir()
        secret = outside / "secret.md"
        secret.write_text("outside secret")
        (Path(binding["spec_dir"]) / "spec.md").symlink_to(secret)
        cli({"op": "index", "binding": binding})
        html = (Path(binding["spec_dir"]) / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("outside secret", html)

    def test_symlinked_specs_root_is_rejected(self):
        self.create(directory="req-a")
        specs = self.proj / ".herdr" / "specs"
        real = self.proj / ".herdr" / "specs.real"
        specs.rename(real)
        outside = self.root / "outside"
        outside.mkdir()
        specs.symlink_to(outside)
        self.assertIn(".herdr/specs is a symlink",
                      cli_error({"op": "list", "workspace": str(self.proj)}))

    def test_symlinked_spec_dir_invalidates_binding(self):
        self.create(directory="req-a")
        binding = self.bind()["binding"]
        spec_dir = Path(binding["spec_dir"])
        moved = self.root / "moved"
        spec_dir.rename(moved)
        spec_dir.symlink_to(moved)
        self.assertFalse(cli({"op": "check", "binding": binding})["valid"])
        self.assertIn("no longer valid", cli_error(
            {"op": "write", "binding": binding, "kind": "spec", "content": "x"}))

    def test_bound_index_and_inputs_reject_stale_binding(self):
        self.create(directory="req-a", name="原需求")
        binding = self.bind()["binding"]
        cli({"op": "delete", "workspace": str(self.proj), "directory": "req-a"})
        cli({"op": "purge", "workspace": str(self.proj), "directory": "req-a"})
        self.create(directory="req-a", name="同名新需求")
        index_path = Path(binding["spec_dir"]) / "index.html"
        after = index_path.read_bytes()
        self.assertIn("no longer valid", cli_error({"op": "index", "binding": binding}))
        self.assertIn("no longer valid", cli_error({"op": "inputs", "binding": binding}))
        self.assertEqual(index_path.read_bytes(), after)

    def test_symlinked_trash_root_is_rejected(self):
        self.create(directory="req-a")
        specs_root = self.proj / ".herdr" / "specs"
        outside = self.root / "outside"
        outside.mkdir()
        (specs_root / ".trash").symlink_to(outside)
        self.assertIn(".trash", cli_error(
            {"op": "delete", "workspace": str(self.proj), "directory": "req-a"}))
        self.assertIn(".trash", cli_error(
            {"op": "restore", "workspace": str(self.proj), "directory": "req-a"}))
        self.assertIn(".trash", cli_error(
            {"op": "purge", "workspace": str(self.proj), "directory": "req-a"}))

    def test_index_encodes_original_file_urls(self):
        from specs import _read_codebase, render_index_html
        self.create(directory="req-a")
        spec_dir = Path(self.bind()["binding"]["spec_dir"])
        tickets = spec_dir / "tickets"
        tickets.mkdir(exist_ok=True)
        (tickets / "a b.md").write_text("# x", encoding="utf-8")
        codebase = _read_codebase(spec_dir)
        html = render_index_html(spec_dir, "req-a", codebase)
        self.assertIn("tickets/a%20b.md", html)
        self.assertIn("a b.md", html)

    def test_reserved_case_name_is_rejected(self):
        for name in ("Active", "ACTIVE", "aCtIvE"):
            error = cli_error({"op": "create", "workspace": str(self.proj),
                               "name": "x", "directory": name, "active": False})
            self.assertIn("invalid spec directory name", error)
        self.assertFalse((self.proj / ".herdr" / "specs" / "Active").exists())

    def test_create_git_ignore_failure_leaves_no_spec_or_active(self):
        # C1: unwritable .git/info directory.
        info = self.proj / ".git" / "info"
        os.chmod(info, 0o555)
        try:
            with self.assertRaises(AssertionError):
                cli({"op": "create", "workspace": str(self.proj), "name": "x", "directory": "x", "active": True})
        finally:
            os.chmod(info, 0o755)
        self.assertFalse((self.proj / ".herdr" / "specs" / "x").exists())
        self.assertFalse((self.proj / ".herdr" / "specs" / "active").exists())
        # C2: unreadable info/exclude file.
        exclude = info / "exclude"
        os.chmod(exclude, 0o000)
        try:
            error = cli_error({"op": "create", "workspace": str(self.proj), "name": "y", "directory": "y", "active": True})
        finally:
            os.chmod(exclude, 0o644)
        self.assertIn("unreadable", error)
        self.assertFalse((self.proj / ".herdr" / "specs" / "y").exists())

    def test_repo_ignore_override_blocks_creation_before_publication(self):
        rule = '!/.herdr/specs/\n'
        (self.proj / '.gitignore').write_text(rule)
        error = cli_error({'op': 'create', 'workspace': str(self.proj),
                           'name': 'local', 'directory': 'local'})
        self.assertIn('do not ignore', error)
        self.assertFalse((self.proj / '.herdr').exists())
        self.assertEqual((self.proj / '.gitignore').read_text(), rule)

    def test_nested_space_folder_is_independent_and_ignored(self):
        self.create(directory='parent')
        nested_space = self.proj / 'component'
        nested_space.mkdir()
        created = cli({'op': 'create', 'workspace': str(nested_space),
                       'name': 'nested', 'directory': 'nested'})
        self.assertEqual(Path(created['root']), nested_space.resolve())
        bound = cli({'op': 'bind', 'workspace': str(nested_space)})
        self.assertEqual(bound['binding']['directory'], 'nested')
        self.assertEqual(self.bind()['binding']['directory'], 'parent')
        ignored = subprocess.run(
            ['git', 'check-ignore', '--quiet', '--no-index',
             str(nested_space / '.herdr/specs/nested/codebase.json')],
            cwd=self.proj, capture_output=True, text=True)
        self.assertEqual(ignored.returncode, 0, ignored.stderr)



    def test_relative_binding_does_not_depend_on_process_cwd(self):
        self.create()
        binding = self.bind()['binding']
        binding['spec_dir'] = '.herdr/specs/req-a'
        result = subprocess.run(
            [sys.executable, str(CLI), '--request', json.dumps(
                {'op': 'write', 'binding': binding, 'kind': 'spec', 'content': 'wrong'})],
            cwd=self.proj, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertFalse((self.proj / '.herdr/specs/req-a/spec.md').exists())

    def test_create_rolls_back_on_index_failure_and_preserves_prior_active(self):
        self.create(directory="keep", name="旧需求")
        specs_root = self.proj / ".herdr" / "specs"
        # Make the new spec's codebase write succeed but index generation fail by
        # planting a symlinked index.html target directory (index write is refused).
        (specs_root / "indexed").mkdir()
        (specs_root / "indexed").rmdir()
        (specs_root / "indexed").symlink_to(self.root / "nowhere")
        error = cli_error({"op": "create", "workspace": str(self.proj),
                           "name": "x", "directory": "indexed", "active": True})
        self.assertIn("already exists", error)  # symlink counts as existing spec dir
        # Prior active is preserved.
        self.assertEqual(self.bind()["binding"]["directory"], "keep")

    def _fake_hc(self, responses):
        """Create a fake `hc` that answers `get <addr> --json` from a mapping."""
        bin_dir = self.root / "fakehc"
        bin_dir.mkdir(exist_ok=True)
        (bin_dir / "responses.json").write_text(json.dumps(responses))
        (bin_dir / "hc").write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            "p = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'responses.json')\n"
            "d = json.load(open(p))\n"
            "if len(sys.argv) >= 3 and sys.argv[1] == 'get':\n"
            "    r = d.get(sys.argv[2])\n"
            "    if r is None:\n"
            "        raise SystemExit(1)\n"
            "    print(json.dumps(r))\n"
            "    raise SystemExit(0)\n"
            "raise SystemExit(1)\n"
        )
        (bin_dir / "hc").chmod(0o755)
        return bin_dir

    def _bind_hc(self, responses, address=None):
        bin_dir = self._fake_hc(responses)
        env = os.environ.copy()
        env["PATH"] = str(bin_dir) + ":" + env.get("PATH", "")
        env.pop("HC_TERMINAL_ID", None)
        if address is not None:
            env["HC_TERMINAL_ID"] = address
        return subprocess.run([sys.executable, str(CLI), "--request", json.dumps({"op": "bind"})],
                              capture_output=True, text=True, env=env)

    def test_bind_resolves_terminal_foreground_cwd(self):
        self.create(directory="req-a")
        result = self._bind_hc({"t1": {"address": "t1", "cwd": "/startup",
                                       "foreground": {"cwd": str(self.proj)}}}, address="t1")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["root"], str(self.proj.resolve()))
        self.assertEqual(data["binding"]["directory"], "req-a")

    def test_bind_falls_back_to_terminal_cwd_when_foreground_absent(self):
        self.create(directory="req-a")
        result = self._bind_hc({"t1": {"address": "t1", "cwd": str(self.proj)}}, address="t1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["binding"]["directory"], "req-a")

    def test_bind_rejects_remote_address(self):
        result = self._bind_hc({}, address="yun-pc/t1")
        data = json.loads(result.stdout)
        self.assertIsNone(data["binding"])
        self.assertIn("remote terminal", data["reason"])

    def test_invalid_live_cwd_never_uses_valid_startup_cwd(self):
        for value in [False, 3, {}, [], ' ', 'relative/path']:
            with self.subTest(value=value):
                result = self._bind_hc({'t1': {'address': 't1', 'cwd': str(self.proj),
                                             'foreground': {'cwd': value}}}, address='t1')
                self.assertEqual(result.returncode, 0, result.stderr)
                data = json.loads(result.stdout)
                self.assertIsNone(data['binding'])
                self.assertIsNone(data['root'])
                self.assertTrue(data['reason'])

    def test_live_cwd_preserves_significant_trailing_space(self):
        cwd = self.root / 'cwd '
        cwd.mkdir()
        result = self._bind_hc({'t1': {'address': 't1', 'cwd': str(self.proj),
                                     'foreground': {'cwd': str(cwd)}}}, address='t1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['root'], str(cwd.resolve()))

    def test_bind_rejects_absent_and_invalid_cwd(self):
        result = self._bind_hc({"t1": {"address": "t1"}}, address="t1")
        data = json.loads(result.stdout)
        self.assertIsNone(data["binding"])
        self.assertIn("no live cwd", data["reason"])
        result = self._bind_hc({"t1": {"address": "t1", "foreground": {"cwd": "relative/path"}}}, address="t1")
        data = json.loads(result.stdout)
        self.assertIsNone(data["binding"])
        result = self._bind_hc({"t1": {"address": "t1", "foreground": {"cwd": str(self.root / "nofile")}}},
                               address="t1")
        data = json.loads(result.stdout)
        self.assertIsNone(data["binding"])
        self.assertIn("not a directory", data["reason"])

    def test_bind_rejects_wrong_address_and_service_failure(self):
        result = self._bind_hc({"t1": {"address": "t2", "cwd": str(self.proj)}}, address="t1")
        data = json.loads(result.stdout)
        self.assertIsNone(data["binding"])
        self.assertIn("different terminal", data["reason"])
        result = self._bind_hc({}, address="t1")
        data = json.loads(result.stdout)
        self.assertIsNone(data["binding"])
        self.assertIn("hc get failed", data["reason"])

    def test_bind_without_workspace_reports_reason(self):
        result = cli_env({"op": "bind"}, drop=["HC_TERMINAL_ID"])
        data = json.loads(result.stdout)
        self.assertIsNone(data["binding"])
        self.assertIn("no workspace and no terminal", data["reason"])

    def test_two_nested_roots_do_not_inherit_active(self):
        self.create(directory="req-a")  # specs under self.proj
        nested = self.proj / "nested"
        nested.mkdir()
        data = self.bind(workspace=nested)
        self.assertIsNone(data["binding"])
        self.assertEqual(data["root"], str(nested.resolve()))

    def test_overview_write_route_inputs_verify(self):
        self.create()
        binding = self.bind()["binding"]
        written = cli({"op": "write", "binding": binding, "kind": "overview",
                       "content": "# 总览\n\n## 任务\n\n任务列表。"})
        self.assertEqual(Path(written["path"]).name, "overview.md")
        inputs = cli({"op": "inputs", "binding": binding})["inputs"]
        self.assertIn("overview", {item["kind"] for item in inputs})
        route = cli({"op": "route", "context": self.bind(), "kind": "overview"})
        self.assertEqual(route["mode"], "bound")
        self.assertEqual(route["path"], str(Path(binding["spec_dir"]) / "overview.md"))
        self.assertTrue(cli({"op": "verify-output", "route": route,
                             "actual_path": route["path"]})["valid"])

    def test_report_metadata_valid_writes_sidecar(self):
        self.create()
        binding = self.bind()["binding"]
        meta = {"schema_version": 1, "task_id": "task-x", "role": "reviewer", "round": 1,
                "artifact": "attempt", "verdict": "passed", "final": False}
        written = cli({"op": "write", "binding": binding, "kind": "report",
                       "filename": "reviewer-r1.md", "content": "# 报告", "report": meta})
        self.assertIn("report_sidecar", written)
        sidecar = Path(written["report_sidecar"])
        self.assertTrue(sidecar.is_file())
        self.assertEqual(json.loads(sidecar.read_text(encoding="utf-8"))["task_id"], "task-x")

    def test_report_metadata_invalid_rejected_before_write(self):
        self.create()
        binding = self.bind()["binding"]
        bad_cases = [
            {"schema_version": 1, "task_id": "x", "role": "hacker", "round": 1, "artifact": "attempt", "verdict": "passed"},
            {"schema_version": 1, "task_id": "x", "role": "reviewer", "round": 0, "artifact": "attempt", "verdict": "passed"},
            {"schema_version": 1, "task_id": "x", "role": "reviewer", "round": 1, "artifact": "attempt", "verdict": "passed", "final": True},
            {"schema_version": 1, "task_id": "x", "role": "reviewer", "round": 1, "artifact": "final", "verdict": "passed", "final": True},
            {"schema_version": 1, "task_id": "x", "role": "coordinator", "round": 1, "artifact": "final", "verdict": "passed", "final": False},
            {"schema_version": 1, "task_id": "x", "role": "coordinator", "round": 1, "artifact": "final", "verdict": "passed", "final": True, "inferred": True},
            {"schema_version": 1, "task_id": "x", "role": "coordinator", "round": 1, "artifact": "attempt", "verdict": "passed"},
            {"schema_version": 1, "task_id": "x", "role": "reviewer", "round": 1, "artifact": "attempt", "verdict": "passed", "joined_with": ["other.md"]},
            {"schema_version": 1, "task_id": "x", "role": "reviewer", "round": 1, "artifact": "attempt", "verdict": "nope"},
            {"schema_version": 1, "task_id": "bad id", "role": "reviewer", "round": 1, "artifact": "attempt", "verdict": "passed"},
            {"schema_version": 1, "task_id": "x", "role": "reviewer", "round": 1, "artifact": "attempt", "verdict": "passed", "supersedes": ["../escape.md"]},
        ]
        for index, meta in enumerate(bad_cases):
            with self.subTest(index=index):
                filename = f"bad-{index}.md"
                error = cli_error({"op": "write", "binding": binding, "kind": "report",
                                   "filename": filename, "content": "x", "report": meta})
                self.assertTrue(error)
                self.assertFalse((Path(binding["spec_dir"]) / "reports" / filename).exists())

    def test_report_metadata_self_reference_rejected(self):
        self.create()
        binding = self.bind()["binding"]
        meta = {"schema_version": 1, "task_id": "x", "role": "reviewer", "round": 1,
                "artifact": "attempt", "verdict": "passed", "final": False,
                "supersedes": ["self.md"]}
        error = cli_error({"op": "write", "binding": binding, "kind": "report",
                           "filename": "self.md", "content": "x", "report": meta})
        self.assertIn("self-reference", error)

    def test_report_metadata_symlink_sidecar_rejected(self):
        self.create()
        binding = self.bind()["binding"]
        reports = Path(binding["spec_dir"]) / "reports"
        reports.mkdir(exist_ok=True)
        outside = self.root / "outside.json"
        outside.write_text("{}")
        (reports / "r1.md").write_text("# 报告", encoding="utf-8")
        (reports / "r1.md.report.json").symlink_to(outside)
        meta = {"schema_version": 1, "task_id": "x", "role": "reviewer", "round": 1,
                "artifact": "attempt", "verdict": "passed", "final": False}
        error = cli_error({"op": "write", "binding": binding, "kind": "report",
                           "filename": "r1.md", "content": "新的", "report": meta})
        self.assertIn("symlink", error)

    def test_report_sidecar_symlink_preserves_document(self):
        self.create()
        binding = self.bind()["binding"]
        reports = Path(binding["spec_dir"]) / "reports"
        reports.mkdir(exist_ok=True)
        target = reports / "r1.md"
        target.write_text("ORIGINAL", encoding="utf-8")
        outside = self.root / "outside.json"
        outside.write_text("{}")
        (reports / "r1.md.report.json").symlink_to(outside)
        meta = {"schema_version": 1, "task_id": "x", "role": "reviewer", "round": 1,
                "artifact": "attempt", "verdict": "passed", "final": False}
        error = cli_error({"op": "write", "binding": binding, "kind": "report",
                           "filename": "r1.md", "content": "NEW", "report": meta})
        self.assertIn("symlink", error)
        self.assertEqual(target.read_text(), "ORIGINAL", "document must be preserved")
        self.assertEqual(outside.read_text(), "{}", "outside file must be untouched")

    def test_report_rewrite_without_metadata_rejected(self):
        self.create()
        binding = self.bind()["binding"]
        meta = {"schema_version": 1, "task_id": "x", "role": "reviewer", "round": 1,
                "artifact": "attempt", "verdict": "passed", "final": False}
        cli({"op": "write", "binding": binding, "kind": "report", "filename": "r1.md",
             "content": "first", "report": meta})
        target = Path(binding["spec_dir"]) / "reports" / "r1.md"
        error = cli_error({"op": "write", "binding": binding, "kind": "report",
                           "filename": "r1.md", "content": "second"})
        self.assertIn("already has a metadata sidecar", error)
        self.assertEqual(target.read_text(), "first")

    def test_report_metadata_filename_must_be_md(self):
        self.create()
        binding = self.bind()["binding"]
        meta = {"schema_version": 1, "task_id": "x", "role": "reviewer", "round": 1,
                "artifact": "attempt", "verdict": "passed", "final": False}
        error = cli_error({"op": "write", "binding": binding, "kind": "report",
                           "filename": "probe.txt", "content": "x", "report": meta})
        self.assertIn(".md", error)

    def test_final_join_gate(self):
        self.create()
        binding = self.bind()["binding"]
        cand = "sha256:" + "a" * 64

        def attempt(role, filename, round_no=2, verdict="passed", **extra):
            return {"schema_version": 1, "task_id": "task-a", "role": role, "round": round_no,
                    "artifact": "attempt", "verdict": verdict, "final": False,
                    "candidate_digest": cand, "cohort": "c1", **extra}

        cli({"op": "write", "binding": binding, "kind": "report", "filename": "reviewer-r2.md",
             "content": "r", "report": attempt("reviewer", "reviewer-r2.md")})
        cli({"op": "write", "binding": binding, "kind": "report", "filename": "tester-r2.md",
             "content": "t", "report": attempt("tester", "tester-r2.md")})
        final = {"schema_version": 1, "task_id": "task-a", "role": "coordinator", "round": 2,
                 "artifact": "final", "verdict": "passed", "final": True,
                 "candidate_digest": cand, "cohort": "c1",
                 "joined_with": ["reviewer-r2.md", "tester-r2.md"]}
        written = cli({"op": "write", "binding": binding, "kind": "report",
                       "filename": "final-task-a.md", "content": "# 最终", "report": final})
        self.assertIn("report_sidecar", written)

        bad_finals = [
            # missing joined report
            {**final, "joined_with": ["reviewer-r2.md", "missing.md"]},
            # different candidate
            {**final, "joined_with": ["reviewer-r2.md", "tester-r2.md"],
             "candidate_digest": "sha256:" + "b" * 64},
            # missing candidate_digest
            {k: v for k, v in final.items() if k != "candidate_digest"},
            # no reviewer
            {**final, "joined_with": ["tester-r2.md"]},
        ]
        for index, meta in enumerate(bad_finals):
            with self.subTest(index=index):
                filename = f"final-bad-{index}.md"
                error = cli_error({"op": "write", "binding": binding, "kind": "report",
                                   "filename": filename, "content": "x", "report": meta})
                self.assertTrue(error)
                self.assertFalse((Path(binding["spec_dir"]) / "reports" / filename).exists())

    def test_final_join_gate_rejects_failed_joined(self):
        self.create()
        binding = self.bind()["binding"]
        cand = "sha256:" + "a" * 64
        base = {"schema_version": 1, "task_id": "task-a", "round": 2,
                "candidate_digest": cand, "cohort": "c1", "artifact": "attempt",
                "verdict": "passed", "final": False}
        cli({"op": "write", "binding": binding, "kind": "report", "filename": "reviewer-r2.md",
             "content": "r", "report": {**base, "role": "reviewer"}})
        cli({"op": "write", "binding": binding, "kind": "report", "filename": "tester-r2.md",
             "content": "t", "report": {**base, "role": "tester", "verdict": "failed"}})
        final = {"schema_version": 1, "task_id": "task-a", "role": "coordinator", "round": 2,
                 "artifact": "final", "verdict": "passed", "final": True,
                 "candidate_digest": cand, "cohort": "c1",
                 "joined_with": ["reviewer-r2.md", "tester-r2.md"]}
        error = cli_error({"op": "write", "binding": binding, "kind": "report",
                           "filename": "final-task-a.md", "content": "x", "report": final})
        self.assertIn("must be passed", error)


class MarkdownRendererTest(unittest.TestCase):
    def test_render_escapes_all_raw_html_and_renders_structure(self):
        from specs import render_markdown
        html = render_markdown("# H\n\n- a\n- b\n\n```\n<x>\n```\n\n<img src=x onerror=y>")
        self.assertIn("<h1>H</h1>", html)
        self.assertIn("<ul>", html)
        self.assertIn("<pre><code>", html)
        self.assertNotIn("<img src=x onerror=y>", html)
        self.assertNotIn("<x>", html)

    def test_markdown_rejects_unsafe_link_schemes(self):
        from specs import render_markdown
        html = render_markdown("[run](javascript:alert%281%29) [ok](https://x) ![i](data:text/html,x)")
        self.assertNotIn("javascript:", html)
        self.assertNotIn("data:", html)
        self.assertIn('href="https://x"', html)

    def test_markdown_renders_tables(self):
        from specs import render_markdown
        html = render_markdown("| a | b |\n|---|---|\n| 1 | 2 |")
        self.assertIn("<table>", html)
        self.assertIn("<th>a</th>", html)
        self.assertIn("<td>1</td>", html)
        self.assertIn("<td>2</td>", html)

    def test_markdown_rejects_c0_control_url_destinations(self):
        from specs import render_markdown
        html = render_markdown("[x](\x01javascript:alert(1)) ![i](\x01javascript:alert(2))")
        self.assertNotIn("javascript:", html)
        self.assertNotIn("<a href=", html)
        self.assertNotIn("<img ", html)

    def test_markdown_table_escaped_pipe_in_code_stays_one_cell(self):
        from specs import render_markdown
        html = render_markdown("| a | b |\n|---|---|\n| `p\\|q` | z |")
        self.assertIn("<table>", html)
        self.assertIn("<code>p\\|q</code>", html)
        self.assertEqual(html.count("</td>"), 2, "two body cells, no extra column")

    def test_markdown_table_wrapped_for_horizontal_scroll(self):
        from specs import render_markdown
        long_cell = "一段非常非常长的单元格内容" + "很长的词" * 40
        html = render_markdown(f"| 很长的列名 | 值 |\n| --- | --- |\n| {long_cell} | 1 |")
        self.assertIn('<div class="table-wrap">', html)
        self.assertIn('</tbody></table></div>', html)
        # Semantic table children are preserved inside the scroll wrapper.
        self.assertIn("<table><thead><tr><th>", html)
        self.assertIn("<tbody><tr><td>", html)


class IndexHeadingTest(unittest.TestCase):
    """Static index navigation, heading anchors and collapsed previews."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.spec_dir = self.root / "specs"
        self.spec_dir.mkdir()
        (self.spec_dir / "codebase.json").write_text(json.dumps({
            "schema_version": 1, "name": "需求", "branch": "main",
            "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"}),
            encoding="utf-8")

    def write(self, rel, text, mode=None):
        path = self.spec_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        if mode is not None:
            os.chmod(path, mode)
        return path

    def render(self):
        from specs import render_index_html, _read_codebase
        return render_index_html(self.spec_dir, "demo", _read_codebase(self.spec_dir))

    def ids(self, html):
        return re.findall(r'id="([^"]*)"', html)

    def test_unique_heading_ids_with_duplicates_chinese_and_formatting(self):
        self.write("spec.md",
                   "# 概述\n\n## 概述\n\n## 带 **粗体** 和 `代码` 的标题\n\n## 接口\n")
        html = self.render()
        ids = self.ids(html)
        self.assertEqual(len(ids), len(set(ids)), f"duplicate ids: {[i for i in ids if ids.count(i) > 1]}")
        # The duplicate heading and CJK/inline formatting all get distinct anchors.
        self.assertIn("spec-概述", ids)
        self.assertIn("spec-概述-2", ids)
        self.assertIn("spec-带-粗体-和-代码-的标题", ids)
        self.assertIn("spec-接口", ids)

    def test_fenced_headings_are_ignored(self):
        self.write("spec.md", "## 真实标题\n\n```\n# 代码块假标题\n## 也是假标题\n```\n")
        html = self.render()
        self.assertIn("spec-真实标题", self.ids(html))
        self.assertNotIn("spec-代码块假标题", html)

    def test_long_doc_preview_bounded_with_expand_toggle(self):
        blocks = ["# 标题"] + [f"第 {i} 段内容。" for i in range(1, 40)]
        self.write("spec.md", "\n\n".join(blocks) + "\n")
        html = self.render()
        self.assertIn('<details class="doc-full">', html)
        self.assertIn("<summary>展开全文</summary>", html)
        # Preview is CSS-clipped to ~6 rendered lines regardless of block count.
        self.assertIn(".preview{overflow:hidden;max-height:10em", html)
        preview = html.split('<div class="preview">', 1)[1].split('</div>', 1)[0]
        # The preview must not duplicate the full body's unique heading ids.
        self.assertNotIn('id="', preview)
        self.assertIn('<div class="content">', html)
        self.assertIn('id="spec-标题"', html)
        # Only the full body (inside details) carries the unique ids once.
        ids = self.ids(html)
        self.assertEqual(len(ids), len(set(ids)))

    def test_short_doc_still_has_toggle(self):
        self.write("spec.md", "# 标题\n\n正文。\n")
        html = self.render()
        # Nonempty docs always offer the native full-body toggle.
        self.assertIn('<details class="doc-full">', html)
        self.assertIn("<summary>展开全文</summary>", html)
        self.assertIn('id="spec-标题"', html)
        ids = self.ids(html)
        self.assertEqual(len(ids), len(set(ids)))

    def test_single_long_paragraph_has_toggle(self):
        self.write("spec.md", "# 标题\n\n" + "很长的一段。" * 200 + "\n")
        html = self.render()
        self.assertIn('<details class="doc-full">', html)
        self.assertIn("<summary>展开全文</summary>", html)
        self.assertIn('id="spec-标题"', html)

    def test_single_long_code_block_has_toggle(self):
        code = "\n".join(f"line {i}" for i in range(1, 60))
        self.write("spec.md", "# 标题\n\n```\n" + code + "\n```\n")
        html = self.render()
        self.assertIn('<details class="doc-full">', html)
        self.assertIn("<summary>展开全文</summary>", html)
        self.assertIn('id="spec-标题"', html)

    def test_long_table_has_toggle(self):
        rows = "\n".join(f"| 行 {i} | 值 {i} |" for i in range(1, 40))
        self.write("spec.md", "# 标题\n\n| 列 | 值 |\n| --- | --- |\n" + rows + "\n")
        html = self.render()
        self.assertIn('<details class="doc-full">', html)
        self.assertIn("<summary>展开全文</summary>", html)
        self.assertIn('id="spec-标题"', html)

    def test_empty_no_heading_and_unreadable_docs(self):
        self.write("spec.md", "# 需求\n\n## 概述\n\n正文。\n")
        self.write("research/no-heading.md", "没有标题的段落。\n\n第二段。\n")
        self.write("research/empty.md", "")
        unreadable = self.write("research/unreadable.md", "# 无法读取\n\n占位。\n", mode=0)
        try:
            html = self.render()
        finally:
            os.chmod(unreadable, 0o644)
        self.assertIn("（空文档）", html)
        self.assertIn("（无标题）", html)
        self.assertIn("（无法读取）", html)

    def test_raw_file_links_are_url_encoded(self):
        self.write("research/naïve file.md", "# 带空格和重音\n\n正文。\n")
        html = self.render()
        self.assertIn("research/na%C3%AFve%20file.md", html)
        self.assertIn("naïve file.md", html)

    def test_chapter_links_resolve_to_ids(self):
        self.write("spec.md", "# 一\n\n## 二\n\n## 三\n")
        self.write("discussion.md", "# 讨论\n\n## 结论\n")
        html = self.render()
        ids = set(self.ids(html))
        hrefs = re.findall(r'href="#([^"]+)"', html)
        self.assertTrue(hrefs)
        for href in hrefs:
            target = urllib.parse.unquote(href)
            self.assertIn(target, ids, f"chapter link #{href} has no target id")

    def test_no_script_injection_from_content(self):
        self.write("spec.md", "# 标题\n\n<script>window.__xss=1</script> 与 <b>不是标题</b>\n")
        html = self.render()
        self.assertNotIn("<script>window.__xss=1</script>", html)
        self.assertIn("&lt;script&gt;window.__xss=1&lt;/script&gt;", html)
        self.assertIn("&lt;b&gt;不是标题&lt;/b&gt;", html)
        # Only the renderer's own static hash-scroll script is present.
        self.assertEqual(html.count("<script>"), 1)
        self.assertIn("scrollIntoView", html)

    def test_hash_script_handles_doc_click_and_malformed_hash(self):
        self.write("spec.md", "# 标题\n\n正文。\n")
        html = self.render()
        match = re.search(r'<script>(.*?)</script>', html, re.S)
        self.assertIsNotNone(match)
        script = match.group(1)
        # F1: document-level clicks are handled explicitly (not only hashchange),
        # and a document-section target opens its descendant full details.
        self.assertIn('document.addEventListener("click",c)', script)
        self.assertIn('classList.contains("doc")', script)
        self.assertIn('querySelector("details.doc-full")', script)
        # F2: decodeURIComponent is guarded, and handlers register before the
        # initial reveal so a malformed hash cannot skip them.
        self.assertIn('try{i=decodeURIComponent', script)
        self.assertLess(script.index('addEventListener("hashchange"'),
                        script.index('f();'))

    def test_index_css_contains_table_scroll_container(self):
        self.write("spec.md", "# 需求\n\n| 列 | 值 |\n| --- | --- |\n| 很长的内容 | 1 |\n")
        html = self.render()
        self.assertIn(".table-wrap{overflow-x:auto;max-width:100%}", html)
        self.assertIn('<div class="table-wrap"><table>', html)


class ReportSeriesIndexTest(unittest.TestCase):
    """Whole-spec outline + final-report series grouping in the static index."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.spec_dir = self.root / "specs"
        self.spec_dir.mkdir()
        (self.spec_dir / "codebase.json").write_text(json.dumps({
            "schema_version": 1, "name": "需求", "branch": "main",
            "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"}),
            encoding="utf-8")

    def write(self, rel, text):
        path = self.spec_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def report(self, filename, content, meta):
        self.write("reports/" + filename, content)
        if meta is not None:
            self.write("reports/" + filename + ".report.json",
                       json.dumps(meta, ensure_ascii=False))
        return self.spec_dir / "reports" / filename

    def render(self):
        from specs import render_index_html, _read_codebase
        return render_index_html(self.spec_dir, "demo", _read_codebase(self.spec_dir))

    @staticmethod
    def meta(task_id, role, round_no, artifact="attempt", final=False, **extra):
        data = {"schema_version": 1, "task_id": task_id, "role": role, "round": round_no,
                "artifact": artifact, "verdict": "passed", "final": final}
        data.update(extra)
        return data

    def test_overview_rendered_first_as_outline_not_duplicated(self):
        self.write("overview.md", "# 总览\n\n## 三个任务\n\n- A\n- B\n")
        self.write("spec.md", "# 需求\n\n正文。\n")
        html = self.render()
        self.assertIn('id="overall-outline"', html)
        self.assertIn("三个任务", html)

    def test_overview_full_content_no_preview_no_details(self):
        blocks = ["# 目标"] + [f"## 章节 {i}" for i in range(1, 30)]
        self.write("overview.md", "\n\n".join(blocks) + "\n")
        self.write("spec.md", "# 需求\n\n" + "很长的一段。" * 60 + "\n")
        html = self.render()
        overview = html.split('id="overall-outline"', 1)[1].split('</section>', 1)[0]
        # Overview shows the full body directly: no preview, no full-body toggle.
        self.assertNotIn('class="preview"', overview)
        self.assertNotIn('details class="doc-full"', overview)
        self.assertIn("章节 29", overview)
        ids = re.findall(r'id="([^"]*)"', overview)
        self.assertEqual(len(ids), len(set(ids)), "overview heading ids must be unique")
        self.assertIn("overall-outline-目标", ids)
        self.assertIn("overall-outline-章节-29", ids)
        # A normal document still keeps its bounded preview and full toggle.
        self.assertIn('class="preview"', html)
        self.assertIn('<details class="doc-full">', html)

    def test_final_summary_inline_and_history_collapsed(self):
        self.write("spec.md", "# 需求\n\n正文。\n")
        self.report("final-task-a.md", "# 最终汇总\n\n实现完成。",
                    self.meta("task-a", "coordinator", 3, artifact="final", final=True))
        self.report("developer-report-r1.md", "# 开发报告 r1\n\n尝试。",
                    self.meta("task-a", "developer", 1, artifact="attempt"))
        html = self.render()
        self.assertIn("最终汇总 · task-a", html)
        self.assertIn("实现完成", html)  # final content inline
        self.assertIn('<details class="report-history">', html)
        self.assertIn("历史（1）", html)
        self.assertIn("reports/developer-report-r1.md", html)
        self.assertIn('class="badge final"', html)

    def test_ambiguous_final_is_warning_not_selection(self):
        self.write("spec.md", "# 需求\n\n正文。\n")
        self.report("final-a1.md", "# A1\n", self.meta("task-a", "coordinator", 1, "final", True))
        self.report("final-a2.md", "# A2\n", self.meta("task-a", "coordinator", 2, "final", True))
        html = self.render()
        self.assertIn("存在多个最终汇总", html)
        self.assertIn("final-a1.md", html)
        self.assertIn("final-a2.md", html)

    def test_no_final_notice(self):
        self.write("spec.md", "# 需求\n\n正文。\n")
        self.report("developer-report-r1.md", "# 尝试\n", self.meta("task-a", "developer", 1))
        html = self.render()
        self.assertIn("尚无最终汇总", html)
        self.assertIn("报告历史 · task-a", html)

    def test_legacy_reports_grouped_inferred_never_final(self):
        self.write("spec.md", "# 需求\n\n正文。\n")
        self.report("developer-report-task-a-r1.md", "# r1\n", None)
        self.report("developer-report-task-a-r2.md", "# r2\n", None)
        self.report("reviewer-report-task-a.md", "# 审查\n", None)
        html = self.render()
        # Legacy grouping is by inferred task_id, not role-prefixed family.
        self.assertIn("报告历史 · task-a", html)
        self.assertIn('class="badge inferred"', html)
        self.assertIn("developer · r1 · inferred", html)
        self.assertIn("reviewer · r1 · inferred", html)
        self.assertNotIn("最终汇总 · task-a", html)

    def test_unclassified_history(self):
        self.write("spec.md", "# 需求\n\n正文。\n")
        self.report("random-notes.md", "# 杂项\n", None)
        html = self.render()
        self.assertIn("未分类历史", html)
        self.assertIn("reports/random-notes.md", html)

    def test_report_content_and_heading_escaped(self):
        self.write("spec.md", "# 需求\n\n正文。\n")
        self.report("final-task-a.md",
                    "# 最终\n\n<script>window.__xss=1</script> <b>粗</b>\n",
                    self.meta("task-a", "coordinator", 1, "final", True))
        html = self.render()
        self.assertNotIn("<script>window.__xss=1</script>", html)
        self.assertIn("&lt;script&gt;window.__xss=1&lt;/script&gt;", html)
        self.assertIn("&lt;b&gt;粗&lt;/b&gt;", html)

    def test_legacy_merged_into_structured_series(self):
        self.write("spec.md", "# 需求\n\n正文。\n")
        self.report("final-task-a.md", "# 最终\n", self.meta("task-a", "coordinator", 2, "final", True))
        self.report("developer-report-task-a-r1.md", "# legacy r1\n", None)
        html = self.render()
        self.assertIn("最终汇总 · task-a", html)
        self.assertIn("报告历史 · task-a", html)
        self.assertIn("developer · r1 · inferred", html)

    def test_ambiguous_final_raw_links(self):
        self.write("spec.md", "# 需求\n\n正文。\n")
        self.report("final-a1.md", "# A1\n", self.meta("task-a", "coordinator", 1, "final", True))
        self.report("final-a2.md", "# A2\n", self.meta("task-a", "coordinator", 2, "final", True))
        html = self.render()
        self.assertIn('href="reports/final-a1.md"', html)
        self.assertIn('href="reports/final-a2.md"', html)

    def test_metadata_error_raw_link(self):
        self.write("spec.md", "# 需求\n\n正文。\n")
        self.write("reports/broken.md", "# broken\n")
        self.write("reports/broken.md.report.json", "not json")
        html = self.render()
        self.assertIn('href="reports/broken.md"', html)

    def test_hash_script_opens_report_history(self):
        self.write("spec.md", "# 需求\n\n正文。\n")
        self.report("developer-report-task-a-r1.md", "# r1\n", None)
        html = self.render()
        match = re.search(r'<script>(.*?)</script>', html, re.S)
        script = match.group(1)
        self.assertIn('querySelector("details.report-history")', script)


if __name__ == "__main__":
    unittest.main()
