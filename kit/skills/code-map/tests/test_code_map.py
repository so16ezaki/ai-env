"""code-map スキルのスクリプト（verify / mutate / render）のテスト。

実行: python -B -m unittest discover -s kit/skills/code-map/tests -v
fixture は毎回一時フォルダに複製してから使い、元の fixture は書き換えない。
"""
from __future__ import annotations

import copy
import html.parser
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
FIXTURE = os.path.join(HERE, "fixture", "calc_project")
sys.path.insert(0, SCRIPTS)

import verify_map  # noqa: E402
import mutate_map  # noqa: E402
import render_map  # noqa: E402

# 「説明が意味的に正しい」と受け取れる言い回し（どの出力にも現れてはならない）
FORBIDDEN = [
    "説明は正しい", "説明が正しい", "意味的に正しい", "意味も正しい", "内容は正しい",
    "正しいことを確認", "正しさを確認しました", "説明を検証しました", "意味を検証しました",
    "semantically correct", "explanation is correct", "verified explanation",
]
MECHANICAL_KINDS = ["line_shift", "text_change", "missing_file", "hash_change",
                    "edge_retarget", "symbol_change", "flow_swap", "node_delete"]
SEMANTIC_KINDS = ["role_swap", "why_swap"]
UNDETECTABLE_LABEL = "検出不可：独立レビューが必要"


def run_script(name, *args, cwd=None):
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    proc = subprocess.run([sys.executable, "-B", os.path.join(SCRIPTS, name), *args],
                          capture_output=True, cwd=cwd, env=env)
    return proc.returncode, proc.stdout.decode("utf-8"), proc.stderr.decode("utf-8")


class FixtureCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="codemap_test_")
        self.root = os.path.join(self.tmp, "proj")
        shutil.copytree(FIXTURE, self.root)
        self.map_path = os.path.join(self.root, "codemap.json")
        with open(self.map_path, encoding="utf-8") as fh:
            self.cmap = json.load(fh)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_map(self, cmap, name="codemap.json"):
        path = os.path.join(self.root, name)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(cmap, fh, ensure_ascii=False)
        return path

    def verify(self, cmap=None, **kw):
        return verify_map.verify(self.cmap if cmap is None else cmap, self.root, **kw)

    def codes(self, rep):
        return {e["code"] for e in rep["errors"]}

    def assertNoForbidden(self, text):
        for phrase in FORBIDDEN:
            self.assertNotIn(phrase, text)


# ------------------------------------------------------------------ verify
class VerifyFixtureTest(FixtureCase):
    def test_fixture_passes(self):
        rep = self.verify()
        self.assertEqual(rep["errors"], [], rep["errors"])
        self.assertTrue(rep["mechanical_ok"])
        self.assertEqual(rep["warnings"], [])
        self.assertEqual(rep["coverage"]["percent"], 100.0)
        self.assertEqual(rep["coverage"]["excluded"], 1)  # tools/bench.py
        self.assertTrue(all(v == "ok" for v in rep["cites"].values()))

    def test_cli_pass_never_claims_semantic_correctness(self):
        code, out, _ = run_script("verify_map.py", self.map_path, "--root", self.root)
        self.assertEqual(code, 0)
        self.assertIn("機械照合で誤りなし", out)
        self.assertIn("意味は照合しておらず、未検証", out)
        self.assertIn("AIの説明・意味は未検証", out)
        self.assertNoForbidden(out)

    def test_cli_fail_never_claims_semantic_correctness(self):
        self.cmap["nodes"][0]["evidence"][0]["line"] += 1
        path = self.write_map(self.cmap)
        code, out, _ = run_script("verify_map.py", path, "--root", self.root)
        self.assertEqual(code, 1)
        self.assertIn("未検証", out)
        self.assertNoForbidden(out)

    def test_json_output_marks_semantics_unverified(self):
        for cmap in (self.cmap, {"schema": 1}):
            path = self.write_map(cmap, "m.json")
            code, out, _ = run_script("verify_map.py", path, "--root", self.root, "--json")
            rep = json.loads(out)
            self.assertEqual(rep["semantic"], "unverified")
            self.assertIn("mechanical_ok", rep)
            self.assertNotIn("ok", rep)  # 曖昧な「ok」キーは使わない
            self.assertNoForbidden(out)
            self.assertEqual(code, 0 if cmap is self.cmap else 1)

    def test_usage_errors_exit_2(self):
        self.assertEqual(run_script("verify_map.py", self.map_path)[0], 2)  # --root なし
        self.assertEqual(run_script("verify_map.py", "nope.json", "--root", self.root)[0], 2)
        self.assertEqual(run_script("verify_map.py", self.map_path, "--root", os.path.join(self.tmp, "x"))[0], 2)

    def test_invalid_json_is_error_not_crash(self):
        path = os.path.join(self.root, "bad.json")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        code, out, _ = run_script("verify_map.py", path, "--root", self.root)
        self.assertEqual(code, 1)
        self.assertIn("json_invalid", out)

    def test_malformed_structures_do_not_raise(self):
        for bad in ([], {"nodes": "x"}, {"nodes": [1, None]}, {"edges": [{"use": 3}]},
                    {"flows": [{"steps": [None]}]}, {"predictions": [{"check": "x"}]},
                    {"files": {"a.py": 3}}, {"nodes": [{"id": "a", "files": "a.py"}]}):
            rep = verify_map.verify(bad, self.root)
            self.assertFalse(rep["mechanical_ok"])

    def test_hash_helper(self):
        code, out, _ = run_script("verify_map.py", "--root", self.root, "--hash", "cli.py")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["cli.py"], self.cmap["files"]["cli.py"])
        self.assertEqual(run_script("verify_map.py", "--root", self.root, "--hash", "../x.py")[0], 1)


class VerifyRulesTest(FixtureCase):
    def test_line_shift_and_text_change(self):
        m = copy.deepcopy(self.cmap)
        m["nodes"][1]["evidence"][0]["line"] += 1
        self.assertIn("cite_mismatch", self.codes(self.verify(m)))
        m = copy.deepcopy(self.cmap)
        m["nodes"][1]["evidence"][0]["text"] = 'return f"{expression} == {value}"'
        self.assertIn("cite_mismatch", self.codes(self.verify(m)))

    def test_whitespace_around_text_is_ignored(self):
        self.cmap["nodes"][0]["evidence"][0]["text"] = "   def main(argv):\t"
        self.assertTrue(self.verify()["mechanical_ok"])

    def test_blank_or_symbol_only_lines_are_rejected(self):
        with open(os.path.join(self.root, "cli.py"), encoding="utf-8") as fh:
            lines = fh.read().split("\n")
        blank = lines.index("") + 1
        self.cmap["nodes"][0]["evidence"].append({"path": "cli.py", "line": blank, "text": ""})
        rep = self.verify()
        self.assertIn("cite_trivial", self.codes(rep))
        # 記号だけの行
        with open(os.path.join(self.root, "cli.py"), "a", encoding="utf-8") as fh:
            fh.write("# ---\n")
        with open(os.path.join(self.root, "cli.py"), "rb") as fh:
            data = fh.read()
        self.cmap["files"]["cli.py"] = verify_map.hash_bytes(data)
        n = len(data.split(b"\n")) - 1
        self.cmap["nodes"][0]["evidence"] = [self.cmap["nodes"][0]["evidence"][0],
                                             {"path": "cli.py", "line": n, "text": "# ---"}]
        self.assertEqual({e["code"] for e in self.verify()["errors"]}, {"cite_trivial"})

    def test_hash_mismatch_and_missing_file(self):
        self.cmap["files"]["cli.py"] = "0" * 64
        self.assertIn("hash_mismatch", self.codes(self.verify()))
        m = copy.deepcopy(self.cmap)
        m["files"]["ghost.py"] = "0" * 64
        self.assertIn("file_missing", self.codes(self.verify(m)))

    def test_edited_source_is_detected_by_hash(self):
        with open(os.path.join(self.root, "tokenizer.py"), "a", encoding="utf-8") as fh:
            fh.write("# 追記\n")
        self.assertIn("hash_mismatch", self.codes(self.verify()))

    def test_duplicate_and_unknown_ids(self):
        m = copy.deepcopy(self.cmap)
        m["nodes"].append(copy.deepcopy(m["nodes"][0]))
        self.assertIn("duplicate_id", self.codes(self.verify(m)))
        m = copy.deepcopy(self.cmap)
        m["edges"][0]["to"] = "nowhere"
        self.assertIn("unknown_ref", self.codes(self.verify(m)))
        m = copy.deepcopy(self.cmap)
        m["flows"][0]["steps"][0]["node"] = "nowhere"
        self.assertIn("unknown_ref", self.codes(self.verify(m)))

    def test_node_evidence_must_be_in_own_files(self):
        self.cmap["nodes"][0]["evidence"].append(copy.deepcopy(self.cmap["nodes"][2]["evidence"][0]))
        self.assertIn("evidence_outside_node", self.codes(self.verify()))

    def test_edge_use_and_def_must_be_in_endpoint_files(self):
        m = copy.deepcopy(self.cmap)
        m["edges"][0]["from"], m["edges"][0]["to"] = m["edges"][0]["to"], m["edges"][0]["from"]
        codes = self.codes(self.verify(m))
        self.assertIn("edge_use_outside", codes)
        self.assertIn("edge_def_outside", codes)

    def test_symbol_must_appear_as_word(self):
        m = copy.deepcopy(self.cmap)
        m["edges"][2]["symbol"] = "tokeniz"  # 部分一致だけでは不可
        self.assertIn("symbol_missing", self.codes(self.verify(m)))
        m["edges"][2]["symbol"] = "tokenizer"  # use 行にない
        self.assertIn("symbol_missing", self.codes(self.verify(m)))
        self.assertTrue(verify_map.word_in("tokenize", "tokens = tokenize(expression)"))
        self.assertFalse(verify_map.word_in("token", "tokens = tokenize(expression)"))

    def test_flow_steps_need_edge_either_direction(self):
        steps = self.cmap["flows"][0]["steps"]
        steps.insert(0, copy.deepcopy(steps[1]))  # report → cli は逆向きの edge で可
        self.assertTrue(self.verify()["mechanical_ok"])
        steps.insert(0, copy.deepcopy(steps[-1]))  # tokenizer → report は edge なし
        rep = self.verify()
        self.assertEqual(self.codes(rep), {"flow_gap"})

    def test_same_node_consecutive_steps_are_fine(self):
        steps = self.cmap["flows"][0]["steps"]
        steps.insert(1, copy.deepcopy(steps[0]))
        self.assertTrue(self.verify()["mechanical_ok"])

    def test_unknowns_required_and_empty_warns(self):
        m = copy.deepcopy(self.cmap)
        del m["unknowns"]
        self.assertIn("field_missing", self.codes(self.verify(m)))
        m["unknowns"] = []
        rep = self.verify(m)
        self.assertTrue(rep["mechanical_ok"])
        self.assertIn("unknowns_empty", {w["code"] for w in rep["warnings"]})

    def test_coverage_warning_and_min_coverage(self):
        os.makedirs(os.path.join(self.root, "extra"))
        with open(os.path.join(self.root, "extra", "plugin.py"), "w", encoding="utf-8") as fh:
            fh.write("x = 1\n")
        os.makedirs(os.path.join(self.root, "node_modules", "dep"))
        with open(os.path.join(self.root, "node_modules", "dep", "i.js"), "w", encoding="utf-8") as fh:
            fh.write("1\n")
        rep = self.verify()
        self.assertTrue(rep["mechanical_ok"])
        self.assertEqual(rep["coverage"]["uncovered"], ["extra/plugin.py"])
        self.assertIn("uncovered", {w["code"] for w in rep["warnings"]})
        self.assertEqual(rep["coverage"]["percent"], 80.0)
        self.assertTrue(self.verify(min_coverage=80)["mechanical_ok"])
        self.assertIn("coverage_below", self.codes(self.verify(min_coverage=90)))
        code, _, _ = run_script("verify_map.py", self.map_path, "--root", self.root, "--min-coverage", "90")
        self.assertEqual(code, 1)

    def test_glob(self):
        g = verify_map.glob_to_regex
        self.assertTrue(g("tests/**").match("tests/a/b.py"))
        self.assertTrue(g("**/gen_*.py").match("gen_a.py"))
        self.assertTrue(g("**/gen_*.py").match("x/y/gen_a.py"))
        self.assertFalse(g("*.py").match("x/a.py"))
        self.assertTrue(g("tools/").match("tools/bench.py"))


class PathTraversalTest(FixtureCase):
    BAD = ["../secret.py", "a/../../secret.py", "..\\secret.py", "/etc/passwd",
           "C:/Windows/win.ini", "C:secret.py", "\\\\server\\share\\x.py", "./cli.py", "cli.py:stream"]

    def setUp(self):
        super().setUp()
        with open(os.path.join(self.tmp, "secret.py"), "w", encoding="utf-8") as fh:
            fh.write("TOKEN = 'secret-value-123'\n")

    def test_check_rel_path_rejects(self):
        for p in self.BAD:
            self.assertIsNotNone(verify_map.check_rel_path(p), p)
        self.assertIsNone(verify_map.check_rel_path("src/a.py"))

    def test_traversal_rejected_everywhere(self):
        secret = {"path": "../secret.py", "line": 1, "text": "TOKEN = 'secret-value-123'"}
        for where in ("files", "node_files", "cite", "edge"):
            m = copy.deepcopy(self.cmap)
            if where == "files":
                m["files"]["../secret.py"] = "0" * 64
            elif where == "node_files":
                m["nodes"][0]["files"].append("../secret.py")
            elif where == "cite":
                m["nodes"][0]["evidence"].append(secret)
            else:
                m["edges"][0]["use"] = secret
            rep = self.verify(m)
            self.assertIn("path_invalid", self.codes(rep), where)
            self.assertNotIn("secret-value-123", json.dumps(rep, ensure_ascii=False))

    def test_every_bad_form_rejected_in_cite(self):
        for p in self.BAD:
            m = copy.deepcopy(self.cmap)
            m["nodes"][0]["evidence"] = [{"path": p, "line": 1, "text": "x = 1"}]
            self.assertIn("path_invalid", self.codes(self.verify(m)), p)

    def test_symlink_outside_root_rejected(self):
        link = os.path.join(self.root, "link.py")
        try:
            os.symlink(os.path.join(self.tmp, "secret.py"), link)
        except (OSError, NotImplementedError):
            self.skipTest("このOS/権限ではシンボリックリンクを作れません")
        self.cmap["files"]["link.py"] = "0" * 64
        self.assertIn("path_invalid", self.codes(self.verify()))

    def test_render_never_reads_outside_root(self):
        self.cmap["nodes"][0]["evidence"].append(
            {"path": "../secret.py", "line": 1, "text": "TOKEN = 'secret-value-123'"})
        out = os.path.join(self.tmp, "out.html")
        render_map.render_file(self.write_map(self.cmap), self.root, out)
        with open(out, encoding="utf-8") as fh:
            page = fh.read()
        self.assertNotIn("secret-value-123", page.replace("TOKEN = &#x27;secret-value-123&#x27;", ""))
        self.assertIn('id="verify-failed"', page)


class LineEndingTest(FixtureCase):
    def convert(self, transform):
        for name in os.listdir(self.root):
            if name.endswith(".py"):
                path = os.path.join(self.root, name)
                with open(path, "rb") as fh:
                    data = fh.read()
                with open(path, "wb") as fh:
                    fh.write(transform(data))

    def test_crlf_working_copy_verifies_same_as_lf(self):
        lf = self.verify()
        self.convert(lambda d: d.replace(b"\n", b"\r\n"))
        with open(os.path.join(self.root, "cli.py"), "rb") as fh:
            self.assertIn(b"\r\n", fh.read())
        crlf = self.verify()
        self.assertTrue(crlf["mechanical_ok"], crlf["errors"])
        self.assertEqual(lf["cites"], crlf["cites"])
        self.assertEqual(lf["errors"], crlf["errors"])
        self.assertEqual(lf["warnings"], crlf["warnings"])

    def test_bom_and_cr_only(self):
        self.convert(lambda d: b"\xef\xbb\xbf" + d.replace(b"\n", b"\r"))
        self.assertTrue(self.verify()["mechanical_ok"])

    def test_formfeed_does_not_shift_lines(self):
        data = b"x = 1\n# \x0c page\ndef f():\n    return 1\n"
        self.assertEqual(verify_map.split_lines(data)[2], "def f():")


class EncodingTest(unittest.TestCase):
    def test_shift_jis_source(self):
        data = "int a; /* 監視 */\r\nint b; /* 表示 */\r\n".encode("cp932")
        self.assertEqual(verify_map.split_lines(data)[:2], ["int a; /* 監視 */", "int b; /* 表示 */"])


class RunChecksTest(FixtureCase):
    def sentinel_map(self):
        m = copy.deepcopy(self.cmap)
        m["predictions"].append({
            "question": "q", "answer": "a",
            "check": {"cmd": ["python", "-c", "open('RAN.txt','w').write('1'); print('済み')"], "expect": "済み"},
            "evidence": []})
        return m

    def sentinel(self):
        return os.path.exists(os.path.join(self.root, "RAN.txt"))

    def test_not_run_without_flag(self):
        path = self.write_map(self.sentinel_map())
        code, out, _ = run_script("verify_map.py", path, "--root", self.root)
        self.assertEqual(code, 0)
        self.assertIn("未実行", out)
        self.assertFalse(self.sentinel())
        rep = verify_map.verify(self.sentinel_map(), self.root)
        self.assertEqual({p["status"] for p in rep["predictions"]}, {"not_run"})
        mutate_map.run_mutations(self.sentinel_map(), self.root, seed=0)
        self.assertFalse(self.sentinel())
        render_map.render_file(path, self.root, os.path.join(self.tmp, "o.html"))
        self.assertFalse(self.sentinel())
        run_script("mutate_map.py", path, "--root", self.root)
        run_script("render_map.py", path, "--root", self.root, "-o", os.path.join(self.tmp, "p.html"))
        self.assertFalse(self.sentinel())

    def test_run_with_flag(self):
        path = self.write_map(self.sentinel_map())
        code, out, _ = run_script("verify_map.py", path, "--root", self.root, "--run-checks", "--json")
        rep = json.loads(out)
        self.assertEqual(code, 0, rep["errors"])
        self.assertTrue(self.sentinel())  # root を作業フォルダとして実行された
        self.assertEqual([p["status"] for p in rep["predictions"]], ["pass", "pass", "pass"])

    def test_failed_and_timeout_checks_are_errors(self):
        m = copy.deepcopy(self.cmap)
        m["predictions"][0]["check"]["expect"] = "1+2*3 = 9"
        rep = self.verify(m, run_checks=True)
        self.assertIn("check_failed", self.codes(rep))
        m = copy.deepcopy(self.cmap)
        m["predictions"][0]["check"]["cmd"] = ["python", "-c", "import time; time.sleep(5)"]
        rep = self.verify(m, run_checks=True, timeout=0.5)
        self.assertIn("check_timeout", self.codes(rep))

    def test_check_may_be_omitted(self):
        m = copy.deepcopy(self.cmap)
        del m["predictions"][0]["check"]
        rep = self.verify(m, run_checks=True)
        self.assertTrue(rep["mechanical_ok"], rep["errors"])
        self.assertEqual(rep["predictions"][0]["status"], "not_run")
        out = os.path.join(self.tmp, "nocheck.html")
        render_map.render_file(self.write_map(m), self.root, out)
        with open(out, encoding="utf-8") as f:
            self.assertIn("確認コマンドなし", f.read())

    def test_dynamic_edge_is_flagged_not_hidden(self):
        m = copy.deepcopy(self.cmap)
        m["edges"][0]["dynamic"] = True
        del m["edges"][0]["symbol"]
        rep = self.verify(m)
        self.assertTrue(rep["mechanical_ok"], rep["errors"])
        self.assertIn("edge_dynamic", [w["code"] for w in rep["warnings"]])
        m["edges"][0]["use"]["line"] += 1  # 動的でも行の照合は省かない
        self.assertFalse(self.verify(m)["mechanical_ok"])

    def test_no_shell(self):
        m = copy.deepcopy(self.cmap)
        m["predictions"][0]["check"] = {"cmd": ["echo hi && echo there"], "expect": "hi"}
        rep = self.verify(m, run_checks=True)
        self.assertFalse(rep["mechanical_ok"])  # shell なしでは1語のコマンド名として扱われ失敗する


# ------------------------------------------------------------------ mutate
class MutateTest(FixtureCase):
    def test_every_mechanical_kind_is_caught(self):
        for seed in range(8):
            res = mutate_map.run_mutations(self.cmap, self.root, seed=seed)
            by_kind = {r["kind"]: r for r in res["results"]}
            for kind in MECHANICAL_KINDS:
                self.assertIn(kind, by_kind)
                self.assertEqual(by_kind[kind]["outcome"], "caught", (seed, by_kind[kind]))
            self.assertTrue(res["all_mechanical_caught"])

    def test_each_mutation_actually_changes_the_map(self):
        res = mutate_map.run_mutations(self.cmap, self.root, seed=3)
        for r in res["results"]:
            self.assertTrue(r["description"], r)

    def test_semantic_kind_reported_undetectable_not_hidden(self):
        res = mutate_map.run_mutations(self.cmap, self.root, seed=1)
        sem = [r for r in res["results"] if r["kind"] in SEMANTIC_KINDS]
        self.assertEqual(sorted(r["kind"] for r in sem), sorted(SEMANTIC_KINDS))
        for r in sem:
            self.assertEqual(r["outcome"], "undetectable")
            self.assertEqual(r["label"], UNDETECTABLE_LABEL)
            self.assertEqual(r["verify_errors"], 0)  # verify は意味の誤りを見つけられない（隠していない）
        code, out, _ = run_script("mutate_map.py", self.map_path, "--root", self.root, "--seed", "1")
        self.assertEqual(code, 0)
        self.assertIn(UNDETECTABLE_LABEL, out)
        self.assertNoForbidden(out)
        code, out, _ = run_script("mutate_map.py", self.map_path, "--root", self.root, "--json")
        data = json.loads(out)
        self.assertEqual([r["label"] for r in data["results"] if r["kind"] in SEMANTIC_KINDS],
                         [UNDETECTABLE_LABEL] * len(SEMANTIC_KINDS))

    def test_refuses_when_original_fails(self):
        self.cmap["files"]["cli.py"] = "0" * 64
        path = self.write_map(self.cmap)
        code, out, err = run_script("mutate_map.py", path, "--root", self.root)
        self.assertEqual(code, 1)
        self.assertIn("元の地図が機械照合で不合格", out + err)
        self.assertNotIn("行ずれ", out)

    def test_miss_is_reported_honestly(self):
        # 2段だけの flow では入れ替えても edge があり続けるので、見逃しとして報告されるべき
        self.cmap["flows"][0]["steps"] = self.cmap["flows"][0]["steps"][:2]
        res = mutate_map.run_mutations(self.cmap, self.root, seed=0)
        flow = [r for r in res["results"] if r["kind"] == "flow_swap"][0]
        self.assertEqual(flow["outcome"], "missed")
        self.assertFalse(res["all_mechanical_caught"])
        code, out, _ = run_script("mutate_map.py", self.write_map(self.cmap), "--root", self.root)
        self.assertEqual(code, 1)
        self.assertIn("見逃し", out)

    def test_input_map_not_modified(self):
        before = json.dumps(self.cmap, sort_keys=True)
        mutate_map.run_mutations(self.cmap, self.root, seed=5)
        self.assertEqual(before, json.dumps(self.cmap, sort_keys=True))


# ------------------------------------------------------------------ render
class _Collector(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.scripts, self.code_text, self.ids = [], [], [], {}
        self.details_text, self._script = [], None
        self.urls = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.stack.append((tag, a))
        if "id" in a:
            self.ids[a["id"]] = (tag, a)
        if tag == "script":
            self._script = []
            self.scripts.append((a, self._script))
        for k, v in attrs:
            if k in ("src", "href", "action", "srcset", "xlink:href") and v:
                self.urls.append(v)

    def handle_endtag(self, tag):
        while self.stack:
            t, _ = self.stack.pop()
            if t == tag:
                break
        if tag == "script":
            self._script = None

    def handle_data(self, data):
        if self._script is not None:
            self._script.append(data)
            return
        tags = [t for t, _ in self.stack]
        if "pre" in tags:
            self.code_text.append(data)
        if "details" in tags and "summary" not in tags:
            det = [a for t, a in self.stack if t == "details"][-1]
            self.details_text.append((data, "open" in det))


class RenderTest(FixtureCase):
    def render(self, cmap=None):
        path = self.write_map(self.cmap if cmap is None else cmap)
        out = os.path.join(self.tmp, "map.html")
        code = render_map.render_file(path, self.root, out)
        with open(out, encoding="utf-8") as fh:
            page = fh.read()
        col = _Collector()
        col.feed(page)
        return code, page, col

    def test_passing_map_renders(self):
        code, page, col = self.render()
        self.assertEqual(code, 0)
        self.assertNotIn("verify-failed", col.ids)
        self.assertIn("verify-passed", col.ids)
        self.assertIn("照合済み", page)
        self.assertIn("AIの説明・意味は未検証", page)
        self.assertIn(self.cmap["question"], page)
        self.assertNoForbidden(page)
        self.assertIn("<svg", page)

    def test_no_external_requests(self):
        _, page, col = self.render()
        self.assertEqual([u for u in col.urls if not u.startswith("#")], [])
        self.assertNotRegex(page, r"(?i)@import|url\(\s*['\"]?(https?:|//)")
        self.assertNotRegex(page, r"(?i)<(link|img|iframe|object|embed)\b")
        self.assertRegex(page, r"Content-Security-Policy\" content=\"default-src 'none'")
        self.assertNotRegex(page, r"(?i)\bfetch\(|XMLHttpRequest|WebSocket|EventSource")

    def test_script_quotes_japanese_render_safely(self):
        _, page, col = self.render()
        # 自前の script 要素は2つだけ（データと動作）。コード中の </script> で切れていない
        self.assertEqual(len(col.scripts), 2)
        self.assertEqual(page.count("</script>"), 2)
        data_attrs, data_chunks = col.scripts[0]
        self.assertEqual(data_attrs.get("type"), "application/json")
        json.loads("".join(data_chunks))
        code_text = "".join(col.code_text)
        self.assertIn("""return '<script>var r = "' + body + '";</script>'""", code_text)
        self.assertIn("# 埋め込み用：引用符と </script> を含む行（表示が壊れないかの確認用）", code_text)
        self.assertIn("&lt;/script&gt;", page)

    def test_map_strings_are_escaped(self):
        evil = '<img src=x onerror="alert(1)"></script><script>alert(2)</script>'
        m = copy.deepcopy(self.cmap)
        m["nodes"][0]["name"] = evil
        m["nodes"][0]["role"] = evil
        m["edges"][0]["why"] = evil
        m["flows"][0]["title"] = evil
        m["question"] = evil
        m["unknowns"].append(evil)
        m["nodes"][1]["id"] = 'x"><b>'  # id も画面に出る可能性がある
        for e in m["edges"]:
            for k in ("from", "to"):
                if e[k] == "report":
                    e[k] = 'x"><b>'
        for s in m["flows"][0]["steps"]:
            if s["node"] == "report":
                s["node"] = 'x"><b>'
        code, page, col = self.render(m)
        self.assertEqual(code, 0)
        self.assertNotIn("<img", page)
        self.assertNotIn("<b>", page)
        self.assertEqual(len(col.scripts), 2)
        self.assertEqual(page.count("</script>"), 2)
        data = json.loads("".join(col.scripts[0][1]))
        self.assertIsInstance(data, dict)

    def test_prediction_answer_hidden_until_click(self):
        _, page, col = self.render()
        for p in self.cmap["predictions"]:
            texts = [(t, opened) for t, opened in col.details_text if p["answer"] in t]
            self.assertTrue(texts, p["answer"])
            self.assertTrue(all(not opened for _, opened in texts))
            # 答えは details の外には出ていない
            outside = page.replace("".join(t for t, _ in texts), "")
            self.assertNotIn(p["answer"], outside.split("<details", 1)[0])

    def test_failed_map_shows_banner_and_mismatch(self):
        m = copy.deepcopy(self.cmap)
        m["nodes"][2]["evidence"][0]["text"] = "def _product(tokens, extra):"
        code, page, col = self.render(m)
        self.assertEqual(code, 1)
        self.assertIn("verify-failed", col.ids)
        tag, attrs = col.ids["verify-failed"]
        self.assertNotIn("hidden", attrs)
        self.assertEqual(attrs.get("role"), "alert")
        self.assertIn("不一致", page)
        self.assertIn("cite_mismatch", page)
        self.assertNoForbidden(page)
        # 照合済みのバッジ数は、照合に通った引用の数と一致する
        rep = verify_map.verify(m, self.root)
        n_ok = sum(1 for v in rep["cites"].values() if v == "ok")
        self.assertEqual(page.count('class="tag tag-ok"'), n_ok)

    def test_unparsable_map_renders_banner(self):
        path = os.path.join(self.root, "bad.json")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("{oops")
        out = os.path.join(self.tmp, "bad.html")
        self.assertEqual(render_map.render_file(path, self.root, out), 1)
        with open(out, encoding="utf-8") as fh:
            self.assertIn('id="verify-failed"', fh.read())

    def test_code_shown_from_disk_with_context(self):
        _, page, col = self.render()
        code_text = "".join(col.code_text)
        # evaluator.py の _product 定義の前後の行も表示される
        self.assertIn("def _product(tokens):", code_text)
        self.assertIn("value, tokens = _atom(tokens)", code_text)

    def test_cli(self):
        out = os.path.join(self.tmp, "cli.html")
        code, stdout, _ = run_script("render_map.py", self.map_path, "--root", self.root, "-o", out)
        self.assertEqual(code, 0)
        self.assertTrue(os.path.isfile(out))
        self.assertNoForbidden(stdout)


# ------------------------------------------------------------------ 監査で見つかった穴の再発防止
class FixesTest(FixtureCase):
    def edge(self, **kw):
        e = {"from": "cli", "to": "tokenizer", "symbol": "tokenize", "why": "x",
             "use": {"path": "cli.py", "line": 7, "text": "def main(argv):"},
             "def": {"path": "tokenizer.py", "line": 6, "text": "def tokenize(expression):"}}
        e.update(kw)
        return e

    def test_punctuation_and_keyword_symbols_rejected(self):
        for sym in (":", "def"):
            m = copy.deepcopy(self.cmap)
            m["edges"].append(self.edge(symbol=sym))
            rep = self.verify(m)
            self.assertIn("symbol_invalid", self.codes(rep), sym)
            self.assertFalse(rep["mechanical_ok"])

    def test_use_and_def_on_same_line_rejected(self):
        m = copy.deepcopy(self.cmap)
        tok = next(n for n in m["nodes"] if n["id"] == "tokenizer")
        tok["files"].append("cli.py")
        cite = {"path": "cli.py", "line": 7, "text": "def main(argv):"}
        m["edges"].append(self.edge(symbol="main", use=cite, **{"def": dict(cite)}))
        rep = self.verify(m)
        self.assertIn("edge_use_is_def", self.codes(rep))
        self.assertEqual(rep["cites"][f"edges[{len(m['edges']) - 1}].use"], "error")

    def test_symbol_rule_keeps_names_across_languages(self):
        good = [("operator<<", "a.cpp"), ("Foo::bar", "a.cpp"), ("~Foo", "a.hpp"), ("__init__", "a.py"),
                ("$", "a.js"), ("_", "a.py"), ("empty?", "a.rb"), ("new", "a.c"), ("class", "a.h"),
                ("match", "a.py"), ("type", "a.py"), ("def", "a.c"), ("int", "a.py"), ("self", "a.py"),
                ("println!", "a.rs"), ("main", "a.unknown")]
        bad = [(":", "a.py"), ("::", "a.cpp"), ("()", "a.c"), ("def", "a.py"), ("class", "a.cpp"),
               ("fn", "a.rs"), ("func", "a.go"), ("function", "a.js"), ("return", "a.c"), ("end", "a.rb")]
        for sym, path in good:
            self.assertIsNone(verify_map.symbol_problem(sym, [path]), (sym, path))
        for sym, path in bad:
            self.assertIsNotNone(verify_map.symbol_problem(sym, [path]), (sym, path))

    def test_cpp_qualified_symbols_verify(self):
        proj = os.path.join(self.tmp, "cpp")
        os.makedirs(proj)
        src = {"main.cpp": "#include \"foo.hpp\"\nint main() {\n    std::cout << Foo::bar(1);\n    return 0;\n}\n",
               "foo.hpp": "struct Foo {\n    static int bar(int v);\n};\nstd::ostream& operator<<(std::ostream& o, const Foo& f);\n",
               "use.cpp": "void show(const Foo& f) {\n    std::cout << f;\n    operator<<(std::cout, f);\n}\n"}
        for name, text in src.items():
            with open(os.path.join(proj, name), "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
        files = {n: verify_map.hash_bytes(t.encode("utf-8")) for n, t in src.items()}
        m = {"schema": 1, "project": "p", "question": "q", "generated": {"by": "t", "at": "t"}, "files": files,
             "excluded": [],
             "nodes": [{"id": "main", "name": "m", "role": "r", "files": ["main.cpp", "use.cpp"],
                        "evidence": [{"path": "main.cpp", "line": 2, "text": "int main() {"}]},
                       {"id": "foo", "name": "f", "role": "r", "files": ["foo.hpp"],
                        "evidence": [{"path": "foo.hpp", "line": 1, "text": "struct Foo {"}]}],
             "edges": [{"from": "main", "to": "foo", "symbol": "bar", "why": "w",
                        "use": {"path": "main.cpp", "line": 3, "text": "std::cout << Foo::bar(1);"},
                        "def": {"path": "foo.hpp", "line": 2, "text": "static int bar(int v);"}},
                       {"from": "main", "to": "foo", "symbol": "operator<<", "why": "w",
                        "use": {"path": "use.cpp", "line": 3, "text": "operator<<(std::cout, f);"},
                        "def": {"path": "foo.hpp", "line": 4,
                                "text": "std::ostream& operator<<(std::ostream& o, const Foo& f);"}}],
             "flows": [], "predictions": [], "unknowns": ["x"]}
        rep = verify_map.verify(m, proj)
        self.assertTrue(rep["mechanical_ok"], rep["errors"])

    def test_utf16_crlf_source(self):
        txt = "# 不具合の修正\r\ndef run():\r\n    return '不可'\r\n"
        data = b"\xff\xfe" + txt.encode("utf-16-le")
        self.assertEqual(verify_map.split_lines(data)[:3], ["# 不具合の修正", "def run():", "    return '不可'"])
        other = b"\xff\xfe" + txt.replace("不可", "上可").encode("utf-16-le")
        self.assertNotEqual(verify_map.hash_bytes(data), verify_map.hash_bytes(other))
        lf = b"\xff\xfe" + txt.replace("\r\n", "\n").encode("utf-16-le")
        self.assertEqual(verify_map.hash_bytes(data), verify_map.hash_bytes(lf))
        plain = b"\xff\xfe" + "x = 1\n".encode("utf-16-le")  # 0x0D を含まなければハッシュは以前と同じ
        import hashlib
        self.assertEqual(verify_map.hash_bytes(plain), hashlib.sha256(plain).hexdigest())
        with open(os.path.join(self.root, "ps.py"), "wb") as fh:
            fh.write(data)
        m = copy.deepcopy(self.cmap)
        m["files"]["ps.py"] = verify_map.hash_bytes(data)
        m["nodes"].append({"id": "ps", "name": "ps", "role": "x", "files": ["ps.py"],
                           "evidence": [{"path": "ps.py", "line": 3, "text": "return '不可'"}]})
        self.assertTrue(self.verify(m)["mechanical_ok"], self.verify(m)["errors"])
        m["nodes"][-1]["evidence"][0]["text"] = "return '上可'"
        self.assertIn("cite_mismatch", self.codes(self.verify(m)))

    # -- 変異で生き残った所を押さえる
    def test_excluded_parent_and_missing_why(self):
        m = copy.deepcopy(self.cmap)
        m["excluded"].append({"pattern": "../other/**", "why": "x"})
        m["excluded"].append({"pattern": "docs/**"})
        rep = self.verify(m)
        n = len(m["excluded"])
        self.assertIn(("path_invalid", f"excluded[{n - 2}]"), {(e["code"], e["where"]) for e in rep["errors"]})
        self.assertIn(("excluded_why", f"excluded[{n - 1}]"), {(w["code"], w["where"]) for w in rep["warnings"]})

    def test_prediction_evidence_is_checked(self):
        m = copy.deepcopy(self.cmap)
        m["predictions"][0]["evidence"][0]["text"] = "value = 42"
        rep = self.verify(m)
        self.assertIn(("cite_mismatch", "predictions[0].evidence[0]"),
                      {(e["code"], e["where"]) for e in rep["errors"]})

    def test_node_name_role_and_generated_required(self):
        for key in ("name", "role"):
            m = copy.deepcopy(self.cmap)
            del m["nodes"][0][key]
            self.assertIn(("field_missing", f"nodes[0].{key}"),
                          {(e["code"], e["where"]) for e in self.verify(m)["errors"]})
        for gen in (None, {"by": "x"}, {"at": "2026-01-01T00:00:00Z"}, "x"):
            m = copy.deepcopy(self.cmap)
            m["generated"] = gen
            self.assertIn(("field_missing", "generated"), {(e["code"], e["where"]) for e in self.verify(m)["errors"]})

    def test_json_in_script_is_escaped(self):
        s = render_map.json_for_script({"a": "</script><b>&  "})
        for ch in ("<", ">", "&", " ", " "):
            self.assertNotIn(ch, s)
        self.assertEqual(json.loads(s), {"a": "</script><b>&  "})

    # -- 型の違い
    SUBS = [None, 0, "", [], ["x"], {"a": 1}]

    def paths(self, obj, prefix=()):
        yield prefix
        if isinstance(obj, dict):
            for k, v in obj.items():
                yield from self.paths(v, prefix + (k,))
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                yield from self.paths(v, prefix + (i,))

    def test_wrong_types_never_raise(self):
        n = 0
        for path in list(self.paths(self.cmap))[1:]:
            for sub in self.SUBS:
                m = copy.deepcopy(self.cmap)
                cur = m
                for k in path[:-1]:
                    cur = cur[k]
                cur[path[-1]] = sub
                try:
                    rep = verify_map.verify(m, self.root)
                    if sub in (["x"], {"a": 1}):
                        render_map.render_html(m, rep, self.root)
                except Exception as e:  # noqa: BLE001
                    self.fail(f"{path} = {sub!r} で {type(e).__name__}: {e}")
                n += 1
        self.assertGreater(n, 500)

    # -- -o の保護
    def test_output_never_overwrites_inputs(self):
        for target in (self.map_path, os.path.join(self.root, "cli.py")):
            with open(target, "rb") as fh:
                before = fh.read()
            code, _, err = run_script("render_map.py", self.map_path, "--root", self.root, "-o", target)
            self.assertEqual(code, 2, err)
            self.assertIn("上書きしません", err)
            with open(target, "rb") as fh:
                self.assertEqual(fh.read(), before)
        with self.assertRaises(render_map.OutputRefused):
            render_map.render_file(self.map_path, self.root, self.map_path)
        out = os.path.join(self.root, "map_new.html")  # root の中でも新しいファイルと、自分が作った HTML は可
        for _ in range(2):
            code, _, err = run_script("render_map.py", self.map_path, "--root", self.root, "-o", out)
            self.assertEqual(code, 0, err)
        old = os.path.join(self.tmp, "old.html")
        with open(old, "w", encoding="utf-8") as fh:
            fh.write("<!DOCTYPE html>\n<footer><p>render_map.py が生成した単一の HTML です。</p></footer>\n")
        self.assertEqual(render_map.render_file(self.map_path, self.root, old), 0)
        script = os.path.join(self.tmp, "render_map_copy.py")  # 印の文を含んでも HTML でなければ守る
        shutil.copyfile(os.path.join(SCRIPTS, "render_map.py"), script)
        with self.assertRaises(render_map.OutputRefused):
            render_map.render_file(self.map_path, self.root, script)


class LayoutTest(unittest.TestCase):
    def assertNoOverlap(self, lay, n_nodes):
        boxes = lay["boxes"]
        self.assertEqual(len(boxes), n_nodes)
        for i in range(len(boxes)):
            a = boxes[i]
            self.assertGreaterEqual(a["x"], 0)
            self.assertGreaterEqual(a["y"], 0)
            self.assertLessEqual(a["x"] + a["w"], lay["width"])
            self.assertLessEqual(a["y"] + a["h"], lay["height"])
            self.assertLessEqual(render_map.text_width(a["label"], render_map.LABEL_SIZE), a["w"] - 2 * render_map.BOX_PAD + 0.01)
            for j in range(i + 1, len(boxes)):
                b = boxes[j]
                sep = (a["x"] + a["w"] <= b["x"] or b["x"] + b["w"] <= a["x"]
                       or a["y"] + a["h"] <= b["y"] or b["y"] + b["h"] <= a["y"])
                self.assertTrue(sep, (a, b))
        # 辺の経路は箱を貫かない（端点の箱以外）
        for e in lay["edges"]:
            for (x, y) in e["points"][1:-1]:
                for k, b in enumerate(boxes):
                    inside = b["x"] < x < b["x"] + b["w"] and b["y"] < y < b["y"] + b["h"]
                    self.assertFalse(inside, (e, k))

    def test_fixture_layout(self):
        nodes = [("コマンド入口", "cli.py"), ("結果の整形", "report.py"), ("計算器", "evaluator.py"), ("字句分解", "tokenizer.py")]
        lay = render_map.layout(nodes, [(0, 1), (1, 2), (2, 3)])
        self.assertNoOverlap(lay, 4)
        ys = [b["y"] for b in lay["boxes"]]
        self.assertEqual(ys, sorted(ys))  # 呼び出し順に上から下へ

    def test_fifteen_nodes_with_cycle_long_edge_and_isolated(self):
        rng = random.Random(7)
        names = ["とても長い名前の設定読み込みモジュールとその周辺", "cli", "認証", "DB", "キャッシュ", "HTTPクライアント",
                 "ルーター", "ハンドラ", "テンプレート", "ログ", "メトリクス", "スケジューラ", "ワーカー", "孤立ノード", "util"]
        nodes = [(n, f"src/{i}.py") for i, n in enumerate(names)]
        edges = [(1, 6), (6, 7), (7, 2), (7, 3), (3, 4), (7, 8), (8, 9), (2, 9), (11, 12), (12, 3),
                 (4, 6), (1, 14), (14, 9), (1, 9), (5, 9), (12, 5), (0, 1), (3, 3), (7, 2)]
        for _ in range(3):
            edges.append((rng.randrange(13), rng.randrange(13)))
        lay = render_map.layout(nodes, edges)
        self.assertNoOverlap(lay, 15)
        self.assertEqual(lay, render_map.layout(nodes, edges))  # 決定的

    def test_empty_and_single(self):
        self.assertEqual(render_map.layout([], [])["boxes"], [])
        self.assertNoOverlap(render_map.layout([("ひとつ", "")], []), 1)


if __name__ == "__main__":
    unittest.main()
