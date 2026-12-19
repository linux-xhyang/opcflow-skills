from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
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


def init_repo(path):
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "t@e.invalid"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=path, check=True)
    subprocess.run(["git", "symbolic-ref", "HEAD", "refs/heads/main"], cwd=path, check=True)
    return path


class SddRoutingTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.proj = init_repo(self.root / "proj")

    def create(self, name="需求A", directory="req-a", active=True, workspace=None):
        request = {"op": "create", "workspace": str(workspace or self.proj),
                   "name": name, "directory": directory, "active": active}
        return cli(request)

    def bind(self, workspace=None):
        return cli({"op": "bind", "workspace": str(workspace or self.proj)})

    def route(self, context=None, kind="research", filename="foo.md",
              fallback_output=None, user_output=None, context_file=None):
        request = {"op": "route", "kind": kind}
        if filename is not None:
            request["filename"] = filename
        if fallback_output is not None:
            request["fallback_output"] = fallback_output
        if user_output is not None:
            request["user_output"] = user_output
        if context_file is not None:
            request["context_file"] = context_file
        else:
            request["context"] = context
        return cli(request)

    def verify(self, route=None, actual_path=None, route_file=None):
        request = {"op": "verify-output", "actual_path": actual_path}
        if route_file is not None:
            request["route_file"] = route_file
        else:
            request["route"] = route
        return cli(request)

    def test_bound_route_into_research_ignores_fallback(self):
        self.create()
        context = self.bind()
        fallback = str(self.root / "coord.tmp")
        route = self.route(context=context, fallback_output=fallback)
        self.assertEqual(route["mode"], "bound")
        self.assertEqual(route["directory"], "req-a")
        spec_dir = Path(context["binding"]["spec_dir"])
        self.assertEqual(route["path"], str(spec_dir / "research" / "foo.md"))
        self.assertNotEqual(route["path"], fallback)

    def test_bound_route_fixed_doc_needs_no_filename(self):
        self.create()
        context = self.bind()
        route = self.route(context=context, kind="spec", filename=None)
        self.assertEqual(route["mode"], "bound")
        self.assertEqual(route["path"], str(Path(context["binding"]["spec_dir"]) / "spec.md"))

    def test_bound_route_overview_kind(self):
        self.create()
        context = self.bind()
        route = self.route(context=context, kind="overview", filename=None)
        self.assertEqual(route["mode"], "bound")
        self.assertEqual(route["path"], str(Path(context["binding"]["spec_dir"]) / "overview.md"))
        self.assertIsNone(route["filename"])

    def test_t8p_replay_wrong_tmp_invalid_then_correct_path_valid(self):
        self.create()
        context = self.bind()
        fallback = self.root / "coord.tmp"
        route = self.route(context=context, fallback_output=str(fallback))
        # Worker wrongly wrote to the Coordinator .tmp path.
        fallback.write_text("wrong document")

        result = self.verify(route=route, actual_path=str(fallback))
        self.assertFalse(result["valid"])
        self.assertIn("does not match", result["reason"])

        # Write to the routed path and verify the digest.
        content = "# 正确文档\n\n正文。"
        cli({"op": "write", "binding": context["binding"], "kind": "research",
             "filename": "foo.md", "content": content})
        result = self.verify(route=route, actual_path=route["path"])
        self.assertTrue(result["valid"])
        self.assertEqual(result["expected"], route["path"])
        self.assertEqual(result["actual"], route["path"])
        self.assertEqual(result["digest"], "sha256:" + __import__("hashlib").sha256(content.encode()).hexdigest())

    def test_missing_binding_key_is_hard_error_not_null(self):
        context = {"schema_version": 1, "op": "bind", "root": str(self.proj), "active": None}
        error = cli_error({"op": "route", "kind": "research", "filename": "x.md",
                           "fallback_output": str(self.root / "f.tmp"), "context": context})
        self.assertIn("missing the binding key", error)

    def test_missing_context_is_hard_error(self):
        error = cli_error({"op": "route", "kind": "research", "filename": "x.md",
                           "fallback_output": str(self.root / "f.tmp")})
        self.assertIn("context", error)

    def test_null_ordinary_requires_fallback(self):
        context = self.bind()  # no specs -> binding null, root set
        self.assertIsNone(context["binding"])
        error = cli_error({"op": "route", "kind": "research", "filename": "x.md", "context": context})
        self.assertIn("ordinary mode requires", error)

    def test_null_ordinary_stays_ordinary_after_active_appears(self):
        context = self.bind()  # binding null before any spec exists
        self.assertIsNone(context["binding"])
        self.create()  # active spec now appears
        self.assertIsNotNone(self.bind()["binding"])  # fresh bind is now bound
        route = self.route(context=context, fallback_output=str(self.root / "f.tmp"))
        self.assertEqual(route["mode"], "ordinary")
        self.assertEqual(route["path"], str((self.root / "f.tmp").resolve()))

    def test_active_switch_does_not_redirect_saved_binding(self):
        self.create(directory="a", name="A")
        context = self.bind()
        self.create(directory="b", name="B")  # switch active to b
        route = self.route(context=context)
        self.assertEqual(route["mode"], "bound")
        self.assertEqual(route["directory"], "a")
        self.assertIn("specs/a/research/foo.md", route["path"])

    def test_deleted_recreated_target_fails(self):
        self.create(directory="a", name="A")
        context = self.bind()
        cli({"op": "delete", "workspace": str(self.proj), "directory": "a"})
        cli({"op": "purge", "workspace": str(self.proj), "directory": "a"})
        self.create(directory="a", name="同名新需求")
        error = cli_error({"op": "route", "kind": "research", "filename": "x.md", "context": context})
        self.assertIn("no longer valid", error)

    def test_user_override_requires_quote(self):
        self.create()
        context = self.bind()
        bad = {"path": str(self.root / "custom.md"), "quote": "请写到别处"}
        error = cli_error({"op": "route", "kind": "report", "filename": "r.md",
                           "context": context, "user_output": bad})
        self.assertIn("must contain", error)

    def test_user_override_overrides_binding(self):
        self.create()
        context = self.bind()
        target = str(self.root / "custom.md")
        user = {"path": target, "quote": f"把报告写到 {target} 而不是默认位置"}
        route = self.route(context=context, kind="report", filename="r.md", user_output=user)
        self.assertEqual(route["mode"], "user")
        self.assertEqual(route["path"], str(Path(target).resolve()))

    def test_relative_user_path_resolves_saved_root(self):
        self.create()
        context = self.bind()
        user = {"path": "out.md", "quote": "写到 out.md"}
        route = self.route(context=context, kind="report", filename="r.md", user_output=user)
        self.assertEqual(route["mode"], "user")
        self.assertEqual(route["path"], str((self.proj / "out.md").resolve()))

    def test_unsafe_filename_rejected(self):
        self.create()
        context = self.bind()
        error = cli_error({"op": "route", "kind": "research", "filename": "../escape.md",
                           "context": context})
        self.assertIn("invalid document filename", error)

    def test_symlink_escape_rejected(self):
        self.create()
        context = self.bind()
        spec_dir = Path(context["binding"]["spec_dir"])
        outside = self.root / "outside"
        outside.mkdir()
        (spec_dir / "research").symlink_to(outside)
        error = cli_error({"op": "route", "kind": "research", "filename": "x.md", "context": context})
        self.assertIn("symlink component", error)

    def test_bound_root_mismatch_rejected(self):
        self.create()
        context = self.bind()
        other = self.root / "other"
        other.mkdir()
        context["root"] = str(other)
        error = cli_error({"op": "route", "kind": "research", "filename": "x.md", "context": context})
        self.assertIn("does not agree", error)

    def test_context_file_and_route_file_inheritance(self):
        self.create()
        context = self.bind()
        context_file = self.root / "sdd-context.json"
        context_file.write_text(json.dumps(context))
        route = self.route(context_file=str(context_file), fallback_output=str(self.root / "f.tmp"))
        self.assertEqual(route["mode"], "bound")
        route_file = self.root / "sdd-route.json"
        route_file.write_text(json.dumps(route))
        content = "inherited worker output"
        cli({"op": "write", "binding": context["binding"], "kind": "research",
             "filename": "foo.md", "content": content})
        result = self.verify(route_file=str(route_file), actual_path=route["path"])
        self.assertTrue(result["valid"])
        self.assertEqual(result["digest"],
                         "sha256:" + __import__("hashlib").sha256(content.encode()).hexdigest())

    def test_tampered_mode_and_path_are_not_trusted(self):
        self.create()
        context = self.bind()
        route = self.route(context=context)
        expected = route["path"]
        # Tamper: claim ordinary mode and a forged path.
        tampered = dict(route)
        tampered["mode"] = "ordinary"
        tampered["path"] = "/tmp/forged.md"
        # verify against the real bound path is still valid (recomputed).
        content = "real"
        cli({"op": "write", "binding": context["binding"], "kind": "research",
             "filename": "foo.md", "content": content})
        result = self.verify(route=tampered, actual_path=expected)
        self.assertTrue(result["valid"])
        self.assertEqual(result["expected"], expected)
        # verify against the forged path is invalid.
        result = self.verify(route=tampered, actual_path="/tmp/forged.md")
        self.assertFalse(result["valid"])

    def test_malformed_route_file_rejected(self):
        target = self.root / "r.json"
        target.write_text("not json")
        error = cli_error({"op": "verify-output", "route_file": str(target),
                           "actual_path": str(self.root / "x")})
        self.assertIn("route_file", error)

    def test_symlinked_route_file_rejected(self):
        real = self.root / "real.json"
        real.write_text("{}")
        link = self.root / "link.json"
        link.symlink_to(real)
        error = cli_error({"op": "verify-output", "route_file": str(link),
                           "actual_path": str(self.root / "x")})
        self.assertIn("symlink", error)

    def test_missing_actual_path(self):
        self.create()
        context = self.bind()
        route = self.route(context=context)
        error = cli_error({"op": "verify-output", "route": route})
        self.assertIn("actual_path", error)

    def test_bound_actual_symlink_rejected(self):
        self.create()
        context = self.bind()
        route = self.route(context=context)
        outside = self.root / "outside.md"
        outside.write_text("secret")
        (Path(route["path"]).parent).mkdir(parents=True, exist_ok=True)
        Path(route["path"]).symlink_to(outside)
        result = self.verify(route=route, actual_path=route["path"])
        self.assertFalse(result["valid"])

    # --- MED-1: malformed context must be a clean exit-2 error, never a traceback ---

    def _bound_context(self):
        self.create()
        return self.bind()

    def test_malformed_context_root_missing_rejected(self):
        context = self._bound_context()
        stripped = dict(context)
        stripped.pop("root")
        error = cli_error({"op": "route", "kind": "research", "filename": "x.md", "context": stripped})
        self.assertIn("missing the root key", error)
        # verify-output with a route whose embedded context lacks root is also clean.
        route = self.route(context=context)
        route["context"].pop("root")
        error = cli_error({"op": "verify-output", "route": route, "actual_path": "/tmp/x"})
        self.assertIn("missing the root key", error)

    def test_malformed_context_root_type_rejected(self):
        context = self._bound_context()
        for bad in (123, ["a"], {"x": 1}, True):
            tampered = dict(context)
            tampered["root"] = bad
            error = cli_error({"op": "route", "kind": "research", "filename": "x.md", "context": tampered})
            self.assertIn("root must be", error)

    def test_malformed_context_root_relative_rejected(self):
        context = self._bound_context()
        context["root"] = "relative/path"
        error = cli_error({"op": "route", "kind": "research", "filename": "x.md", "context": context})
        self.assertIn("absolute", error)

    def test_malformed_context_op_rejected(self):
        context = self._bound_context()
        context["op"] = "list"
        error = cli_error({"op": "route", "kind": "research", "filename": "x.md", "context": context})
        self.assertIn("op = bind", error)

    def test_malformed_context_binding_type_rejected(self):
        context = self._bound_context()
        for bad in ("not-a-binding", 3, []):
            tampered = dict(context)
            tampered["binding"] = bad
            error = cli_error({"op": "route", "kind": "research", "filename": "x.md", "context": tampered})
            self.assertIn("binding must be null or an object", error)

    def test_malformed_context_none_binding_ok_with_root(self):
        # Explicit null binding + a valid root + fallback is a valid ordinary route.
        context = {"schema_version": 1, "op": "bind", "root": str(self.proj),
                   "workspace": str(self.proj), "active": None, "binding": None}
        route = self.route(context=context, fallback_output=str(self.root / "f.tmp"))
        self.assertEqual(route["mode"], "ordinary")

    # --- C1: bound verification revalidates under the shared lock ---

    def _load_module(self, name):
        spec = importlib.util.spec_from_file_location(name, str(CLI))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def _prepare_bound_route(self, content="ORIGINAL"):
        self.create()
        context = self.bind()
        route = self.route(context=context)
        cli({"op": "write", "binding": context["binding"], "kind": "research",
             "filename": "foo.md", "content": content})
        return context, route

    def test_bound_verify_rejects_replacement_after_revalidation(self):
        context, route = self._prepare_bound_route()
        spec_dir = Path(context["binding"]["spec_dir"])
        module = self._load_module("specs_probe_postread")
        original = module._verify_binding
        state = {"calls": 0}

        def swap_after_revalidation(binding):
            state["calls"] += 1
            result = original(binding)
            if state["calls"] == 2:
                # Replace the directory after the under-lock revalidation but
                # before the digest read, simulating a raw (non-cooperating) swap.
                shutil.rmtree(spec_dir)
                spec_dir.mkdir()
                (spec_dir / "research").mkdir(parents=True)
                (spec_dir / "research" / "foo.md").write_text("REPLACEMENT")
            return result

        module._verify_binding = swap_after_revalidation
        try:
            result = module.handle_request({"op": "verify-output", "route": route,
                                            "actual_path": route["path"]})
            self.assertFalse(result["valid"])
            self.assertIsNone(result["digest"])
            self.assertIn("binding changed during verification", result["reason"])
        finally:
            module._verify_binding = original

    def test_bound_verify_rejects_replacement_before_lock(self):
        context, route = self._prepare_bound_route()
        spec_dir = Path(context["binding"]["spec_dir"])
        module = self._load_module("specs_probe_prelock")
        original = module._verify_binding
        state = {"calls": 0}

        def swap_before_lock(binding):
            state["calls"] += 1
            result = original(binding)
            if state["calls"] == 1:
                shutil.rmtree(spec_dir)
                spec_dir.mkdir()
                (spec_dir / "research").mkdir(parents=True)
                (spec_dir / "research" / "foo.md").write_text("REPLACEMENT")
            return result

        module._verify_binding = swap_before_lock
        try:
            with self.assertRaises(module.SpecsError) as raised:
                module.handle_request({"op": "verify-output", "route": route,
                                       "actual_path": route["path"]})
            self.assertIn("no longer valid", str(raised.exception))
        finally:
            module._verify_binding = original

    def test_real_cli_churn_never_accepts_replacement(self):
        context, route = self._prepare_bound_route("ORIGINAL")
        spec_dir = Path(context["binding"]["spec_dir"])
        replacement = self.root / "replacement-dir"
        shutil.copytree(spec_dir, replacement)
        (replacement / "research" / "foo.md").write_text("REPLACEMENT")
        spare = self.root / "spare"
        stop = threading.Event()

        def toggler():
            flip = 0
            while not stop.is_set():
                try:
                    if flip % 2 == 0:
                        os.rename(spec_dir, spare)
                        os.rename(replacement, spec_dir)
                    else:
                        os.rename(spec_dir, replacement)
                        os.rename(spare, spec_dir)
                    flip += 1
                except OSError:
                    pass

        thread = threading.Thread(target=toggler, daemon=True)
        thread.start()
        replacement_digest = "sha256:" + hashlib.sha256(b"REPLACEMENT").hexdigest()
        try:
            for _ in range(120):
                result = run_cli({"op": "verify-output", "route": route,
                                  "actual_path": route["path"]})
                if result.returncode == 0:
                    data = json.loads(result.stdout)
                    self.assertNotEqual(data.get("digest"), replacement_digest,
                                        "verify-output must never accept replacement content")
                else:
                    self.assertEqual(result.returncode, 2)
        finally:
            stop.set()
            thread.join()
            time.sleep(0.05)
            # Restore the original spec directory for clean teardown.
            for _ in range(100):
                try:
                    if spec_dir.exists() and not spare.exists():
                        break
                    if spare.exists() and not spec_dir.exists():
                        os.rename(spare, spec_dir)
                    elif replacement.exists() and not spec_dir.exists():
                        os.rename(replacement, spec_dir)
                except OSError:
                    time.sleep(0.01)


    def _restore_spec_dir(self, spec_dir, spare, replacement):
        # Best-effort: put the original back at spec_dir and the replacement back
        # at its own name, so teardown is clean regardless of the injected race.
        for _ in range(200):
            try:
                if spec_dir.exists() and not spare.exists() and not replacement.exists():
                    return
                if not spec_dir.exists() and spare.exists():
                    os.rename(spare, spec_dir)
                elif not replacement.exists() and spec_dir.exists() and spare.exists():
                    os.rename(spec_dir, replacement)
                elif not spec_dir.exists() and replacement.exists():
                    os.rename(replacement, spec_dir)
            except OSError:
                time.sleep(0.005)
        time.sleep(0.02)

    def test_bound_verify_true_aba_reads_original(self):
        # True ABA: original renamed away, replacement occupies the expected path
        # for the read, original restored before the final named-path check. The
        # pinned directory descriptor must still read the ORIGINAL bytes.
        context, route = self._prepare_bound_route("ORIGINAL")
        spec_dir = Path(context["binding"]["spec_dir"])
        replacement = self.root / "replacement"
        shutil.copytree(spec_dir, replacement)
        (replacement / "research" / "foo.md").write_text("REPLACEMENT")
        spare = self.root / "spare"

        module = self._load_module("specs_probe_aba")
        original_digest = "sha256:" + hashlib.sha256(b"ORIGINAL").hexdigest()
        replacement_digest = "sha256:" + hashlib.sha256(b"REPLACEMENT").hexdigest()
        real_read = os.read
        injected = {"fired": False}

        def abaread(fd, n):
            if not injected["fired"]:
                injected["fired"] = True
                try:
                    os.rename(spec_dir, spare)
                    os.rename(replacement, spec_dir)
                except OSError:
                    pass
                data = real_read(fd, n)
                try:
                    os.rename(spec_dir, replacement)
                    os.rename(spare, spec_dir)
                except OSError:
                    pass
                return data
            return real_read(fd, n)

        os.read = abaread
        try:
            result = module.handle_request({"op": "verify-output", "route": route,
                                            "actual_path": route["path"]})
        finally:
            os.read = real_read
            self._restore_spec_dir(spec_dir, spare, replacement)

        self.assertTrue(result["valid"], result)
        self.assertEqual(result["digest"], original_digest)
        self.assertNotEqual(result["digest"], replacement_digest)

    def test_pinned_read_uses_saved_identity_not_refreshed_current(self):
        context, route = self._prepare_bound_route('ORIGINAL')
        binding = context['binding']
        spec_dir = Path(binding['spec_dir'])
        replacement = self.root / 'polluted-current'
        spare = self.root / 'original-spare'
        shutil.copytree(spec_dir, replacement)
        (replacement / 'research/foo.md').write_text('REPLACEMENT')
        current = dict(binding)
        info = replacement.stat()
        current['identity'] = {**binding['identity'], 'device': info.st_dev, 'inode': info.st_ino}
        module = self._load_module('specs_saved_identity')

        @contextmanager
        def stale_current(_binding):
            os.rename(spec_dir, spare)
            os.rename(replacement, spec_dir)
            try:
                yield spec_dir.parent, current
            finally:
                if spare.exists():
                    os.rename(spec_dir, replacement)
                    os.rename(spare, spec_dir)

        real_read = os.read

        def restore_before_final_check(fd, size):
            if spare.exists():
                os.rename(spec_dir, replacement)
                os.rename(spare, spec_dir)
            return real_read(fd, size)

        module._binding_lock = stale_current
        module.os.read = restore_before_final_check
        try:
            result = module.handle_request({'op': 'verify-output', 'route': route,
                                            'actual_path': route['path']})
        finally:
            module.os.read = real_read
        self.assertFalse(result['valid'], result)
        self.assertIsNone(result['digest'])

    def test_bound_verify_swap_before_anchor_rejected(self):
        # Replacement already occupying the named path when verification runs must
        # be rejected by the saved-identity check (never accepted as the original).
        context, route = self._prepare_bound_route("ORIGINAL")
        spec_dir = Path(context["binding"]["spec_dir"])
        replacement = self.root / "replacement"
        shutil.copytree(spec_dir, replacement)
        (replacement / "research" / "foo.md").write_text("REPLACEMENT")
        spare = self.root / "spare"
        os.rename(spec_dir, spare)
        os.rename(replacement, spec_dir)
        try:
            error = cli_error({"op": "verify-output", "route": route, "actual_path": route["path"]})
            self.assertIn("no longer valid", error)
        finally:
            self._restore_spec_dir(spec_dir, spare, replacement)

    def test_bound_verify_symlinked_subdir_rejected(self):
        context, route = self._prepare_bound_route()
        spec_dir = Path(context["binding"]["spec_dir"])
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "foo.md").write_text("REPLACEMENT")
        shutil.rmtree(spec_dir / "research")
        (spec_dir / "research").symlink_to(outside)
        result = self.verify(route=route, actual_path=route["path"])
        self.assertFalse(result["valid"])

    def test_ordinary_and_user_verify_unaffected(self):
        # Ordinary mode: route then write the fallback and verify a real digest.
        context = {"schema_version": 1, "op": "bind", "root": str(self.proj),
                   "workspace": str(self.proj), "active": None, "binding": None}
        fallback = self.root / "ordinary.md"
        route = self.route(context=context, kind="report", filename="r.md", fallback_output=str(fallback))
        self.assertEqual(route["mode"], "ordinary")
        fallback.write_text("ordinary content")
        result = self.verify(route=route, actual_path=str(fallback))
        self.assertTrue(result["valid"])
        self.assertEqual(result["digest"], "sha256:" + hashlib.sha256(b"ordinary content").hexdigest())

        # User mode: explicit path + quote overrides; verification reads it.
        target = self.root / "user.md"
        user = {"path": str(target), "quote": f"写到 {target}"}
        route = self.route(context=context, kind="report", filename="r.md", user_output=user)
        self.assertEqual(route["mode"], "user")
        target.write_text("user content")
        result = self.verify(route=route, actual_path=str(target))
        self.assertTrue(result["valid"])
        self.assertEqual(result["digest"], "sha256:" + hashlib.sha256(b"user content").hexdigest())


if __name__ == "__main__":
    unittest.main()
