"""doc-grounded-change のスクリプトの試験（標準ライブラリ unittest のみ）。

実行: python -m unittest discover -s kit/skills/doc-grounded-change/tests
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
FIXTURE = HERE / "fixture"
sys.path.insert(0, str(SCRIPTS))

import index_docs  # noqa: E402
import mutate_proposal  # noqa: E402
import render_proposal  # noqa: E402
import verify_proposal  # noqa: E402

# 「提案が正しい・安全だ」と言い切る表現（否定の注意書きは除く）
AFFIRMATIVE_CLAIMS = [
    "提案は正しい", "提案が正しいことを確認", "正しいことを確認しました", "正しいと確認",
    "安全です", "安全である", "安全と確認", "安全を確認", "問題ありません", "問題なし",
    "検証済みの提案", "そのまま適用できます", "適用して問題", "保証します",
    "is correct", "is safe", "verified correct",
]
NEGATED_DISCLAIMER = "正しいこと、安全であることは示しません"


def run_cli(script: str, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    e = dict(os.environ)
    e.pop("PYTHONIOENCODING", None)
    e.pop("PYTHONUTF8", None)
    if env:
        e.update(env)
    proc = subprocess.run([sys.executable, str(SCRIPTS / script), *args], capture_output=True, env=e)
    proc.out = proc.stdout.decode("utf-8")  # 厳密に UTF-8 として読めること
    proc.err = proc.stderr.decode("utf-8")
    return proc


def tree_digest(root: Path) -> dict:
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out[p.relative_to(root).as_posix()] = (hashlib.sha256(p.read_bytes()).hexdigest(),
                                                   p.stat().st_mtime_ns)
    return out


def codes(items: list[dict]) -> set[str]:
    return {i["code"] for i in items}


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="dgc_test_"))
        cls.work = cls.tmp / "日本語 フォルダ" / "案件"
        shutil.copytree(FIXTURE, cls.work)
        cls.root = cls.work / "code"
        cls.index = cls.tmp / "索引"
        manual = cls.work / "manual"
        index_docs.build([str(manual / "qx100_rm.txt"), str(manual / "qx100_errata.txt")],
                         str(cls.index), ["rm", "errata"])
        cls.proposal_path = cls.work / "proposal.json"
        cls.proposal = json.loads(cls.proposal_path.read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def write_variant(self, data: dict, name: str = "variant.json") -> Path:
        p = self.work / name
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return p

    def verify(self, data: dict | None = None) -> dict:
        path = self.proposal_path if data is None else self.write_variant(data)
        return verify_proposal.verify(path, self.index, self.root)

    def variant(self) -> dict:
        return copy.deepcopy(self.proposal)

    def setting(self, data, sid):
        return next(s for s in data["settings"] if s["id"] == sid)

    def fact(self, data, fid):
        return next(f for f in data["facts"] if f["id"] == fid)


class TestIndex(Base):
    def test_gitignore_and_page_unit(self):
        self.assertEqual((self.index / ".gitignore").read_text(encoding="utf-8").strip(), "*")
        idx = index_docs.load_index(self.index)
        rm = idx["docs"]["rm"]
        self.assertIn("60行=1ページ", rm["page_unit"])
        self.assertEqual(len(rm["pages"]), 6)
        self.assertEqual(rm["pages"][2]["line_start"], 121)

    def test_low_text_reported(self):
        idx = index_docs.load_index(self.index)
        self.assertEqual(idx["docs"]["rm"]["low_text_pages"], [6])
        out = self.tmp / "idx_cli"
        proc = run_cli("index_docs.py", "build", str(self.work / "manual" / "qx100_rm.txt"),
                       "-o", str(out), "--id", "rm")
        self.assertEqual(proc.returncode, 0, proc.err)
        self.assertIn("low_text", proc.out)
        self.assertIn("60行=1ページ", proc.out)

    def test_build_requires_output(self):
        proc = run_cli("index_docs.py", "build", str(self.work / "manual" / "qx100_rm.txt"))
        self.assertEqual(proc.returncode, 2)

    def test_search_and_fuzzy_register_names(self):
        idx = index_docs.load_index(self.index)
        res = index_docs.search(idx, "adc ctrl cont")
        self.assertTrue(res["hits"])
        self.assertEqual(res["hits"][0]["page"], 2)
        res = index_docs.search(idx, "PCCENR adcen")
        self.assertEqual({(h["doc"], h["page"]) for h in res["hits"]}, {("rm", 1)})
        res = index_docs.search(idx, "smpr", doc_id="errata")
        self.assertEqual([(h["doc"], h["page"]) for h in res["hits"]], [("errata", 1)])

    def test_search_zero_hits_says_absence_is_not_proof(self):
        proc = run_cli("index_docs.py", "search", str(self.index), "温度センサ 校正値")
        self.assertEqual(proc.returncode, 0, proc.err)
        self.assertIn("0 件", proc.out)
        self.assertIn("見つからない＝存在しない、ではない", proc.out)
        res = index_docs.search(index_docs.load_index(self.index), "存在しない語句XYZ")
        self.assertEqual(res["total"], 0)
        self.assertTrue(any("見つからない＝存在しない、ではない" in n for n in res["notes"]))

    def test_page_command_warns_about_layout(self):
        proc = run_cli("index_docs.py", "page", str(self.index), "rm", "3")
        self.assertEqual(proc.returncode, 0, proc.err)
        self.assertIn("55.5 サイクル", proc.out)
        self.assertIn("画像", proc.out)
        proc = run_cli("index_docs.py", "page", str(self.index), "rm", "99")
        self.assertEqual(proc.returncode, 1)
        proc = run_cli("index_docs.py", "page", str(self.index), "../rm", "1")
        self.assertEqual(proc.returncode, 2)

    def test_image_needs_pdftoppm_message(self):
        proc = run_cli("index_docs.py", "page", str(self.index), "rm", "1", "--image",
                       str(self.tmp / "p.png"))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("PDF だけ", proc.err)

    def test_text_with_form_feeds_keeps_page_numbers(self):
        src = self.tmp / "export.txt"
        src.write_text("one\n\ftwo ADCEN\nmore\n\fthree CONT\n\f", encoding="utf-8", newline="\n")
        out = self.tmp / "idx_ff"
        rep = index_docs.build([str(src)], str(out), ["d"])
        self.assertEqual(rep["docs"][0]["pages"], 3)
        self.assertIn("改ページ記号", rep["docs"][0]["page_unit"])
        idx = index_docs.load_index(out)
        hit = index_docs.search(idx, "cont")["hits"][0]
        self.assertEqual((hit["page"], hit["source_line"]), (3, 4))

    def test_shift_jis_and_utf16_documents(self):
        for enc in ("cp932", "utf-16"):
            src = self.tmp / f"{enc}.txt"
            src.write_bytes("監視タイマー\r\n設定 CONT\r\n".encode(enc))
            out = self.tmp / f"idx_{enc}"
            rep = index_docs.build([str(src)], str(out), ["d"])
            self.assertEqual(len(index_docs.search(index_docs.load_index(out), "監視タイマー")["hits"]), 1, enc)
            self.assertTrue(any("文字コード" in n for n in rep["notes"]), enc)

    def test_shift_jis_source_lines(self):
        src = self.tmp / "sjis.c"
        src.write_bytes("int a; /* 監視 */\r\nint b; /* 表示 */\r\n".encode("cp932"))
        self.assertEqual(verify_proposal.read_lines(src)[:2], ["int a; /* 監視 */", "int b; /* 表示 */"])

    def test_text_without_form_feeds_warns_about_pages(self):
        src = self.tmp / "plain.txt"
        src.write_text("ADC\n", encoding="utf-8")
        rep = index_docs.build([str(src)], str(self.tmp / "idx_p"), ["d"])
        self.assertTrue(any("ページ番号は分かりません" in n for n in rep["notes"]))

    def test_pdf_without_any_engine_offers_choices(self):
        pdf = self.tmp / "dummy.pdf"
        pdf.write_bytes(make_pdf(["Hello"]))
        with mock.patch("shutil.which", return_value=None), \
                mock.patch("importlib.util.find_spec", return_value=None), \
                self.assertRaises(index_docs.ToolError) as e:
            index_docs.build([str(pdf)], str(self.tmp / "idx_nopdf"))
        self.assertIn("テキストとして保存", str(e.exception))
        self.assertIn("手段が見つかりません", str(e.exception))

    def test_pure_python_pdf_engines(self):
        pdf = self.tmp / "dummy2.pdf"
        pdf.write_bytes(make_pdf(["First page ADCEN", "Second page CONT"]))
        ran = 0
        for engine in ("pypdf", "pdfminer"):
            if importlib.util.find_spec(engine) is None:
                continue
            ran += 1
            out = self.tmp / f"idx_{engine}"
            rep = index_docs.build([str(pdf)], str(out), ["d"], engine)
            self.assertEqual(rep["docs"][0]["pages"], 2)
            hits = index_docs.search(index_docs.load_index(out), "cont")["hits"]
            self.assertEqual([h["page"] for h in hits], [2])
        if not ran:
            self.skipTest("pypdf も pdfminer もない")

    @unittest.skipUnless(shutil.which("pdftotext"), "pdftotext がないため PDF の試験は省略")
    def test_pdf_pages(self):
        pdf = self.tmp / "資料 PDF" / "mini.pdf"
        pdf.parent.mkdir()
        pdf.write_bytes(make_pdf(["ADC clock is supplied by ADCEN bit", "Set CONT bit for continuous mode"]))
        out = self.tmp / "idx_pdf"
        rep = index_docs.build([str(pdf)], str(out), ["mini"])
        self.assertEqual(rep["docs"][0]["pages"], 2)
        idx = index_docs.load_index(out)
        self.assertEqual(idx["docs"]["mini"]["page_unit"], "PDFのページ")
        res = index_docs.search(idx, "cont continuous")
        self.assertEqual([h["page"] for h in res["hits"]], [2])
        self.assertEqual(idx["docs"]["mini"]["source_sha256"], hashlib.sha256(pdf.read_bytes()).hexdigest())

    @unittest.skipUnless(shutil.which("pdftotext") is None or shutil.which("pdftoppm") is None,
                         "pdftoppm がある環境では省略")
    def test_pdf_image_without_pdftoppm(self):
        if not shutil.which("pdftotext"):
            self.skipTest("pdftotext がない")
        pdf = self.tmp / "img.pdf"
        pdf.write_bytes(make_pdf(["Figure page text here"]))
        out = self.tmp / "idx_img"
        index_docs.build([str(pdf)], str(out), ["img"])
        proc = run_cli("index_docs.py", "page", str(out), "img", "1", "--image", str(self.tmp / "x.png"))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("pdftoppm が見つかりません", proc.err)


class TestVerify(Base):
    def test_fixture_has_no_errors(self):
        res = self.verify()
        self.assertEqual(res["errors"], [], res["errors"])
        self.assertIn("FACT_TEXT_ONLY", codes(res["warnings"]))  # F8 は表で画像未確認
        self.assertTrue(res["verified"])
        self.assertTrue(res["human"])

    def test_cli_exit_codes_and_utf8(self):
        proc = run_cli("verify_proposal.py", str(self.proposal_path), "--index", str(self.index),
                       "--root", str(self.root))
        self.assertEqual(proc.returncode, 0, proc.out + proc.err)
        for head in ("照合済み", "未照合", "人の判断が必要"):
            self.assertIn(head, proc.out)
        proc = run_cli("verify_proposal.py", str(self.work / "nothing.json"), "--index", str(self.index),
                       "--root", str(self.root))
        self.assertEqual(proc.returncode, 2)

    def test_anchor_on_wrong_page_fails_even_if_elsewhere(self):
        d = self.variant()
        # F9 の語句は p.3 にしかない。p.1 と書く
        self.fact(d, "F9")["cites"][0]["page"] = 1
        res = self.verify(d)
        errs = [e for e in res["errors"] if e["code"] == "ANCHOR_WRONG_PAGE"]
        self.assertEqual(len(errs), 1)
        self.assertIn("3", errs[0]["msg"])

    def test_anchor_whitespace_quote_case_tolerant(self):
        d = self.variant()
        self.fact(d, "F1")["cites"][0]["text"] = "「adcen  ビットを1にすると\n供給される」"
        res = self.verify(d)
        self.assertEqual(res["errors"], [])

    def test_too_short_anchor(self):
        d = self.variant()
        self.fact(d, "F1")["cites"][0]["text"] = "ADCEN ビット"
        res = self.verify(d)
        self.assertIn("ANCHOR_TOO_SHORT", codes(res["errors"]))

    def test_missing_category_fails(self):
        d = self.variant()
        d["settings"] = [s for s in d["settings"] if s["category"] != "dma"]
        res = self.verify(d)
        errs = [e for e in res["errors"] if e["code"] == "CATEGORY_MISSING"]
        self.assertEqual(len(errs), 1)
        self.assertIn("dma", errs[0]["msg"])

    def test_errata_not_applicable_needs_revision(self):
        d = self.variant()
        d["target"]["revision"] = None
        res = self.verify(d)
        self.assertIn("ERRATA_NA_WITHOUT_REVISION", codes(res["errors"]))

    def test_status_rules(self):
        d = self.variant()
        self.setting(d, "S5")["facts"] = []
        self.setting(d, "S1")["code"] = None
        self.setting(d, "S3")["why"] = ""
        self.setting(d, "S12")["status"] = "unknown"
        d["human_gate"] = [g for g in d["human_gate"] if "S12" not in g["question"]]
        res = self.verify(d)
        c = codes(res["errors"])
        for code in ("ADD_NEEDS_FACTS", "EXISTS_NEEDS_CODE", "NA_NEEDS_WHY", "UNKNOWN_NOT_LISTED"):
            self.assertIn(code, c)

    def test_code_cite_mismatch(self):
        d = self.variant()
        self.setting(d, "S1")["code"]["line"] = 7
        res = self.verify(d)
        self.assertIn("CITE_MISMATCH", codes(res["errors"]))

    def test_diff_that_does_not_apply_fails_and_tree_untouched(self):
        before = tree_digest(self.root)
        d = self.variant()
        d["changes"][0]["diff"] = d["changes"][0]["diff"].replace(
            "    PORTA_MODE |= (3UL << 0);", "    PORTA_MODE |= (2UL << 0);", 1)
        res = self.verify(d)
        self.assertIn("DIFF_DOES_NOT_APPLY", codes(res["errors"]))
        self.assertEqual(tree_digest(self.root), before)
        # 正しい差分の照合でも作業コピーは変わらない
        res = self.verify()
        self.assertEqual(res["errors"], [])
        self.assertEqual(tree_digest(self.root), before)

    def test_without_git_uses_builtin_check(self):
        env = {"PATH": str(self.tmp / "no_such_dir")}
        args = ("--index", str(self.index), "--root", str(self.root))
        proc = run_cli("verify_proposal.py", str(self.proposal_path), *args, env=env)
        self.assertEqual(proc.returncode, 0, proc.out + proc.err)
        self.assertIn("git が見つからない", proc.out)
        d = self.variant()
        d["changes"][0]["diff"] = d["changes"][0]["diff"].replace("     adc_calibrate();", "     calib();", 1)
        proc = run_cli("verify_proposal.py", str(self.write_variant(d, "nogit.json")), *args, env=env)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("DIFF_DOES_NOT_APPLY", proc.out)

    def test_crlf_working_copy_is_accepted(self):
        root = self.tmp / "crlf_root"
        shutil.copytree(self.root, root)
        for p in root.rglob("*.*"):
            p.write_bytes(p.read_bytes().replace(b"\n", b"\r\n"))
        res = verify_proposal.verify(self.proposal_path, self.index, root)
        self.assertEqual(res["errors"], [])

    def test_path_traversal_rejected(self):
        secret = self.work / "secret.c"
        secret.write_text("int secret = 1;\n", encoding="utf-8")
        d = self.variant()
        self.setting(d, "S1")["code"] = {"path": "../secret.c", "line": 1, "text": "int secret = 1;"}
        self.setting(d, "S4")["code"]["path"] = str((self.root / "src" / "adc.c").resolve())
        d["changes"][2]["diff"] = d["changes"][2]["diff"].replace("b/src/adc.h", "b/../evil.h")
        res = self.verify(d)
        unsafe = [e for e in res["errors"] if e["code"] == "PATH_UNSAFE"]
        refs = {e["ref"] for e in unsafe}
        self.assertIn("S1", refs)
        self.assertIn("S4", refs)
        self.assertIn("C3", refs)
        self.assertFalse((self.work / "evil.h").exists())

    def test_diff_touching_other_file_rejected(self):
        d = self.variant()
        d["changes"][2]["file"] = "src/adc.c"
        res = self.verify(d)
        self.assertIn("DIFF_FILE_MISMATCH", codes(res["errors"]))

    def test_change_without_basis(self):
        d = self.variant()
        d["changes"][2]["requirements"] = []
        res = self.verify(d)
        self.assertIn("CHANGE_NO_BASIS", codes(res["errors"]))

    def test_claimed_pass_without_evidence_fails(self):
        d = self.variant()
        d["verification"][0]["evidence"] = None
        res = self.verify(d)
        self.assertIn("PASS_WITHOUT_EVIDENCE", codes(res["errors"]))
        d["verification"][0]["evidence"] = "   "
        self.assertIn("PASS_WITHOUT_EVIDENCE", codes(self.verify(d)["errors"]))

    def test_uncovered_requirement(self):
        d = self.variant()
        for v in d["verification"]:
            v["covers"] = [c for c in v["covers"] if c != "R2"]
        res = self.verify(d)
        self.assertIn("NOT_COVERED", codes(res["errors"]))

    def test_number_without_origin_warns(self):
        d = self.variant()
        d["changes"][1]["diff"] = d["changes"][1]["diff"].replace(
            "+    ADC_SMPR = 5UL;", "+    ADC_SMPR = 0xDEADBEEFUL;", 1)
        res = self.verify(d)
        warns = [w for w in res["warnings"] if w["code"] == "DIFF_NUMBER_NO_ORIGIN"]
        self.assertEqual(len(warns), 1)
        self.assertIn("0xDEADBEEF", warns[0]["msg"])
        self.assertNotIn("DIFF_NUMBER_NO_ORIGIN", codes(res["errors"]))
        # 資料の書き方（0x4001_2400）と同じ値なら出所あり
        d = self.variant()
        d["changes"][1]["diff"] = d["changes"][1]["diff"].replace(
            "+    ADC_SMPR = 5UL;", "+    ADC_SMPR = 0x40012400UL;", 1)
        res = self.verify(d)
        self.assertNotIn("DIFF_NUMBER_NO_ORIGIN", codes(res["warnings"]))

    def test_setting_value_number_without_origin(self):
        d = self.variant()
        self.setting(d, "S7")["value"] = "20 us"
        res = self.verify(d)
        self.assertIn("SETTING_NUMBER_NO_ORIGIN", codes(res["warnings"]))
        # 48 と 480 を取り違えない
        self.setting(d, "S7")["value"] = "10 us"
        self.setting(d, "S2")["value"] = "480 MHz 以下"
        self.assertIn("SETTING_NUMBER_NO_ORIGIN", codes(self.verify(d)["warnings"]))

    def test_doc_hash_mismatch(self):
        d = self.variant()
        d["documents"][0]["sha256"] = "0" * 64
        res = self.verify(d)
        self.assertIn("DOC_HASH_MISMATCH", codes(res["errors"]))

    def test_output_never_claims_correct_or_safe(self):
        proc = run_cli("verify_proposal.py", str(self.proposal_path), "--index", str(self.index),
                       "--root", str(self.root))
        proc_j = run_cli("verify_proposal.py", str(self.proposal_path), "--index", str(self.index),
                         "--root", str(self.root), "--json")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc_j.returncode, 0)
        out_html = self.tmp / "claim.html"
        render_proposal.render(self.proposal_path, out_html, self.index, self.root)
        html_text = out_html.read_text(encoding="utf-8")
        json.loads(proc_j.out)
        for text in (proc.out, proc_j.out, html_text):
            self.assertIn(NEGATED_DISCLAIMER, text)
            rest = text.replace(NEGATED_DISCLAIMER, "")  # 否定の注意書きを除いた残り
            for phrase in AFFIRMATIVE_CLAIMS:
                self.assertNotIn(phrase, rest)
        self.assertNotIn("合格しました", proc.out)


class TestMutate(Base):
    def test_mechanical_detected_semantic_undetectable(self):
        rep = mutate_proposal.run(self.proposal_path, self.index, self.root, seed=1)
        self.assertTrue(rep["baseline_ok"])
        by = {r["kind"]: r for r in rep["results"]}
        expected = {"page_shift", "anchor_edit", "category_removed", "setting_basis_removed",
                    "code_line_missing", "diff_broken", "number_no_origin", "pass_evidence_removed",
                    "doc_hash_changed", "why_inverted", "value_swapped"}
        self.assertEqual(set(by), expected)
        for kind, r in by.items():
            if r["expect"] == "detect":
                self.assertEqual(r["outcome"], "detected", (kind, r))
        for kind in ("why_inverted", "value_swapped"):
            self.assertEqual(by[kind]["expect"], "undetectable")
            self.assertEqual(by[kind]["outcome"], "missed", by[kind])
        before = tree_digest(self.root)
        proc = run_cli("mutate_proposal.py", str(self.proposal_path), "--index", str(self.index),
                       "--root", str(self.root))
        self.assertEqual(proc.returncode, 0, proc.out + proc.err)
        self.assertIn("検出不可：独立レビューが必要", proc.out)
        self.assertEqual(tree_digest(self.root), before)
        self.assertEqual(json.loads(self.proposal_path.read_text(encoding="utf-8")), self.proposal)

    def test_refuses_when_baseline_fails(self):
        d = self.variant()
        d["target"]["revision"] = None
        p = self.write_variant(d, "bad.json")
        rep = mutate_proposal.run(p, self.index, self.root)
        self.assertFalse(rep["baseline_ok"])
        self.assertEqual(rep["results"], [])
        proc = run_cli("mutate_proposal.py", str(p), "--index", str(self.index), "--root", str(self.root))
        self.assertEqual(proc.returncode, 1)


class TestRender(Base):
    def test_render_structure(self):
        out = self.tmp / "out" / "proposal.html"
        proc = run_cli("render_proposal.py", str(self.proposal_path), "--index", str(self.index),
                       "--root", str(self.root), "-o", str(out))
        self.assertEqual(proc.returncode, 0, proc.out + proc.err)
        h = out.read_text(encoding="utf-8")
        order = [h.index(f'id="sec-{n}"') for n in range(1, 7)]
        self.assertEqual(order, sorted(order))
        self.assertNotRegex(h, r"(?i)(src|href)\s*=\s*[\"']?\s*(https?:)?//")
        self.assertNotIn("localStorage", h)
        self.assertIn("Markdownで書き出す", h)
        self.assertIn("Rev.2.10", h)
        # 共有するページに、作成者のPCのパスを残さない
        self.assertNotIn(str(self.tmp).replace("\\", "/"), h.replace("\\", "/"))
        self.assertIn("AIの説明・意味は未検証", h)
        self.assertIn("照合済み", h)

    def test_render_shows_errors_band(self):
        d = self.variant()
        d["target"]["revision"] = None
        p = self.write_variant(d, "bad_render.json")
        out = self.tmp / "bad.html"
        render_proposal.render(p, out, self.index, self.root)
        h = out.read_text(encoding="utf-8")
        self.assertIn('class="banner banner-fail"', h)

    def test_hostile_strings_render_safely(self):
        d = self.variant()
        evil = '</script><script>alert("x")</script><!-- \'"&<b>日本語 '
        d["request"] = evil
        d["target"]["board"] = evil
        self.fact(d, "F1")["text"] = evil
        self.setting(d, "S1")["why"] = evil
        d["human_gate"][0]["question"] = evil
        d["human_gate"][0]["ai_view"] = evil
        d["human_gate"][0]["look_at"] = ['F1"><img src=x onerror=alert(1)>']
        d["risks"][0]["text"] = evil
        d["unknowns"].append(evil)
        d["changes"][0]["summary"] = evil
        p = self.write_variant(d, "evil.json")
        out = self.tmp / "evil.html"
        render_proposal.render(p, out, self.index, self.root)
        h = out.read_text(encoding="utf-8")
        n_open = len(re.findall(r"<script\b", h, re.I))
        n_close = len(re.findall(r"</script", h, re.I))
        self.assertEqual(n_open, n_close)
        self.assertEqual(n_open, 1)  # 埋め込みのスクリプトは1つだけ
        self.assertNotIn("<script>alert", h)
        self.assertNotIn("<img src=x", h)
        self.assertNotIn("<b>日本語", h)
        self.assertIn("&lt;/script&gt;", h)
        self.assertIn("日本語", h)


# ---------------------------------------------------------------- 監査で見つかった穴の再発防止
class TestAnchorMatch(unittest.TestCase):
    """語句照合の真理値表（境界・数・ハイフン・折り返し）。"""
    PAGE = "ADC クロックは最大 48 MHz、最小 1 MHz の範囲で使う。"

    def hit(self, anchor, page):
        return bool(index_docs.find_anchor(anchor, page))

    def test_word_and_number_boundaries(self):
        cases = [
            ("8 MHz、最小 1 MHz の範囲", self.PAGE, False),   # 48 の中の 8
            ("48 MHz、最小 1 MHz の範囲", self.PAGE, True),
            ("クロックは最大 48", self.PAGE, True),            # ADCクロック の中のクロック（日本語の端は境界を見ない）
            ("クロックは最大 48", "ADCクロックは最大 48 MHz", True),
            ("48 MHz の範囲", "値は 1.48 MHz の範囲", False),  # 小数の途中
            ("48 を書き込む", "0x48 を書き込む", False),        # 16進の途中
            ("8 ℃ まで下げる", "温度は -8 ℃ まで下げる", False),  # 符号を落とした値
            ("-8 ℃ まで", "温度は -8 ℃ まで下げる", True),
            ("-8 ℃ まで", "1-8 ℃ まで", False),              # 範囲の一部を負の数とみなさない
            ("48 MHz の範囲で", "0-48 MHz の範囲で", True),   # 範囲の上限
            ("最大 48", "最大 48.5 MHz", False),
            ("最大 48", "最大 48,000 Hz", False),
            ("最大 48", "最大 48h を書く", False),
            ("最大 48", "最大 48、最小 1", True),
            ("is 8 MHz max", "clock is 8 MHz max", True),       # 空白の後ろは境界
            ("8 MHz max", "clock is 8 MHz max", True),
            ("ADCEN ビットを 1 にすると", "ADCEN ビットを 1 にすると供給", True),
            ("ADCEN ビットを 1 にすると", "XADCEN ビットを 1 にすると", False),
        ]
        for anchor, page, want in cases:
            self.assertEqual(self.hit(anchor, page), want, (anchor, page))

    def test_one_valid_occurrence_is_enough(self):
        page = "最大 48 MHz、最小 1 MHz。別の表では 8 MHz、最小 1 MHz とする"
        self.assertTrue(self.hit("8 MHz、最小 1 MHz", page))

    def test_wrapped_japanese_and_spacing(self):
        self.assertTrue(self.hit("供給される", "ビットを 1 にすると供給\nされる。"))
        self.assertTrue(self.hit("1にすると供給", "ビットを 1 にすると供給される"))

    def test_hyphens(self):
        cases = [
            ("low-power mode", "the low-\npower mode", True),   # 行末ハイフンの折り返し
            ("lowpower mode", "the low-\npower mode", True),
            ("low-power mode entry", "low‐power mode entry", True),  # U+2010
            ("low-power mode entry", "low‑power mode entry", True),
            ("register map here", "regis-\nter map here", True),
            ("16-bit resolution is", "16-\nbit resolution is", True),
            ("0-48 MHz range", "0-\n48 MHz range", True),
            ("048 MHz range", "0-\n48 MHz range", False),       # 数字のハイフンは無視しない
            ("range 048 MHz", "range 0-48 MHz", False),
            ("8 dBm output", "-8 dBm output", False),
            ("8 dBm output", "−8 dBm output", False),      # U+2212 も符号
        ]
        for anchor, page, want in cases:
            self.assertEqual(self.hit(anchor, page), want, (anchor, page))

    def test_word_count_ignores_single_letters(self):
        self.assertLessEqual(index_docs.anchor_word_count("A D C"), 2)
        self.assertLessEqual(index_docs.anchor_word_count("A D C D E F G H"), 2)
        self.assertGreater(index_docs.anchor_word_count("ADC クロックは最大"), 2)
        self.assertLessEqual(index_docs.region_word_count("ADCRST"), 2)
        self.assertGreater(index_docs.region_word_count("PCC_ENR.ADCEN=1 にする"), 2)

    def test_search_prefers_whole_numbers(self):
        tmp = Path(tempfile.mkdtemp(prefix="dgc_s_"))
        self.addCleanup(shutil.rmtree, tmp, True)
        src = tmp / "n.txt"
        src.write_text("最大 48 MHz で使う\f別表 8 MHz で使う\f", encoding="utf-8")
        index_docs.build([str(src)], str(tmp / "idx"), ["n"])
        hits = index_docs.search(index_docs.load_index(tmp / "idx"), "8 MHz")["hits"]
        self.assertEqual([(h["page"], h["exact"]) for h in hits], [(2, True), (1, False)])


class TestFixes(Base):
    def find(self, res, section, code, ref=None):
        return [i for i in res[section] if i["code"] == code and (ref is None or i["ref"] == ref)]

    def test_anchor_inside_larger_number_fails(self):
        d = self.variant()
        self.fact(d, "F2")["cites"][0]["text"] = "8 MHz、最小 1 MHz の範囲で使う"
        res = self.verify(d)
        self.assertTrue(self.find(res, "errors", "ANCHOR_NOT_FOUND", "F2 の引用1"), res["errors"])

    def test_single_letter_anchor_is_too_short(self):
        for text, page in (("A D C", 1), ("A D C D E F G", 1), ("AD CR ST", 2)):
            d = self.variant()
            self.fact(d, "F2")["cites"] = [{"doc": "rm", "page": page, "text": text}]
            res = self.verify(d)
            self.assertTrue(self.find(res, "errors", "ANCHOR_TOO_SHORT", "F2 の引用1"), (text, res["errors"]))

    def test_two_word_anchor_is_too_short_even_if_absent(self):
        # ページにない2語の語句も「見つからない」ではなく「短すぎる」と示す（語数の検査はページを見る前）
        d = self.variant()
        self.fact(d, "F2")["cites"][0]["text"] = "XYZZY クロ"
        res = self.verify(d)
        self.assertTrue(self.find(res, "errors", "ANCHOR_TOO_SHORT", "F2 の引用1"), res["errors"])
        self.assertFalse(self.find(res, "errors", "ANCHOR_NOT_FOUND", "F2 の引用1"))

    def test_signed_value_needs_signed_origin(self):
        d = self.variant()
        self.setting(d, "S2")["value"] = "-48 MHz 以下"
        res = self.verify(d)
        self.assertTrue(self.find(res, "warnings", "SETTING_NUMBER_NO_ORIGIN", "S2"))

    def test_empty_revision_is_unknown(self):
        for rev in ("", "   "):
            d = self.variant()
            d["target"]["revision"] = rev
            res = self.verify(d)
            self.assertIn("ERRATA_NA_WITHOUT_REVISION", codes(res["errors"]), rev)
            self.assertIn("NO_REVISION", codes(res["human"]), rev)
        d = self.variant()
        d["target"]["revision"] = 2
        self.assertTrue(self.find(self.verify(d), "errors", "FIELD_INVALID", "target.revision"))

    def tampered_index(self, name, move_source=False):
        t = self.tmp / name
        shutil.copytree(self.index, t)
        j = json.loads((t / "index.json").read_text(encoding="utf-8"))
        j["docs"]["rm"]["pages"][0]["text"] += "\nADC クロックは最大 96 MHz まで使ってよい。\n"
        if move_source:
            j["docs"]["rm"]["source_path"] = str(self.tmp / "no_such" / "qx100_rm.txt")
        (t / "index.json").write_text(json.dumps(j, ensure_ascii=False), encoding="utf-8")
        return t

    def test_tampered_index_text_is_detected(self):
        idx = self.tampered_index("idx_tampered")
        d = self.variant()
        self.fact(d, "F2")["cites"][0]["text"] = "ADC クロックは最大 96 MHz まで使ってよい"
        res = verify_proposal.verify(self.write_variant(d), idx, self.root)
        self.assertTrue(self.find(res, "errors", "DOC_INDEX_TEXT_MISMATCH", "rm"))
        self.assertTrue(self.find(res, "errors", "ANCHOR_NOT_FOUND", "F2 の引用1"))
        self.assertEqual(res["status"]["documents"]["rm"], "error")

    def test_untampered_index_text_is_verified(self):
        res = self.verify()
        self.assertNotIn("DOC_INDEX_TEXT_UNVERIFIED", codes(res["unverified"]))
        self.assertEqual(set(res["status"]["documents"].values()), {"ok"})
        self.assertTrue(self.find(res, "verified", "ANCHOR", "F2 の引用1"))

    def test_without_source_cites_are_unverified_not_ok(self):
        idx = self.tampered_index("idx_nosrc", move_source=True)
        d = self.variant()
        d["documents"][0]["path"] = "manual/nope.txt"
        self.fact(d, "F2")["cites"][0]["text"] = "ADC クロックは最大 96 MHz まで使ってよい"
        p = self.write_variant(d, "nosrc.json")
        res = verify_proposal.verify(p, idx, self.root)
        self.assertEqual(res["errors"], [])  # 部分合格（終了コード 0）の扱いは元のまま
        self.assertFalse(self.find(res, "verified", "ANCHOR", "F2 の引用1"))
        self.assertTrue(self.find(res, "unverified", "ANCHOR_INDEX_ONLY", "F2 の引用1"))
        self.assertTrue(self.find(res, "unverified", "DOC_INDEX_TEXT_UNVERIFIED", "rm"))
        self.assertEqual(res["status"]["cites"]["F2#0"], "partial")
        self.assertEqual(res["status"]["documents"]["rm"], "partial")
        self.assertEqual(res["status"]["cites"]["F16#0"], "ok")  # errata は元ファイルがあり照合できる
        proc = run_cli("verify_proposal.py", str(p), "--index", str(idx), "--root", str(self.root))
        self.assertEqual(proc.returncode, 0, proc.out)
        out = self.tmp / "nosrc.html"
        render_proposal.render(p, out, idx, self.root)
        h = out.read_text(encoding="utf-8")
        self.assertIn("未照合（索引の本文にはあるが、元ファイルと照合できていない）", h)

    def test_pdf_text_without_engine_is_unverified(self):
        pdf = self.tmp / "eng.pdf"
        pdf.write_bytes(make_pdf(["First page ADCEN", "Second page CONT"]))
        entry = {"kind": "pdf", "pages": [{"page": 1, "text": "x", "low_text": True}],
                 "source_sha256": index_docs.doc_sha256(pdf)}
        r = verify_proposal.Report()
        st = verify_proposal._check_index_text(r, "d", "d", entry, pdf, "ok", {}, {})  # 古い索引（方法の記録なし）
        self.assertEqual(st, "partial")
        self.assertIn("古い索引", r.items["unverified"][0]["msg"])
        entry["pdf_engine"] = "pypdf"
        with mock.patch("importlib.util.find_spec", return_value=None), mock.patch("shutil.which", return_value=None):
            r = verify_proposal.Report()
            st = verify_proposal._check_index_text(r, "d", "d", entry, pdf, "ok", {}, {})
        self.assertEqual(st, "partial")
        self.assertEqual(codes(r.items["unverified"]), {"DOC_INDEX_TEXT_UNVERIFIED"})
        self.assertEqual(r.items["errors"], [])

    @unittest.skipUnless(importlib.util.find_spec("pypdf"), "pypdf がない")
    def test_pdf_index_records_engine_and_rebuilds(self):
        pdf = self.tmp / "eng2.pdf"
        pdf.write_bytes(make_pdf(["First page ADCEN", "Second page CONT"]))
        out = self.tmp / "idx_eng"
        index_docs.build([str(pdf)], str(out), ["d"], "pypdf")
        entry = index_docs.load_index(out)["docs"]["d"]
        self.assertEqual(entry["pdf_engine"], "pypdf")
        r = verify_proposal.Report()
        self.assertEqual(verify_proposal._check_index_text(r, "d", "d", entry, pdf, "ok", {}, {}), "ok")
        entry["pages"][0]["text"] = "tampered"
        r = verify_proposal.Report()
        self.assertEqual(verify_proposal._check_index_text(r, "d", "d", entry, pdf, "ok", {}, {}), "error")

    def test_utf16_crlf_is_decoded_before_newlines(self):
        u = self.tmp / "u16.txt"
        u.write_bytes(b"\xff\xfe" + "設定は不可です。\r\n「注意」\r\n".encode("utf-16-le"))
        self.assertEqual(verify_proposal.read_lines(u), ["設定は不可です。", "「注意」"])
        out = self.tmp / "idx_u16"
        index_docs.build([str(u)], str(out), ["u"])
        idx = index_docs.load_index(out)
        self.assertIn("不可", idx["docs"]["u"]["pages"][0]["text"])
        self.assertEqual(index_docs.search(idx, "不可")["total"], 1)
        # 「不」と「上」が同じハッシュにならない（バイトの 0x0D を改行とみなさない）
        v = self.tmp / "u16b.txt"
        v.write_bytes(b"\xff\xfe" + "設定は上可です。\r\n「注意」\r\n".encode("utf-16-le"))
        self.assertNotEqual(index_docs.text_sha256(u), index_docs.text_sha256(v))
        # CRLF と LF は同じハッシュ。0x0D を含まない UTF-16 はハッシュの定義が以前と同じ
        w = self.tmp / "u16lf.txt"
        w.write_bytes(b"\xff\xfe" + "設定は不可です。\n「注意」\n".encode("utf-16-le"))
        self.assertEqual(index_docs.text_sha256(u), index_docs.text_sha256(w))
        x = self.tmp / "u16plain.txt"
        x.write_bytes(b"\xff\xfe" + "監視\n".encode("utf-16-le"))
        self.assertEqual(index_docs.text_sha256(x), hashlib.sha256(x.read_bytes()).hexdigest())

    def test_doc_id_collision_stops(self):
        base = self.tmp / "coll"
        (base / "a").mkdir(parents=True)
        (base / "b").mkdir()
        (base / "a" / "rm.txt").write_text("first manual ALPHA\n", encoding="utf-8")
        (base / "b" / "rm.txt").write_text("second manual BETA\n", encoding="utf-8")
        (base / "マニュアル_v1.txt").write_text("GAMMA\n", encoding="utf-8")
        (base / "エラッタ_v1.txt").write_text("DELTA\n", encoding="utf-8")
        out = base / "idx"
        for files in ([base / "a" / "rm.txt", base / "b" / "rm.txt"],
                      [base / "マニュアル_v1.txt", base / "エラッタ_v1.txt"]):
            with self.assertRaises(index_docs.UsageError) as e:
                index_docs.build([str(f) for f in files], str(out))
            self.assertIn("--id", str(e.exception))
            self.assertFalse((out / "index.json").exists())
        index_docs.build([str(base / "a" / "rm.txt")], str(out))
        with self.assertRaises(index_docs.UsageError) as e:
            index_docs.build([str(base / "b" / "rm.txt")], str(out))
        self.assertIn("別の資料", str(e.exception))
        (base / "a" / "rm.txt").write_text("first manual ALPHA v2\n", encoding="utf-8")
        index_docs.build([str(base / "a" / "rm.txt")], str(out))  # 同じ元ファイルの作り直しは可
        idx = index_docs.load_index(out)
        self.assertEqual(index_docs.search(idx, "ALPHA v2")["total"], 1)
        proc = run_cli("index_docs.py", "build", str(base / "a" / "rm.txt"), str(base / "b" / "rm.txt"),
                       "-o", str(base / "idx2"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--id", proc.err)

    # -- 変異で生き残った所を押さえる
    def test_add_setting_must_be_covered(self):
        d = self.variant()
        sid = next(s["id"] for s in d["settings"] if s["status"] == "add")
        for v in d["verification"]:
            v["covers"] = [x for x in v["covers"] if x != sid]
        self.assertTrue(self.find(self.verify(d), "errors", "NOT_COVERED", sid))

    def test_human_gate_look_at_must_exist(self):
        d = self.variant()
        d["human_gate"][0]["look_at"] = ["F999"]
        self.assertTrue(self.find(self.verify(d), "errors", "REF_MISSING", "human_gate[0]"))

    def test_computed_value_goes_to_human_not_warning(self):
        d = self.variant()
        self.setting(d, "S7")["value"] = "20 us"
        self.setting(d, "S7")["why"] = "資料の 10 us の 2 倍 = 20 us とする"
        res = self.verify(d)
        self.assertTrue(self.find(res, "human", "VALUE_COMPUTED", "S7"))
        self.assertFalse(self.find(res, "warnings", "SETTING_NUMBER_NO_ORIGIN", "S7"))

    @unittest.skipUnless(shutil.which("git"), "git がない")
    def test_git_result_is_compared_with_builtin(self):
        before = ["a", "b", "c"]
        patch = "--- a/x.c\n+++ b/x.c\n@@ -1,3 +1,3 @@\n a\n-b\n+B\n c\n"
        ok, _ = verify_proposal.git_apply_check(shutil.which("git"), "x.c", before, patch, 1, ["a", "B", "c"])
        self.assertTrue(ok)
        ok, msg = verify_proposal.git_apply_check(shutil.which("git"), "x.c", before, patch, 1, ["a", "X", "c"])
        self.assertFalse(ok)
        self.assertIn("違う", msg)

    def test_each_mutation_changes_the_proposal(self):
        ctx = {"index": index_docs.load_index(self.index), "root": self.root}
        for kind, _label, _expect in mutate_proposal.KINDS:
            d = self.variant()
            mutate_proposal.MUTATORS[kind](d, random.Random(1), ctx)
            self.assertNotEqual(d, self.proposal, kind)

    def test_ai_view_hidden_until_opened(self):
        out = self.tmp / "aiview.html"
        render_proposal.render(self.proposal_path, out, self.index, self.root)
        h = out.read_text(encoding="utf-8")
        boxes = re.findall(r'<div class="aiview" id="ai-\d+"[^>]*>', h)
        self.assertTrue(boxes)
        for b in boxes:
            self.assertRegex(b, r"\shidden>")


class TestOutputGuard(Base):
    def render_cli(self, out, *extra):
        return run_cli("render_proposal.py", str(self.proposal_path), *extra, "-o", str(out))

    def test_refuses_to_overwrite_inputs(self):
        targets = [self.proposal_path, self.root / "src" / "adc.c", self.index / "index.json",
                   self.work / "manual" / "qx100_rm.txt"]
        for t in targets:
            before = t.read_bytes()
            for extra in ((), ("--index", str(self.index), "--root", str(self.root))):
                proc = self.render_cli(t, *extra)
                self.assertEqual(proc.returncode, 2, (t, proc.out, proc.err))
                self.assertIn("上書きしません", proc.err)
                self.assertEqual(t.read_bytes(), before, t)
        with self.assertRaises(verify_proposal.UsageError):
            render_proposal.render(self.proposal_path, self.proposal_path)

    def test_new_file_and_own_html_can_be_written(self):
        out = self.root / "proposal_new.html"
        self.addCleanup(lambda: out.unlink() if out.exists() else None)
        for _ in range(2):  # 2回目は、以前このツールが作った HTML の更新
            proc = self.render_cli(out, "--index", str(self.index), "--root", str(self.root))
            self.assertEqual(proc.returncode, 0, proc.out + proc.err)
        self.assertIn('<meta name="generator" content="render_proposal.py">', out.read_text(encoding="utf-8"))
        old = self.tmp / "old_style.html"  # 生成の印（meta）がない古い版の出力も更新できる
        old.write_text("<!DOCTYPE html>\n<html><body><footer><p>render_proposal.py が生成した単一の HTML です。"
                       "</p></footer></body></html>\n", encoding="utf-8")
        self.assertEqual(self.render_cli(old).returncode, 0)
        fake = self.tmp / "fake.html"  # 印の文があっても HTML でなければ守る（このスクリプト自身など）
        fake.write_text("x = 'render_proposal.py が生成した単一の HTML'\n", encoding="utf-8")
        self.assertEqual(self.render_cli(fake).returncode, 2)


class TestRobustness(Base):
    """JSON の値の型が違っても traceback で落ちず、誤りとして報告する。"""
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
        base = self.proposal
        real_which = shutil.which
        no_git = lambda name, *a, **k: None if name == "git" else real_which(name, *a, **k)  # noqa: E731
        n = 0
        with mock.patch.object(verify_proposal.shutil, "which", no_git):
            for path in list(self.paths(base))[1:]:
                for sub in self.SUBS:
                    d = copy.deepcopy(base)
                    cur = d
                    for k in path[:-1]:
                        cur = cur[k]
                    cur[path[-1]] = sub
                    try:
                        res = verify_proposal.verify_data(d, self.work, self.index, self.root)
                        if sub in (["x"], {"a": 1}):
                            render_proposal.render_html(d, res, self.root)
                    except Exception as e:  # noqa: BLE001 何が起きても失敗として示す
                        self.fail(f"{path} = {sub!r} で {type(e).__name__}: {e}")
                    n += 1
        self.assertGreater(n, 1000)

    def test_broken_index_is_usage_error(self):
        t = self.tmp / "idx_broken"
        t.mkdir()
        for bad in ({"schema": 1, "docs": {"rm": {"pages": [["x"]]}}}, {"schema": 1, "docs": {"rm": []}}, []):
            (t / "index.json").write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaises(index_docs.UsageError):
                verify_proposal.verify(self.proposal_path, t, self.root)


def make_pdf(page_texts: list[str]) -> bytes:
    """文字だけの最小の PDF を作る（ASCII のみ、圧縮なし）。"""
    objs = []
    n_pages = len(page_texts)
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n_pages))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n_pages} >>".encode())
    font_obj = 3 + 2 * n_pages
    for i, text in enumerate(page_texts):
        esc = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 18 Tf 72 720 Td ({esc}) Tj ET".encode()
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                    f"/Resources << /Font << /F1 {font_obj} 0 R >> >> /Contents {4 + 2 * i} 0 R >>".encode())
        objs.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


if __name__ == "__main__":
    unittest.main()
