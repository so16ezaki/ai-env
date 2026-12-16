"""check_evidence.py のテスト。一時フォルダだけを使い、ネットワークには触れない。"""
import contextlib
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import check_evidence as ce  # noqa: E402

CLAIM = """---
type: Claim
title: テスト用の主張
status: draft
generated: {{"by": "claude-code/test", "at": "2026-12-16T12:00:00Z"}}
stale_after: {stale}
sources: [{{"id": "s1", "resource": "https://example.test/a", "title": "t", "x-audit-kind": "research", "x-audit-locator": "Abstract", "x-audit-anchors": {anchors}}}]
x-audit-impact: high
---
## 主張
本文です。
## 論拠
理由です。
## 反証・限界
限界です。
"""


def claim_text(stale="2099-01-01T00:00:00Z", anchors='["Hello World"]'):
    return CLAIM.format(stale=stale, anchors=anchors)


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "日本語フォルダ"
        (self.root / "evidence" / "claims").mkdir(parents=True)
        (self.root / "evidence" / "reviews").mkdir(parents=True)
        (self.root / "kit").mkdir()

    def claim(self, n=1, text=None, newline="\n"):
        text = claim_text() if text is None else text
        p = self.root / "evidence" / "claims" / f"C-{n:03d}.md"
        p.write_bytes(text.replace("\n", newline).encode("utf-8"))
        return p

    def review(self, name="C-001--a.json", **kw):
        p = self.root / "evidence" / "claims" / "C-001.md"
        d = {"claim": "C-001", "claim_sha256": ce.claim_hash(p), "by": "human:me",
             "at": "2026-12-16T12:00:00Z", "verdict": "accept", "checked": ["原典"], "note": ""}
        d.update(kw)
        (self.root / "evidence" / "reviews" / name).write_text(json.dumps(d), encoding="utf-8")

    def kit_md(self, text):
        (self.root / "kit" / "INSTALL.md").write_text(text, encoding="utf-8")

    def run_main(self, *args, fetch=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = ce.main(["--root", str(self.root), *args], fetch=fetch)
        return code, out.getvalue()

    def status(self, cid="C-001"):
        code, out = self.run_main("--json")
        return json.loads(out)["claims"][cid]["status"]


class OfflineTests(Base):
    def test_valid_passes(self):
        self.claim()
        self.kit_md("参照 [C-001]")
        code, out = self.run_main()
        self.assertEqual(code, 0, out)

    def test_crlf_and_lf_same_hash(self):
        a = self.claim(newline="\n")
        h1 = ce.claim_hash(a)
        b = self.claim(newline="\r\n")
        self.assertEqual(h1, ce.claim_hash(b))
        # BOM も無視
        a.write_bytes(b"\xef\xbb\xbf" + claim_text().encode("utf-8"))
        self.assertEqual(h1, ce.claim_hash(a))

    def test_hash_option(self):
        p = self.claim()
        code, out = self.run_main("--hash", "C-001")
        self.assertEqual(code, 0)
        self.assertIn(ce.claim_hash(p), out)

    def test_edit_makes_review_outdated(self):
        p = self.claim()
        self.review()
        self.assertEqual(self.status(), "human-reviewed")
        p.write_text(claim_text().replace("本文です", "書き換えた"), encoding="utf-8")
        self.assertEqual(self.status(), "unreviewed")
        code, out = self.run_main("--json")
        self.assertEqual(len(json.loads(out)["claims"]["C-001"]["outdated"]), 1)

    def test_agent_never_shown_as_human(self):
        self.claim()
        self.review(by="agent:claude-x")
        self.assertEqual(self.status(), "agent-reviewed")

    def test_human_beats_agent_label(self):
        self.claim()
        self.review("C-001--a.json", by="agent:claude-x")
        self.review("C-001--b.json", by="human:me")
        self.assertEqual(self.status(), "human-reviewed")

    def test_reject_beats_accept(self):
        self.claim()
        self.review("C-001--a.json", verdict="accept")
        self.review("C-001--b.json", verdict="reject", by="agent:m")
        self.assertEqual(self.status(), "rejected")

    def test_broken_reference_in_kit(self):
        self.claim()
        self.kit_md("[C-001] と [C-999]")
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("C-999", out)

    def test_empty_anchors_warn_offline(self):
        self.claim(1, claim_text(anchors="[]"))
        res = ce.run_check(self.root)
        self.assertTrue(any("照合できません" in w for w in res["warnings"]))
        self.claim(1)
        self.assertFalse(any("照合できません" in w for w in ce.run_check(self.root)["warnings"]))

    def test_unreferenced_is_warning_only(self):
        self.claim()
        code, out = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("参照されて", out)

    def test_malformed_frontmatter_clear_error(self):
        self.claim(text="---\ntype: Claim\nこれはコロンがない行\n---\n## 主張\nx\n")
        self.claim(2, text="タイトルだけで frontmatter がない\n")
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("C-001.md", out)
        self.assertIn("C-002.md", out)
        self.assertNotIn("Traceback", out)

    def test_expired(self):
        self.claim(text=claim_text(stale="2000-01-01T00:00:00Z"))
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("期限切れ", out)

    def test_bad_date_and_empty_section(self):
        self.claim(text=claim_text(stale="来年").replace("理由です。", ""))
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("stale_after", out)
        self.assertIn("論拠", out)

    def test_bad_review_format(self):
        self.claim()
        self.review(verdict="maybe")
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("verdict", out)

    def test_bad_review_json_no_traceback(self):
        self.claim()
        (self.root / "evidence" / "reviews" / "C-001--x.json").write_text("{壊れ", encoding="utf-8")
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", out)

    def test_bad_root_is_usage_error(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = ce.main(["--root", str(self.root / "ない")])
        self.assertEqual(code, 2)


class RegressionTests(Base):
    def test_kit_rule_on_rejected_claim_fails(self):
        self.claim(); self.kit_md("規則 [C-001]")
        self.review(verdict="reject")
        self.assertEqual(ce.run_check(self.root)["exit"], 1)

    def test_kit_rule_on_claim_under_revision_warns(self):
        self.claim(); self.kit_md("規則 [C-001]")
        self.review(verdict="revise")
        res = ce.run_check(self.root)
        self.assertEqual(res["exit"], 0)
        self.assertTrue(any("C-001" in w and "修正" in w for w in res["warnings"]))

    def test_own_ledger_without_kit_has_no_reference_noise(self):
        (self.root / "kit").rmdir()
        self.claim()
        self.assertEqual(ce.run_check(self.root)["warnings"], [])

    def test_empty_ledger_is_not_a_pass(self):
        self.assertEqual(ce.run_check(self.root)["exit"], 1)

    def test_typographic_quotes_match(self):
        self.claim(text=claim_text(anchors='["They aren\'t enforced"]'))
        res = ce.run_check(self.root, online=True, fetch=lambda u: "<p>They aren\u2019t enforced</p>")
        self.assertEqual(res["errors"], [])


class OnlineTests(Base):
    PAGE = "<html><body><p>Say  <b>HELLO</b>\n&amp; Hello&nbsp;World today</p></body></html>"

    def test_anchor_found_passes(self):
        self.claim(text=claim_text(anchors='["hello world", "say hello &"]'))
        self.kit_md("[C-001]")
        code, out = self.run_main("--online", fetch=lambda url: self.PAGE)
        self.assertEqual(code, 0, out)

    def test_missing_anchor_fails(self):
        self.claim(text=claim_text(anchors='["存在しない語句"]'))
        self.kit_md("[C-001]")
        code, out = self.run_main("--online", fetch=lambda url: self.PAGE)
        self.assertEqual(code, 1)
        self.assertIn("存在しない語句", out)

    def test_fetch_failure_is_unknown_exit3(self):
        self.claim()
        self.kit_md("[C-001]")

        def boom(url):
            raise OSError("network down")

        code, out = self.run_main("--online", fetch=boom)
        self.assertEqual(code, 3)
        self.assertIn("不明", out)

    def test_pdf_is_unknown(self):
        self.claim()
        self.kit_md("[C-001]")

        def pdf(url):
            raise ce.Unknown("PDF")

        code, _ = self.run_main("--online", fetch=pdf)
        self.assertEqual(code, 3)

    def test_error_beats_unknown(self):
        self.claim(text=claim_text(anchors='["存在しない"]'))
        self.claim(2)
        calls = []

        def f(url):
            calls.append(url)
            if len(calls) == 1:
                return self.PAGE
            raise OSError

        code, _ = self.run_main("--online", fetch=f)
        self.assertEqual(code, 1)

    def test_only_one_file_can_talk_to_the_network(self):
        repo = Path(ce.__file__).resolve().parent.parent
        bad = re.compile(r"^\s*(import|from)\s+(urllib|http|socket|ssl|ftplib|smtplib|requests|asyncio|webbrowser|socketserver)\b", re.M)
        found = sorted(p.name for d in ("tools", "kit") for p in (repo / d).rglob("*.py")
                       if "tests" not in p.parts and bad.search(p.read_text(encoding="utf-8")))
        self.assertIn(found, ([], ["fetch_sources.py"]))

    @unittest.skipUnless((Path(ce.__file__).parent / "fetch_sources.py").is_file(), "通信機能を入れていない")
    def test_real_fetcher_path_without_network(self):
        import fetch_sources

        def reply(data, ctype):
            r = mock.MagicMock()
            r.__enter__.return_value = r
            r.read.return_value = data
            r.headers.get.return_value = ctype
            r.headers.get_content_charset.return_value = "utf-8"
            return r
        self.claim()
        with mock.patch.object(fetch_sources.urllib.request, "urlopen", return_value=reply(self.PAGE.encode(), "text/html")):
            self.assertEqual(self.run_main("--online")[0], 0)
        with mock.patch.object(fetch_sources.urllib.request, "urlopen", return_value=reply(b"%PDF-1.4", "application/pdf")), \
                mock.patch.object(fetch_sources.shutil, "which", return_value=None):
            code, out = self.run_main("--online")
        self.assertEqual(code, 3)
        self.assertIn("pdftotext がない", out)
        with self.assertRaises(ce.Unknown):
            ce.load_fetcher()("file:///etc/hosts")

    def test_online_without_fetcher_is_refused(self):
        self.claim()
        with mock.patch.object(ce, "load_fetcher", return_value=None), contextlib.redirect_stderr(io.StringIO()) as e:
            code, _ = self.run_main("--online")
        self.assertEqual(code, 2)
        self.assertIn("外部通信の機能", e.getvalue())

    def test_offline_never_fetches(self):
        self.claim()

        def boom(url):
            raise AssertionError("ネットワークに触れた")

        code, _ = self.run_main(fetch=boom)
        self.assertEqual(code, 0)


class FixesTests(Base):
    """監査で見つかった穴の再発防止。"""

    def errors(self):
        return ce.run_check(self.root)["errors"]

    def test_short_and_list_references_are_checked(self):
        self.claim(1)
        self.claim(2)
        for text, missing in (("規則 [C-99]", "C-99"), ("規則 [C-998, C-999]", "C-999"), ("規則 [C-0999]", "C-0999"),
                              ("規則 [c-998]", "c-998"), ("規則 [C-001、C-998]", "C-998")):
            self.kit_md(text)
            errs = self.errors()
            self.assertTrue(any(f"[{missing}]" in e for e in errs), (text, errs))
        self.kit_md("[C-998, C-999]")
        self.assertEqual(sum("参照先" in e for e in self.errors()), 2)

    def test_valid_references_and_format_text_pass(self):
        self.claim(1)
        self.claim(2)
        self.kit_md("規則は `[C-NNN]` の形で結ぶ。[C-NNN] と書く。複数は [C-001, C-002]、続けて [C-001][C-002]。"
                    "リンク [C-001](evidence/claims/C-001.md)。[注意] や [C-NNN, C-MMM] は参照ではない。")
        res = ce.run_check(self.root)
        self.assertEqual(res["errors"], [])
        self.assertFalse(any("参照されていません" in w for w in res["warnings"]))

    def test_impossible_dates_are_errors_not_crash(self):
        self.claim(1, claim_text(stale="2027-13-01T00:00:00Z"))
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("stale_after", out)
        self.claim(1)
        self.review(at="2026-02-30T00:00:00Z")
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("at は", out)

    def test_wrong_json_types_are_errors_not_crash(self):
        self.claim(1)
        self.kit_md("[C-001]")
        for kw in ({"claim": ["C-001"]}, {"claim": {"a": 1}}, {"verdict": ["accept"]}, {"by": ["human:x"]},
                   {"at": 5}, {"checked": "x"}, {"claim_sha256": None}):
            for p in (self.root / "evidence" / "reviews").glob("*.json"):
                p.unlink()
            self.review(**kw)
            code, out = self.run_main()
            self.assertEqual(code, 1, (kw, out))
        for p in (self.root / "evidence" / "reviews").glob("*.json"):
            p.unlink()
        (self.root / "evidence" / "reviews" / "C-001--x.json").write_text("[1, 2]", encoding="utf-8")
        self.assertEqual(self.run_main()[0], 1)
        bad = claim_text().replace('"x-audit-kind": "research"', '"x-audit-kind": ["research"]')
        self.claim(1, bad)
        self.assertEqual(self.run_main()[0], 1)
        bad = claim_text().replace('"resource": "https://example.test/a"', '"resource": ["https://example.test/a"]')
        self.claim(1, bad)
        self.assertEqual(self.run_main()[0], 1)
        self.assertEqual(ce.run_check(self.root, online=True, fetch=lambda u: "x")["exit"], 1)

    def test_audit_kind_must_be_known(self):
        self.claim(1, claim_text().replace('"x-audit-kind": "research"', '"x-audit-kind": "blog"'))
        self.assertTrue(any("x-audit-kind" in e for e in self.errors()))

    def test_review_file_name_must_match_claim(self):
        self.claim(1)
        self.claim(2)
        self.kit_md("[C-001][C-002]")
        p2 = self.root / "evidence" / "claims" / "C-002.md"
        self.review("C-002--a.json")  # 中身は C-001
        errs = self.errors()
        self.assertTrue(any("C-002--a.json" in e and "C-002" in e and "C-001" in e for e in errs), errs)
        self.assertEqual(self.status("C-002"), "unreviewed")
        (self.root / "evidence" / "reviews" / "C-002--a.json").unlink()
        self.review("judgement.json")
        self.assertTrue(any("judgement.json" in e and "C-NNN--" in e for e in self.errors()))
        (self.root / "evidence" / "reviews" / "judgement.json").unlink()
        self.review("C-002--ok.json", claim="C-002", claim_sha256=ce.claim_hash(p2))
        self.assertEqual(self.errors(), [])

    def test_human_review_count_is_reported(self):
        self.claim(1)
        self.kit_md("[C-001]")
        code, out = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("人の判定: 0件", out)
        self.review("C-001--a.json", by="agent:m")
        self.assertIn("人の判定: 0件", self.run_main()[1])
        self.review("C-001--b.json", by="human:me")
        code, out = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("人の判定: 1件", out)
        self.assertEqual(json.loads(self.run_main("--json")[1])["human_reviews"], {"total": 1, "outdated": 0})
        self.claim(1, claim_text().replace("本文です。", "本文を変えた。"))
        self.assertIn("人の判定: 1件（うち outdated 1件）", self.run_main()[1])

    def test_online_anchor_needs_word_boundary(self):
        page = "<p>The clock runs at 48 MHz max, or 1.25 V.</p>"
        for anchor, ok in (("8 MHz max", False), ("48 MHz max", True), ("25 V", False), ("1.25 V", True),
                           ("runs at 48", True), ("clock run", False)):
            self.claim(text=claim_text(anchors=json.dumps([anchor])))
            self.kit_md("[C-001]")
            code, out = self.run_main("--online", fetch=lambda url: page)
            self.assertEqual(code == 0, ok, (anchor, out))


if __name__ == "__main__":
    unittest.main()
