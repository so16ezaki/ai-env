"""再開案内の範囲と副作用を一時フォルダで確認する。"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import resume


class ResumeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for task in ("view", "bridge", "other"):
            self.write(f"work/sample/{task}/index.html", "非公開")

    def write(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode("utf-8"))
        return path

    def report(self, status=0):
        lines = []
        self.assertEqual(resume.resume(self.root, "sample", lines.append), status)
        return "\n".join(lines)

    def test_workflow(self):
        self.write("work/sample/README.md", "[画面](view/index.html#x) [比較](bridge/index.html) [追加](other/index.html)")
        self.write("memo/sample/view.md", "\ufeff状態　検証中\r\n[画面](../../work/sample/view/index.html)\r\n非公開")
        self.write("records/sample/index.md", "[要求](requirements/view.md)")
        self.write("records/sample/requirements/view.md", "非公開")
        self.write("records/sample/evaluations/test.md", "[元](../requirements/view.md)")
        def snapshot():
            return {f: f.read_bytes() for f in self.root.rglob("*") if f.is_file()}
        before = snapshot()
        output = self.report()
        self.assertIn("入口  work/sample/view/index.html  work/sample/bridge/index.html", output)
        self.assertIn("memo/sample/view.md  [検証中]", output)
        self.assertIn("要求  records/sample/requirements/view.md", output)
        self.assertIn("評価  records/sample/evaluations/test.md", output)
        self.assertNotIn("非公開", output)
        self.assertNotIn("other/index.html", output)
        self.assertEqual(snapshot(), before)

    def test_missing_beyond_first_two_and_evaluation(self):
        self.write("work/sample/README.md", "[a](view/index.html) [b](bridge/index.html) [c](lost.html)")
        self.write("records/sample/evaluations/demo.md", "[x](../requirements/gone.md)")
        output = self.report(1)
        self.assertIn("対象内のリンク切れ 2 件", output)
        self.assertIn("work/sample/lost.html", output)
        self.assertIn("requirements/gone.md", output)

    def test_scope(self):
        self.write("work/sample/README.md", "[他](../foreign/secret.md) [他](../%66oreign/none) "
                   "[外](https://example.test/) [秘密](.env) [学習](../../records/human/log.md) "
                   "[絶対](C:/bad) [外](../../../bad) [外](%2F%2Fserver/share)\n"
                   "~~~\n[例](lost)\n~~~\n\x60[例](absent)\x60")
        self.write("records/human/log.md", "非公開")
        self.write("work/foreign/secret.md", "非公開")
        calls = []
        original = resume.kind

        def traced(path):
            calls.append(path.parts)
            return original(path)

        with mock.patch.object(resume, "kind", traced):
            result = self.report()
        for value in ("foreign", "human", ".env", "example.test", "非公開"):
            self.assertNotIn(value, result)
            self.assertFalse(any(value in parts for parts in calls))

    def test_customer_required(self):
        for name in ("", ".", "..", "a/b", "a\\b", "C:", "human", "HUMAN", "_common",
                     "sample.", "sample ", ".env", "NUL", "absent"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                resume.resume(self.root, name)
        run = subprocess.run([sys.executable, resume.__file__, str(self.root)], capture_output=True)
        self.assertEqual(run.returncode, 2)
        self.assertEqual(run.stdout, b"")

    def test_encoded_local_path(self):
        self.write("work/sample/README.md", "[入口](view/%E5%9B%B3%20A.html#view) [失敗](%ff)")
        self.write("work/sample/view/図 A.html", "非公開")
        self.assertIn("入口  work/sample/view/図 A.html", self.report())

    def test_large_document(self):
        self.write("work/sample/README.md", "[x](lost)" + " " * (256 * 1024))
        self.assertIn("省略", self.report())

    def test_hardlink(self):
        source = self.write("work/foreign/README.md", "[x](lost)")
        os.link(source, self.root / "work/sample/README.md")
        self.assertNotIn("案内  work/sample/README.md", self.report())

    def test_linked_folder(self):
        other = self.write("memo/foreign/view.md", "[x](lost)").parent
        alias = self.root / "memo/sample"
        if os.name == "nt":
            # 作成先とリンク先はどちらもこの試験の一時フォルダ内。
            import _winapi
            _winapi.CreateJunction(str(other), str(alias))
        else:
            alias.symlink_to(other, target_is_directory=True)
        self.assertIn("同名メモなし", self.report())

    def test_invalid_utf8(self):
        (self.root / "work/sample/README.md").write_bytes(b"\xff")
        run = subprocess.run([sys.executable, resume.__file__, str(self.root), "sample"], capture_output=True)
        self.assertEqual(run.returncode, 2)
        self.assertNotIn(b"Traceback", run.stderr)
