from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import agent_role_skills as sk


def sha(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


class RoleSkillTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.home = self.tmp / "home"
        self.roots = [self.tmp / "cli-skills", self.tmp / "shared-skills"]
        self.src = self.tmp / "repo" / "skills"
        for root in self.roots:
            root.mkdir(parents=True)
        (self.src / "research").mkdir(parents=True)
        (self.src / "research" / "SKILL.md").write_text("# research\nmethod body\n", encoding="utf-8")
        # Repo-style deployment: the installed entry is a symlink to the source directory.
        (self.roots[0] / "research").symlink_to(self.src / "research", target_is_directory=True)
        (self.roots[1] / "research").mkdir()
        (self.roots[1] / "research" / "SKILL.md").write_text("# other version\n", encoding="utf-8")
        patcher = mock.patch.dict(os.environ, {"HOME": str(self.home), "TRAE_HOME": str(self.tmp / "trae-home")})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_exact_lookup_returns_path_digest_and_on_disk_proof_only(self):
        out = sk.resolve_skills(["research"], self.roots)
        entry = out["skills"][0]
        self.assertEqual(entry["path"], str(self.roots[0] / "research" / "SKILL.md"))
        self.assertEqual(entry["canonical_path"], str(self.src / "research" / "SKILL.md"))
        self.assertEqual(entry["digest"], sha(b"# research\nmethod body\n"))
        self.assertEqual((entry["proof"], out["status"]), ("readable_on_disk", "readable_on_disk"))
        serialized = json.dumps(out)
        self.assertEqual(set(entry), {"name", "path", "canonical_path", "digest", "bytes", "root",
                                      "also_found_in_roots", "proof"})
        for claim in ("loaded", "enabled", "supported", "installed", "\"version\"", "skill_version"):
            self.assertNotIn(claim, serialized)

    def test_empty_selection_is_allowed_and_needs_no_root(self):
        out = sk.resolve_skills([], None, None)
        self.assertEqual((out["skills"], out["roots"], out["runtime"]), ([], [], None))

    def test_missing_skill_is_an_actionable_error(self):
        with self.assertRaisesRegex(sk.SkillError, "skill 'tdd' not found in any trusted root.*cli-skills"):
            sk.resolve_skills(["tdd"], self.roots)

    def test_broken_symlink_in_first_root_is_an_error_not_a_fallback(self):
        (self.roots[0] / "research").unlink()
        (self.roots[0] / "research").symlink_to(self.tmp / "nowhere")
        with self.assertRaisesRegex(sk.SkillError, "missing or unreadable"):
            sk.resolve_skills(["research"], self.roots)
        (self.roots[0] / "research").unlink()
        (self.roots[0] / "research").mkdir()  # present but incomplete
        with self.assertRaisesRegex(sk.SkillError, "missing or unreadable"):
            sk.resolve_skills(["research"], self.roots)

    def test_root_precedence_is_deterministic_and_records_alternatives(self):
        first = sk.resolve_skills(["research"], self.roots)["skills"][0]
        second = sk.resolve_skills(["research"], list(reversed(self.roots)))["skills"][0]
        self.assertEqual((first["root"], first["also_found_in_roots"]),
                         (str(self.roots[0]), [str(self.roots[1])]))
        self.assertEqual((second["root"], second["digest"]), (str(self.roots[1]), sha(b"# other version\n")))
        self.assertNotEqual(first["digest"], second["digest"])

    def test_identical_canonical_references_are_deduplicated(self):
        (self.roots[0] / "research-alias").symlink_to(self.src / "research", target_is_directory=True)
        out = sk.resolve_skills(["research", "research", "research-alias"], self.roots)
        self.assertEqual([s["name"] for s in out["skills"]], ["research"])
        self.assertEqual(out["deduplicated"], [{"name": "research-alias", "same_as": "research"}])

    def test_invalid_utf8_oversize_and_nonregular_files_are_rejected(self):
        bad = self.roots[0] / "bad"
        bad.mkdir()
        (bad / "SKILL.md").write_bytes(b"\xff\xfe\x00bad")
        with self.assertRaisesRegex(sk.SkillError, "not valid UTF-8"):
            sk.resolve_skills(["bad"], self.roots)
        (bad / "SKILL.md").unlink()
        (bad / "SKILL.md").mkdir()
        with self.assertRaisesRegex(sk.SkillError, "not a regular file"):
            sk.resolve_skills(["bad"], self.roots)
        (bad / "SKILL.md").rmdir()
        (bad / "SKILL.md").write_bytes(b"x" * (sk.MAX_SKILL_BYTES + 1))
        with self.assertRaisesRegex(sk.SkillError, "exceeds"):
            sk.resolve_skills(["bad"], self.roots)

    def test_read_is_bounded_before_allocation(self):
        real_open = Path.open
        sizes = []

        class Spy:
            def __init__(self, stream):
                self.stream = stream

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return self.stream.__exit__(*args)

            def read(self, size=-1):
                sizes.append(size)
                return self.stream.read(size)

        with mock.patch.object(Path, "open", lambda self, *a, **k: Spy(real_open(self, *a, **k))):
            sk.resolve_skills(["research"], self.roots)
        self.assertEqual(sizes, [sk.MAX_SKILL_BYTES + 1])
        sizes.clear()
        big = self.roots[0] / "big"
        big.mkdir()
        (big / "SKILL.md").write_bytes(b"x" * (sk.MAX_SKILL_BYTES + 1))
        with mock.patch.object(Path, "open", lambda self, *a, **k: Spy(real_open(self, *a, **k))):
            with self.assertRaises(sk.SkillError):
                sk.resolve_skills(["big"], self.roots)
        self.assertEqual(sizes, [])  # rejected by stat before any read

    def test_name_syntax_rejects_traversal(self):
        for name in ("../research", "/etc/passwd", "a/b", "", "has space", "x" * 65, "-leading", 5, None):
            with self.subTest(name=name), self.assertRaises(sk.SkillError):
                sk.resolve_skills([name], self.roots)
        with self.assertRaises(sk.SkillError):
            sk.resolve_skills(["ok"] * (sk.MAX_SKILLS + 1), self.roots)
        with self.assertRaises(sk.SkillError):
            sk.resolve_skills("research", self.roots)

    def test_default_roots_honor_trae_home_then_shared_dir(self):
        (self.tmp / "trae-home" / "skills" / "research").mkdir(parents=True)
        (self.tmp / "trae-home" / "skills" / "research" / "SKILL.md").write_text("cli copy", encoding="utf-8")
        (self.home / ".agents" / "skills" / "research").mkdir(parents=True)
        (self.home / ".agents" / "skills" / "research" / "SKILL.md").write_text("shared copy", encoding="utf-8")
        out = sk.resolve_skills(["research"], runtime="traex")
        self.assertEqual(out["roots"], [str(self.tmp / "trae-home" / "skills"), str(self.home / ".agents" / "skills")])
        self.assertEqual(out["skills"][0]["digest"], sha(b"cli copy"))
        self.assertEqual(out["skills"][0]["also_found_in_roots"], [str(self.home / ".agents" / "skills")])
        claude = sk.default_roots("claude-code")
        self.assertEqual(claude, [self.home / ".claude" / "skills", self.home / ".agents" / "skills"])

    def test_codex_and_claude_roots_honor_their_cli_configuration(self):
        with mock.patch.dict("os.environ", {"CODEX_HOME": str(self.tmp / "codex"), "CLAUDE_CONFIG_DIR": str(self.tmp / "claude")}):
            self.assertEqual(sk.default_roots("codex")[0], self.tmp / "codex/skills")
            self.assertEqual(sk.default_roots("claude")[0], self.tmp / "claude/skills")

    def test_unsupported_or_missing_runtime_needs_explicit_roots(self):
        with self.assertRaisesRegex(sk.SkillError, "unsupported runtime 'hermes'"):
            sk.resolve_skills(["research"], runtime="hermes")
        with self.assertRaisesRegex(sk.SkillError, "runtime is required"):
            sk.resolve_skills(["research"])
        with self.assertRaisesRegex(sk.SkillError, "must be absolute"):
            sk.resolve_skills(["research"], ["relative/root"])
        self.assertEqual(sk.resolve_skills(["research"], runtime="codex", roots=self.roots)["skills"][0]["name"],
                         "research")

    def test_malformed_role_json_metadata_is_a_skill_error_not_a_traceback(self):
        for bad in ({"agent": ["traex"]}, {"agent": 5}, {"agent": {"a": 1}}):
            with self.subTest(bad=bad), self.assertRaisesRegex(sk.SkillError, "must be a string"):
                sk._role_runtime(bad)
        for bad in ({"skills": "research"}, {}, {"skills": None}, {"skills": {"a": 1}}):
            with self.subTest(bad=bad), self.assertRaisesRegex(sk.SkillError, "no skills list"):
                sk._role_skills(bad)
        for bad in (["traex"], {"a": 1}, 5, True, b"traex"):
            with self.subTest(runtime=bad), self.assertRaisesRegex(sk.SkillError, "unsupported runtime"):
                sk.default_roots(bad)
            with self.subTest(roots=bad), self.assertRaises(sk.SkillError):
                sk.resolve_skills(["research"], runtime=bad)
        with self.assertRaisesRegex(sk.SkillError, "must be a path"):
            sk.resolve_skills(["research"], [5])
        with self.assertRaisesRegex(sk.SkillError, "must be a path"):
            sk.resolve_skills(["research"], [None])
        for bad in ({"skills": ["research"], "agent": ["traex"]},
                    {"skills": ["research"], "agent": 7}, {"skills": "research"}):
            err = io.StringIO()
            with mock.patch("sys.stderr", err), mock.patch("sys.stdin", io.StringIO(json.dumps(bad))):
                code = sk.main(["resolve", "--role-json", "-", "--root", str(self.roots[0])])
            self.assertEqual((code, "Traceback" in err.getvalue()), (2, False), bad)
            self.assertIn("error", json.loads(err.getvalue()))
        # A missing agent is fine when explicit roots or --runtime are given.
        out = io.StringIO()
        with mock.patch("sys.stdout", out), mock.patch("sys.stdin", io.StringIO(json.dumps({"skills": ["research"]}))):
            code = sk.main(["resolve", "--role-json", "-", "--root", str(self.roots[0])])
        self.assertEqual((code, json.loads(out.getvalue())["skills"][0]["name"]), (0, "research"))

    def test_cli_is_read_only_json_and_reports_errors(self):
        def run(*argv, stdin=None):
            out, err = io.StringIO(), io.StringIO()
            with mock.patch("sys.stdout", out), mock.patch("sys.stderr", err), mock.patch("sys.stdin", io.StringIO(stdin or "")):
                code = sk.main(["resolve", *argv])
            return code, json.loads(out.getvalue() or "null"), json.loads(err.getvalue() or "null")

        (self.tmp / "trae-home" / "skills" / "research").mkdir(parents=True)
        (self.tmp / "trae-home" / "skills" / "research" / "SKILL.md").write_text("cli copy", encoding="utf-8")
        before = {p: p.read_bytes() for p in self.tmp.rglob("*") if p.is_file() and not p.is_symlink()}
        code, out, _ = run("--root", str(self.roots[0]), "--skill", "research")
        self.assertEqual((code, out["skills"][0]["name"], out["status"]), (0, "research", "readable_on_disk"))
        code, out, _ = run("--skill", "research", "--runtime", "traex")
        self.assertEqual((code, out["skills"][0]["digest"]), (0, sha(b"cli copy")))
        role_json = json.dumps({"role": "research", "skills": ["research"], "agent": "traex"})
        code, out, _ = run("--role-json", "-", stdin=role_json)
        self.assertEqual((code, out["runtime"], out["skills"][0]["name"]), (0, "traex", "research"))
        code, _, err = run("--root", str(self.roots[0]), "--skill", "nope")
        self.assertEqual((code, "not found" in err["error"]), (2, True))
        code, _, err = run("--role-json", "-", stdin="{not json")
        self.assertEqual(code, 2)
        after = {p: p.read_bytes() for p in self.tmp.rglob("*") if p.is_file() and not p.is_symlink()}
        self.assertEqual(before, after)
        with mock.patch("subprocess.run", side_effect=AssertionError("must not spawn")), \
                mock.patch("subprocess.Popen", side_effect=AssertionError("must not spawn")):
            self.assertEqual(sk.main(["resolve", "--root", str(self.roots[0]), "--skill", "research"]), 0)


if __name__ == "__main__":
    unittest.main()
