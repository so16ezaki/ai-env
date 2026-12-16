#!/usr/bin/env python3
"""実装提案 proposal.json の機械照合。

照合するのは、記録と資料・コードの「文字列・ハッシュ・参照・差分の適用可否」だけ。
提案の内容（理由づけ、値の妥当性、設計判断）が正しいこと・安全であることは照合しない。
結果は「誤り」「警告」「照合済み」「未照合」「人の判断が必要」に分けて表示する。

使い方:
  python verify_proposal.py <proposal.json> --index <索引フォルダ> --root <コードのフォルダ> [--json]

- documents[].path が相対パスなら、proposal.json のあるフォルダから見たパスとして扱う。
- 差分は一時フォルダで適用を試す。作業コピーは変更しない。git があれば git apply でも確かめる。
- 索引の本文は、元ファイルから作り直して比べる。元ファイルや PDF の道具がなければ、引用は「未照合」にする。
- 語句は、語や数の途中（48 の中の 8、1.48 の中の 48 など）では一致としない。

終了コード: 0 機械照合で誤りなし / 1 誤りあり / 2 使い方の誤り
Python 3.10 以上・標準ライブラリのみ。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from decimal import Decimal, InvalidOperation
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import index_docs  # noqa: E402  同じフォルダのスクリプト

SCHEMA = 1
CATEGORIES = [
    "clock", "reset", "pin", "register_protection", "init_order", "timing", "interrupt", "dma",
    "memory_cache", "power_mode", "electrical", "safety_watchdog", "concurrency", "errata",
    "device_variant",
]
STATUSES = {"add", "exists", "not_applicable", "unknown"}
ORIGINS = {"user", "doc", "inferred"}
KINDS = {"text", "table", "figure"}
RESULTS = {"未実施", "合格", "不合格"}
WHERES = {"build", "simulation", "hardware"}
TOP_KEYS = {
    "request": str, "target": dict, "documents": list, "files": dict, "requirements": list,
    "facts": list, "settings": list, "changes": list, "verification": list, "risks": list,
    "unknowns": list, "human_gate": list,
}
DISCLAIMER = ("この照合は、記録された語句・ハッシュ・コード行・差分の適用可否を機械的に突き合わせたものです。"
              "提案の内容が正しいこと、安全であることは示しません。")
SECTIONS = [("errors", "誤り"), ("warnings", "警告"), ("verified", "照合済み"),
            ("unverified", "未照合"), ("human", "人の判断が必要")]
BIG_DECIMAL = 100

# 資料・説明文の数値（単位が続いてもよい。0x4001_2400 / 0010h / 48,000,000 も読む）
# 前が英数字でない「-」「\u2212」は符号として値に含める（-8 と 8 を別の値にする。範囲 0-48 の 48 は符号なし）
DOC_NUM_RE = re.compile(
    r"(?<![A-Za-z0-9_.])(?P<sign>[-\u2212](?=[0-9]))?(?:"
    r"(?P<hex>0[xX][0-9A-Fa-f][0-9A-Fa-f_']*)"
    r"|(?P<bin>0[bB][01][01_']*)"
    r"|(?P<hexh>\d[0-9A-Fa-f_]*[hH])(?![A-Za-z0-9_])"
    r"|(?P<dec>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d[\d_']*(?:\.\d+)?)"
    r")")
# コードの数値リテラル
CODE_NUM_RE = re.compile(
    r"(?<![A-Za-z0-9_.])(?:"
    r"(?P<hex>0[xX][0-9A-Fa-f][0-9A-Fa-f']*)"
    r"|(?P<bin>0[bB][01][01']*)"
    r"|(?P<dec>\d[\d']*(?:\.\d+)?)"
    r")[uUlLfF]{0,3}(?![A-Za-z0-9_])")
HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class UsageError(Exception):
    pass


class DiffError(Exception):
    pass


# ---------------------------------------------------------------- 結果の入れ物
class Report:
    def __init__(self) -> None:
        self.items = {k: [] for k, _ in SECTIONS}
        self.status = {"documents": {}, "cites": {}, "code": {}, "changes": {}, "files": {}}

    def add(self, section: str, code: str, ref: str, msg: str) -> None:
        self.items[section].append({"code": code, "ref": ref, "msg": msg})

    def err(self, code, ref, msg):
        self.add("errors", code, ref, msg)

    def warn(self, code, ref, msg):
        self.add("warnings", code, ref, msg)

    def ok(self, code, ref, msg):
        self.add("verified", code, ref, msg)

    def todo(self, code, ref, msg):
        self.add("unverified", code, ref, msg)

    def human(self, code, ref, msg):
        self.add("human", code, ref, msg)

    def as_dict(self) -> dict:
        d = {"disclaimer": DISCLAIMER}
        d.update(self.items)
        d["summary"] = {k: len(v) for k, v in self.items.items()}
        d["status"] = self.status
        return d


# ---------------------------------------------------------------- 小道具
def _s(x) -> str:
    return x if isinstance(x, str) else ""


def _list(x) -> list:
    return x if isinstance(x, list) else []


def safe_path(root: Path, rel) -> Path | None:
    """root の中を指す相対パスなら絶対パスを返す。外に出る・絶対パス・ドライブ指定は None。"""
    if not isinstance(rel, str) or not rel.strip() or "\x00" in rel:
        return None
    s = rel.replace("\\", "/")
    if s.startswith("/") or re.match(r"^[A-Za-z]:", s) or s.startswith("~"):
        return None
    if any(part == ".." for part in s.split("/")):
        return None
    root_r = root.resolve()
    full = (root_r / s).resolve()
    if full != root_r and root_r not in full.parents:
        return None
    return full


def norm_rel(rel: str) -> str:
    s = rel.replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return re.sub(r"/+", "/", s)


def read_lines(path: Path) -> list[str]:
    data = index_docs.decode_text(index_docs.normalize_newlines_bytes(path.read_bytes()))[0].replace("\r\n", "\n")
    lines = data.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def num_key(m: re.Match) -> str | None:
    neg = bool(m.groupdict().get("sign"))
    try:
        if m.group("hex"):
            v = Decimal(int(m.group("hex")[2:].replace("_", "").replace("'", ""), 16))
        elif m.group("bin"):
            v = Decimal(int(m.group("bin")[2:].replace("_", "").replace("'", ""), 2))
        elif "hexh" in m.groupdict() and m.group("hexh"):
            v = Decimal(int(m.group("hexh")[:-1].replace("_", ""), 16))
        else:
            v = Decimal(m.group("dec").replace(",", "").replace("_", "").replace("'", ""))
        if neg:
            v = -v
        if v == v.to_integral_value():
            return "i:%d" % int(v)
        return "d:" + format(v.normalize(), "f")
    except (ValueError, InvalidOperation, TypeError):
        return None


def abs_key(k: str) -> str:
    """符号を除いた値のキー（コードの単項マイナスは数値リテラルに含まれないため、差分の数値で使う）。"""
    return k[:2] + k[3:] if k[2:3] == "-" else k


def numbers_in(text: str, regex=DOC_NUM_RE) -> list[tuple[str, str]]:
    """(元の表記, 値のキー) の一覧。"""
    t = unicodedata.normalize("NFKC", text or "")
    out = []
    for m in regex.finditer(t):
        k = num_key(m)
        if k is not None:
            out.append((m.group(0), k))
    return out


def anchor_word_count(text: str) -> int:
    """語数の目安（1文字ずつの英数字は数えない）。index_docs.anchor_word_count と同じ。"""
    return index_docs.anchor_word_count(text)


def _in(x, coll) -> bool:
    """JSON の値の型が違っても（配列・オブジェクト）落ちない所属判定。"""
    try:
        return x in coll
    except TypeError:
        return False


def mentions(ident: str, texts: list[str]) -> bool:
    pat = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(ident) + r"(?![A-Za-z0-9_])")
    return any(pat.search(t or "") for t in texts)


# ---------------------------------------------------------------- 差分
def _hdr_path(raw: str) -> str:
    p = raw.split("\t")[0].strip()
    if len(p) >= 2 and p[0] == '"' and p[-1] == '"':
        p = p[1:-1].encode("latin-1", "backslashreplace").decode("unicode_escape").encode(
            "latin-1", "replace").decode("utf-8", "replace")
    return p


def parse_diff(text: str) -> dict:
    """unified diff を解釈する。{"patches":[{old,new,hunks}], "extra_paths":[...], "strip":1|0}"""
    if not isinstance(text, str) or not text.strip():
        raise DiffError("差分が空です。")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    patches, extra = [], []
    cur = None
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("diff --git "):
            extra.extend(line[len("diff --git "):].split())
            cur = None
            i += 1
            continue
        if line.startswith(("index ", "new file mode", "deleted file mode", "old mode", "new mode",
                            "similarity index", "dissimilarity index")):
            i += 1
            continue
        if line.startswith(("rename from ", "rename to ", "copy from ", "copy to ")):
            raise DiffError("名前の変更・複製を含む差分は扱わない（変更ごとに1ファイルの内容の差分にする）。")
        if line.startswith("Binary files") or line.startswith("GIT binary patch"):
            raise DiffError("バイナリの差分は扱わない。")
        if line.startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ "):
            cur = {"old": _hdr_path(line[4:]), "new": _hdr_path(lines[i + 1][4:]), "hunks": []}
            patches.append(cur)
            i += 2
            continue
        if line.startswith("@@"):
            if cur is None:
                raise DiffError("ファイルの見出し（--- と +++）より前に @@ がある。")
            m = HUNK_RE.match(line)
            if not m:
                raise DiffError(f"@@ の行を読めない: {line[:60]}")
            os_, ol = int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1)
            ns, nl = int(m.group(3)), int(m.group(4) if m.group(4) is not None else 1)
            body = []
            co = cn = 0
            i += 1
            while i < len(lines) and (co < ol or cn < nl):
                b = lines[i]
                if b.startswith("\\"):
                    i += 1
                    continue
                if b == "":
                    b = " "
                tag = b[0]
                if tag == " ":
                    co += 1
                    cn += 1
                elif tag == "-":
                    co += 1
                elif tag == "+":
                    cn += 1
                else:
                    raise DiffError(f"差分の行の先頭が不正（' ' '+' '-' のどれでもない）: {b[:60]}")
                body.append(b)
                i += 1
            if co != ol or cn != nl:
                raise DiffError(f"@@ に書かれた行数と中身が合わない: {line[:60]}")
            while i < len(lines) and lines[i].startswith("\\"):
                i += 1
            cur["hunks"].append({"old_start": os_, "old_len": ol, "new_start": ns, "new_len": nl,
                                 "lines": body})
            continue
        if line.strip() == "" or cur is None:
            i += 1
            continue
        raise DiffError(f"差分として解釈できない行: {line[:60]}")
    if not patches:
        raise DiffError("差分にファイルの見出し（--- と +++）がない。")
    for p in patches:
        if not p["hunks"]:
            raise DiffError(f"中身（@@）のない差分: {p['new']}")
    strip = 1
    for p in patches:
        for key, pre in (("old", "a/"), ("new", "b/")):
            if p[key] != "/dev/null" and not p[key].startswith(pre):
                strip = 0
    for p in patches:
        for key in ("old", "new"):
            if p[key] != "/dev/null" and strip:
                p[key] = p[key][2:]
    extra = [x[2:] if strip and x[:2] in ("a/", "b/") else x for x in extra]
    return {"patches": patches, "extra_paths": extra, "strip": strip}


def apply_hunks(lines: list[str], hunks: list[dict]) -> tuple[list[str] | None, str]:
    out = list(lines)
    delta = 0
    notes = []
    for n, h in enumerate(hunks, start=1):
        old = [x[1:] for x in h["lines"] if x[0] in " -"]
        new = [x[1:] for x in h["lines"] if x[0] in " +"]
        want = (h["old_start"] - 1 if h["old_len"] else h["old_start"]) + delta
        pos = _find_block(out, old, want)
        if pos is None:
            return None, f"{n} 番目の @@（元の {h['old_start']} 行目付近）の文脈・削除行がファイルと一致しない"
        if pos != want:
            notes.append(f"{n} 番目の @@ は {pos - want:+d} 行ずれた位置で一致")
        out[pos:pos + len(old)] = new
        delta += len(new) - len(old) + (pos - want)
    return out, "、".join(notes)


def _find_block(lines: list[str], block: list[str], want: int) -> int | None:
    if not block:
        return max(0, min(want, len(lines)))
    n = len(block)
    last = len(lines) - n
    if last < 0:
        return None
    want = max(0, min(want, last))
    for dist in range(0, last + 1):
        for pos in (want - dist, want + dist) if dist else (want,):
            if 0 <= pos <= last and lines[pos:pos + n] == block:
                return pos
    return None


def git_apply_check(git: str, rel: str, before: list[str] | None, patch_text: str, strip: int,
                    expected: list[str] | None) -> tuple[bool, str]:
    """一時フォルダに LF のコピーを作り、git apply で実際に当てて結果を比べる。"""
    with tempfile.TemporaryDirectory(prefix="dgc_git_") as tmp:
        tmp_p = Path(tmp)
        tree = tmp_p / "tree"
        tree.mkdir()
        if before is not None:
            dst = tree / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(("\n".join(before) + "\n").encode("utf-8"))
        patch = tmp_p / "change.patch"
        body = patch_text.replace("\r\n", "\n").replace("\r", "\n")
        if not body.endswith("\n"):
            body += "\n"
        patch.write_bytes(body.encode("utf-8"))
        env = dict(os.environ)
        env["GIT_CEILING_DIRECTORIES"] = str(tmp_p)
        for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
            env.pop(k, None)
        proc = subprocess.run(
            [git, "-c", "core.autocrlf=false", "-c", "core.safecrlf=false", "apply",
             f"-p{strip}", str(patch)], cwd=str(tree), capture_output=True, env=env)
        msg = (proc.stderr or proc.stdout).decode("utf-8", "replace").strip()
        if proc.returncode != 0:
            return False, msg or f"git apply の終了コード {proc.returncode}"
        target = tree / rel
        if expected is None:
            return (not target.exists()), "git apply の後にファイルが残っている" if target.exists() else ""
        if not target.is_file():
            return False, "git apply が対象ファイルを作らなかった（パスの解釈が違う可能性）"
        got = read_lines(target)
        if got != expected:
            return False, "git apply の結果が内蔵の適用結果と違う"
        return True, ""


# ---------------------------------------------------------------- 索引の本文
def _page_sig(pages: list) -> list:
    return [(p.get("page"), p.get("text"), bool(p.get("low_text"))) for p in pages]


def _check_index_text(r: Report, did: str, label: str, idoc: dict, src_p: Path | None, state: str,
                      doc_pages: dict, doc_text_ok: dict) -> str:
    """索引の本文を、元ファイルから作り直したものと比べる。書き換えた索引で引用を通さないため。

    元ファイル（提案の path か、索引を作ったときの場所。どちらも索引のハッシュと一致するもの）が
    なければ未照合とし、引用は「照合済み」にしない。
    """
    doc_pages[did] = idoc["pages"]
    doc_text_ok[did] = False
    cands = []
    if src_p is not None:
        cands.append(src_p)
    sp = idoc.get("source_path")
    if isinstance(sp, str) and sp:
        cands.append(Path(sp))
    source = None
    for cand in cands:
        try:
            if cand.is_file() and index_docs.doc_sha256(cand) == idoc.get("source_sha256"):
                source = cand
                break
        except OSError:
            continue
    if source is None:
        r.todo("DOC_INDEX_TEXT_UNVERIFIED", did,
               f"資料 {did} の元ファイルがないため、索引の本文を元ファイルと照合できなかった（引用は未照合）")
        return "partial" if state == "ok" else state
    pages, why = index_docs.rebuild_pages(idoc, source)
    if pages is None:
        r.todo("DOC_INDEX_TEXT_UNVERIFIED", did,
               f"資料 {did} の索引の本文を元ファイルと照合できなかった（引用は未照合）: {why}")
        return "partial" if state == "ok" else state
    doc_pages[did] = pages
    doc_text_ok[did] = True
    if _page_sig(pages) != _page_sig(idoc["pages"]):
        r.err("DOC_INDEX_TEXT_MISMATCH", did,
              f"資料 {label} の索引の本文が、元ファイルから作り直したものと違う（索引が書き換えられたか、"
              "文字を取り出す道具の版が違う）。index_docs.py build で作り直す。引用は作り直した本文で照らした")
        return "error"
    return state


# ---------------------------------------------------------------- 本体
def verify(proposal_path, index_dir, root) -> dict:
    proposal_path = Path(proposal_path)
    if not proposal_path.is_file():
        raise UsageError(f"proposal.json が見つかりません: {proposal_path}")
    try:
        data = json.loads(proposal_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise UsageError(f"proposal.json を JSON として読めません: {e}") from e
    return verify_data(data, proposal_path.resolve().parent, index_dir, root)


def verify_data(data, base_dir, index_dir, root) -> dict:
    if not isinstance(data, dict):
        raise UsageError("proposal.json の最上位がオブジェクトではありません。")
    root = Path(root)
    if not root.is_dir():
        raise UsageError(f"--root のフォルダが見つかりません: {root}")
    index = index_docs.load_index(Path(index_dir))
    r = Report()
    base_dir = Path(base_dir)

    if data.get("schema") != SCHEMA:
        r.err("SCHEMA", "schema", f"schema が {SCHEMA} ではない: {data.get('schema')!r}")
    for key, typ in TOP_KEYS.items():
        if not isinstance(data.get(key), typ):
            r.err("FIELD_MISSING", key, f"{key} がない、または型が違う（{typ.__name__} を想定）")
    target = data.get("target") if isinstance(data.get("target"), dict) else {}
    revision = target.get("revision")
    if revision is not None and not isinstance(revision, str):
        r.err("FIELD_INVALID", "target.revision", f"target.revision は文字列か null にする: {revision!r}")
    # 空文字・空白だけの版は「不明」と同じに扱う（"" で errata の「該当なし」を通さない）
    revision_known = isinstance(revision, str) and bool(revision.strip())
    if not _s(target.get("device")).strip():
        r.err("FIELD_MISSING", "target.device", "対象の型番（target.device）がない")

    # ---- ID の重複と一覧
    ids: dict[str, str] = {}
    tables = {"requirements": {}, "facts": {}, "settings": {}, "changes": {}, "verification": {}}
    for name in tables:
        for n, item in enumerate(_list(data.get(name))):
            if not isinstance(item, dict):
                r.err("FIELD_INVALID", f"{name}[{n}]", "項目がオブジェクトではない")
                continue
            iid = item.get("id")
            if not isinstance(iid, str) or not iid.strip():
                r.err("FIELD_MISSING", f"{name}[{n}]", "id がない")
                continue
            if iid in ids:
                r.err("DUPLICATE_ID", iid, f"ID {iid} が {ids[iid]} と {name} で重複している")
                continue
            ids[iid] = name
            tables[name][iid] = item
    reqs, facts, settings = tables["requirements"], tables["facts"], tables["settings"]
    changes, verifs = tables["changes"], tables["verification"]

    def check_refs(owner: str, refs, table: dict, what: str) -> list[str]:
        good = []
        for x in _list(refs):
            if isinstance(x, str) and x in table:
                good.append(x)
            else:
                r.err("REF_MISSING", owner, f"{what} {x!r} が見つからない")
        if refs is not None and not isinstance(refs, list):
            r.err("FIELD_INVALID", owner, f"{what} の一覧が配列ではない")
        return good

    # ---- 資料
    docs = {}
    doc_pages: dict[str, list] = {}     # 引用を照らすページ（元ファイルから作り直せたら、そちら）
    doc_text_ok: dict[str, bool] = {}   # 照らす本文が元ファイル由来と確かめられたか
    for n, d in enumerate(_list(data.get("documents"))):
        if not isinstance(d, dict):
            r.err("FIELD_INVALID", f"documents[{n}]", "項目がオブジェクトではない")
            continue
        did = d.get("id")
        try:
            index_docs.check_doc_id(did)
        except index_docs.UsageError as e:
            r.err("FIELD_INVALID", f"documents[{n}]", str(e))
            continue
        if did in docs:
            r.err("DUPLICATE_ID", did, f"資料ID {did} が重複している")
            continue
        docs[did] = d
        label = f"{did}（{_s(d.get('title'))} 版 {_s(d.get('version')) or '未記載'}）"
        if not _s(d.get("version")).strip():
            r.warn("DOC_NO_VERSION", did, f"資料 {did} の版（version）が書かれていない")
        rec = _s(d.get("sha256")).lower()
        idoc = index["docs"].get(did)
        state = "ok"
        if idoc is None:
            r.err("DOC_NOT_IN_INDEX", did, f"資料 {did} が索引にない（index_docs.py build で入れる）")
            state = "error"
        elif idoc.get("source_sha256") != rec:
            r.err("DOC_INDEX_HASH_MISMATCH", did,
                  f"資料 {label} の記録ハッシュと索引を作った元ファイルのハッシュが違う（別の版で索引を作った可能性）")
            state = "error"
        src = d.get("path")
        src_p = None
        if isinstance(src, str) and src.strip():
            src_p = Path(src)
            if not src_p.is_absolute():
                src_p = base_dir / src_p
        if src_p is not None and src_p.is_file():
            actual = index_docs.doc_sha256(src_p)
            if actual != rec:
                r.err("DOC_HASH_MISMATCH", did, f"資料 {label} の元ファイルのハッシュが記録と違う: {src_p}")
                state = "error"
        else:
            r.warn("DOC_SOURCE_MISSING", did, f"資料 {label} の元ファイルが見つからない: {src!r}")
            r.todo("DOC_SOURCE_MISSING", did, f"資料 {did} の元ファイルのハッシュは照合できなかった")
            if state == "ok":
                state = "partial"
        if idoc is not None:
            state = _check_index_text(r, did, label, idoc, src_p, state, doc_pages, doc_text_ok)
        if state == "ok":
            r.ok("DOC_HASH", did, f"資料 {label}: 元ファイルと索引のハッシュが記録と一致し、索引の本文も元ファイルから作り直したものと一致")
        r.status["documents"][did] = state

    norm_pages: dict[tuple[str, int], index_docs.AnchorPage | None] = {}

    def page_anchor(did: str, page: int) -> index_docs.AnchorPage | None:
        key = (did, page)
        if key not in norm_pages:
            txt = None
            for p in doc_pages.get(did) or []:
                if p["page"] == page:
                    txt = index_docs.AnchorPage(p["text"])
                    break
            norm_pages[key] = txt
        return norm_pages[key]

    def page_low(did: str, page: int) -> bool:
        return any(p["page"] == page and p.get("low_text") for p in doc_pages.get(did) or [])

    # ---- 事実
    for fid, f in facts.items():
        cites = f.get("cites")
        if not isinstance(cites, list) or not cites:
            r.err("FACT_NO_CITES", fid, "資料の引用（cites）がない")
            cites = []
        if not _s(f.get("text")).strip():
            r.err("FIELD_MISSING", fid, "事実の文（text）がない")
        kind = f.get("kind")
        if not _in(kind, KINDS):
            r.err("FIELD_INVALID", fid, f"kind が text / table / figure のどれでもない: {kind!r}")
        elif kind in ("table", "figure") and f.get("image_checked") is not True:
            r.warn("FACT_TEXT_ONLY", fid,
                   f"{'表' if kind == 'table' else '図'}の事実を文字抽出だけで確認している（image_checked が真でない）。"
                   "画像か元の資料で確かめる")
        for n, c in enumerate(cites):
            key = f"{fid}#{n}"
            ref = f"{fid} の引用{n + 1}"
            r.status["cites"][key] = "error"
            if not isinstance(c, dict):
                r.err("FIELD_INVALID", ref, "引用がオブジェクトではない")
                continue
            did, page, text = c.get("doc"), c.get("page"), c.get("text")
            if not isinstance(did, str) or did not in docs:
                r.err("UNKNOWN_DOC", ref, f"documents にない資料ID: {did!r}")
                continue
            if did not in doc_pages:
                continue
            if not isinstance(page, int) or isinstance(page, bool):
                r.err("FIELD_INVALID", ref, f"page が整数ではない: {page!r}")
                continue
            if not isinstance(text, str) or not text.strip():
                r.err("FIELD_MISSING", ref, "語句（text）がない")
                continue
            if anchor_word_count(text) <= 2:
                r.err("ANCHOR_TOO_SHORT", ref,
                      f"語句が短すぎて根拠にならない（1〜2語）: 「{text}」。その行を特定できる長さにする")
                continue
            ap = page_anchor(did, page)
            if ap is None:
                total = len(doc_pages[did])
                r.err("PAGE_OUT_OF_RANGE", ref, f"{did} に p.{page} はない（1〜{total}）")
                continue
            hits = ap.find(text)  # 語や数の途中（48 の中の 8 など）では一致としない
            if hits:
                if max(index_docs.region_word_count(h) for h in hits) <= 2:
                    r.err("ANCHOR_TOO_SHORT", ref,
                          f"語句がページでは短い語にしか当たらない（「{hits[0][:40]}」）。その行を特定できる長さにする")
                    continue
                if doc_text_ok.get(did):
                    r.ok("ANCHOR", ref, f"{did} p.{page} に「{text}」がある")
                    r.status["cites"][key] = "ok"
                else:
                    r.todo("ANCHOR_INDEX_ONLY", ref,
                           f"{did} p.{page} の索引の本文に「{text}」はあるが、索引の本文を元ファイルと"
                           "照合できていないため未照合（元ファイルを置くか、索引を作り直して照合する）")
                    r.status["cites"][key] = "partial"
                if page_low(did, page):
                    r.todo("LOW_TEXT_PAGE", ref, f"{did} p.{page} は文字がほとんど取れないページ。画像で確かめる")
                continue
            elsewhere = [p["page"] for p in doc_pages[did]
                         if p["page"] != page and page_anchor(did, p["page"]).find(text)]
            if elsewhere:
                where = ", ".join(f"p.{x}" for x in elsewhere[:5])
                r.err("ANCHOR_WRONG_PAGE", ref,
                      f"「{text}」は {did} p.{page} にない（同じ語句は {where} にある）。ページを確かめる")
            else:
                r.err("ANCHOR_NOT_FOUND", ref, f"「{text}」は {did} p.{page} にも、この資料の他のページにもない")
    if facts:
        r.todo("FACT_MEANING", "facts",
               "事実の文（text）が引用の語句から正しく読み取れているかは照合していない（意味は未検証）")

    # ---- コードのファイル
    file_state: dict[str, list[str] | None] = {}
    recorded_files = data.get("files") if isinstance(data.get("files"), dict) else {}
    for rel, sha in recorded_files.items():
        full = safe_path(root, rel)
        if full is None:
            r.err("PATH_UNSAFE", rel, f"files のパスが --root の外を指す、または絶対パス: {rel!r}")
            continue
        if not full.is_file():
            r.err("FILE_MISSING", rel, f"files にあるファイルが見つからない: {rel}")
            r.status["files"][norm_rel(rel)] = "error"
            continue
        if index_docs.text_sha256(full) != _s(sha).lower():
            r.err("FILE_HASH_MISMATCH", rel,
                  f"{rel} のハッシュが記録と違う（提案を作った後にコードが変わった可能性）")
            r.status["files"][norm_rel(rel)] = "error"
        else:
            r.ok("FILE_HASH", rel, f"{rel}: ハッシュが記録と一致（改行は LF に統一して計算）")
            r.status["files"][norm_rel(rel)] = "ok"
    recorded_norm = {norm_rel(k) for k in recorded_files}

    def check_cite(cite, ref: str) -> bool:
        if not isinstance(cite, dict):
            r.err("FIELD_INVALID", ref, "コードの引用（code）がオブジェクトではない")
            return False
        path, line, text = cite.get("path"), cite.get("line"), cite.get("text")
        full = safe_path(root, path)
        if full is None:
            r.err("PATH_UNSAFE", ref, f"コードの引用のパスが --root の外を指す、または絶対パス: {path!r}")
            return False
        if not full.is_file():
            r.err("CITE_FILE_MISSING", ref, f"引用したファイルがない: {path}")
            return False
        if norm_rel(path) not in recorded_norm:
            r.warn("FILE_NOT_RECORDED", ref, f"{path} のハッシュが files に記録されていない")
        lines = read_lines(full)
        if not isinstance(line, int) or isinstance(line, bool) or not 1 <= line <= len(lines):
            r.err("CITE_LINE_OUT_OF_RANGE", ref, f"{path} に {line!r} 行目はない（{len(lines)} 行）")
            return False
        actual = lines[line - 1].strip()
        if not isinstance(text, str) or actual != text.strip():
            r.err("CITE_MISMATCH", ref, f"{path}:{line} の内容が引用と違う。実際: 「{actual[:80]}」")
            return False
        if not re.search(r"\w", actual):
            r.err("CITE_TRIVIAL", ref, f"{path}:{line} は空行か記号だけで、根拠にならない")
            return False
        r.ok("CODE_CITE", ref, f"{path}:{line} が引用と一致")
        return True

    # ---- 設定項目
    unknown_texts = [x for x in _list(data.get("unknowns")) if isinstance(x, str)]
    gate_texts = []
    for g in _list(data.get("human_gate")):
        if isinstance(g, dict):
            gate_texts += [_s(g.get("question")), _s(g.get("why"))]
            gate_texts += [x for x in _list(g.get("look_at")) if isinstance(x, str)]
    present = set()
    for sid, s in settings.items():
        cat = s.get("category")
        if cat in CATEGORIES:
            present.add(cat)
        else:
            r.warn("CATEGORY_UNKNOWN", sid, f"決められた category にない: {cat!r}")
        if not _s(s.get("item")).strip():
            r.err("FIELD_MISSING", sid, "設定項目の名前（item）がない")
        frefs = check_refs(sid, s.get("facts"), facts, "事実")
        status = s.get("status")
        chg = s.get("change")
        if chg is not None and not _in(chg, changes):
            r.err("REF_MISSING", sid, f"変更 {chg!r} が見つからない")
        code = s.get("code")
        code_ok = None
        if code is not None:
            code_ok = check_cite(code, sid)
            r.status["code"][sid] = "ok" if code_ok else "error"
        if status == "add":
            if not chg or not _in(chg, changes):
                r.err("ADD_NEEDS_CHANGE", sid, "status が add なのに、対応する変更（change）がない")
            if not frefs:
                r.err("ADD_NEEDS_FACTS", sid, "status が add なのに、資料の根拠（facts）がない")
        elif status == "exists":
            if code is None:
                r.err("EXISTS_NEEDS_CODE", sid, "status が exists なのに、既存コードの引用（code）がない")
        elif status == "not_applicable":
            if not _s(s.get("why")).strip():
                r.err("NA_NEEDS_WHY", sid, "status が not_applicable なのに、理由（why）がない")
            if cat == "errata" and not revision_known:
                r.err("ERRATA_NA_WITHOUT_REVISION", sid,
                      "target.revision（シリコン版）が null か空なので、errata を not_applicable と確定できない。"
                      "unknown にして人に確かめる")
            r.human("NOT_APPLICABLE", sid,
                    f"{sid}（{cat}）は「当てはまらない」とされている。理由が自分の状況に合うか確かめる")
        elif status == "unknown":
            if not (mentions(sid, unknown_texts) or mentions(sid, gate_texts)):
                r.err("UNKNOWN_NOT_LISTED", sid, f"status が unknown なのに、unknowns にも human_gate にも {sid} がない")
            r.human("SETTING_UNKNOWN", sid, f"{sid}（{cat}: {_s(s.get('item'))}）は未確定")
        else:
            r.err("STATUS_INVALID", sid, f"status が add / exists / not_applicable / unknown のどれでもない: {status!r}")
        if cat == "errata" and not revision_known and status != "not_applicable":
            r.human("ERRATA_NO_REVISION", sid, "シリコン版が未指定のため、どのエラッタが当てはまるか確定できない")
        # 値の数値の出所
        vnums = numbers_in(_s(s.get("value")))
        if vnums:
            corpus = set()
            for fr in frefs:
                f = facts[fr]
                corpus |= {k for _, k in numbers_in(_s(f.get("text")))}
                for c in _list(f.get("cites")):
                    if isinstance(c, dict):
                        corpus |= {k for _, k in numbers_in(_s(c.get("text")))}
            missing = [tok for tok, k in vnums if k not in corpus]
            if missing:
                why = _s(s.get("why"))
                if re.search(r"[=＝]|\d\s*[×x*/÷+-]\s*\d", why):
                    r.human("VALUE_COMPUTED", sid,
                            f"値の数値 {', '.join(missing)} は引用した事実にない。why の式で求めた値なら、式を確かめる")
                else:
                    r.warn("SETTING_NUMBER_NO_ORIGIN", sid,
                           f"値の数値 {', '.join(missing)} が、引用した事実の文・語句のどこにもない"
                           "（計算で求めたなら why に式を書く）")
            else:
                r.ok("SETTING_NUMBER", sid, f"{sid} の値の数値は引用した事実の中にある（値の選び方が適切かは未検証）")
    for cat in CATEGORIES:
        if cat not in present:
            r.err("CATEGORY_MISSING", cat,
                  f"category {cat} の設定項目がない。当てはまらないなら not_applicable と理由を書く")
    if settings:
        r.todo("SETTING_MEANING", "settings", "各設定項目の why と値の選び方が妥当かは照合していない（意味は未検証）")

    # ---- 変更
    corpus_nums: set[str] = set()
    for f in facts.values():
        corpus_nums |= {k for _, k in numbers_in(_s(f.get("text")))}
        for c in _list(f.get("cites")):
            if isinstance(c, dict):
                corpus_nums |= {k for _, k in numbers_in(_s(c.get("text")))}
    for s in settings.values():
        for key in ("item", "value", "why"):
            corpus_nums |= {k for _, k in numbers_in(_s(s.get(key)))}
    for q in reqs.values():
        corpus_nums |= {k for _, k in numbers_in(_s(q.get("text")))}
    for rel in recorded_files:
        full = safe_path(root, rel)
        if full is not None and full.is_file():
            corpus_nums |= {k for _, k in numbers_in("\n".join(read_lines(full)))}
    corpus_nums |= {abs_key(k) for k in corpus_nums}  # コードの -8 は「-」と数値リテラル 8 に分かれる

    git = shutil.which("git")
    if changes and not git:
        r.todo("GIT_MISSING", "changes",
               "git が見つからないため、差分は内蔵の厳格な適用検査だけで確かめた"
               "（git apply とは空白の扱いなどが違う場合がある）。git を入れると両方で確かめる")
    state: dict[str, list[str] | None] = {}  # 変更を順に当てた後の内容（一時的、メモリ上のみ）
    for cid, c in changes.items():
        r.status["changes"][cid] = "error"
        rrefs = check_refs(cid, c.get("requirements"), reqs, "要件")
        frefs = check_refs(cid, c.get("facts"), facts, "事実")
        if not rrefs and not frefs:
            r.err("CHANGE_NO_BASIS", cid, "根拠のない変更（facts も requirements もない）")
        rel = c.get("file")
        full = safe_path(root, rel)
        if full is None:
            r.err("PATH_UNSAFE", cid, f"変更するファイルのパスが --root の外を指す、または絶対パス: {rel!r}")
            continue
        rel = norm_rel(rel)
        try:
            parsed = parse_diff(c.get("diff"))
        except DiffError as e:
            r.err("DIFF_MALFORMED", cid, f"差分を解釈できない: {e}")
            continue
        bad = False
        for p in parsed["patches"]:
            for key in ("old", "new"):
                pth = p[key]
                if pth == "/dev/null":
                    continue
                if safe_path(root, pth) is None:
                    r.err("PATH_UNSAFE", cid, f"差分の見出しのパスが --root の外を指す、または絶対パス: {pth!r}")
                    bad = True
                elif norm_rel(pth) != rel:
                    r.err("DIFF_FILE_MISMATCH", cid, f"差分が {rel} 以外のファイルに触れている: {pth}")
                    bad = True
        for pth in parsed["extra_paths"]:
            if safe_path(root, pth) is None:
                r.err("PATH_UNSAFE", cid, f"diff --git の行のパスが --root の外を指す: {pth!r}")
                bad = True
        if bad:
            continue
        if rel in recorded_norm and r.status["files"].get(rel) == "error":
            r.warn("CHANGE_ON_CHANGED_FILE", cid, f"{rel} は記録のハッシュと違う。差分は今のファイルに対して確かめた")
        elif rel not in recorded_norm and full.exists():
            r.warn("FILE_NOT_RECORDED", cid, f"{rel} のハッシュが files に記録されていない")
        if rel not in state:
            state[rel] = read_lines(full) if full.is_file() else None
        before = state[rel]
        cur = before
        ok = True
        note = ""
        for p in parsed["patches"]:
            if p["old"] == "/dev/null":
                if cur is not None:
                    r.err("DIFF_DOES_NOT_APPLY", cid, f"新しいファイルを作る差分だが、{rel} はすでにある")
                    ok = False
                    break
                cur = []
            elif cur is None:
                r.err("DIFF_DOES_NOT_APPLY", cid, f"{rel} がないので差分を当てられない")
                ok = False
                break
            res, note = apply_hunks(cur, p["hunks"])
            if res is None:
                r.err("DIFF_DOES_NOT_APPLY", cid, f"{rel} に差分を当てられない: {note}")
                ok = False
                break
            cur = None if p["new"] == "/dev/null" else res
        if not ok:
            continue
        if git:
            g_ok, g_msg = git_apply_check(git, rel, before, c.get("diff"), parsed["strip"], cur)
            if not g_ok:
                r.err("DIFF_DOES_NOT_APPLY", cid, f"git apply で確かめると当てられない: {g_msg[:300]}")
                continue
        state[rel] = cur
        how = "内蔵の検査と git apply" if git else "内蔵の検査"
        extra = f"（{note}）" if note else ""
        r.ok("DIFF_APPLIES", cid, f"{rel} に差分を当てられる（{how}、一時フォルダで確認。作業コピーは未変更）{extra}")
        r.status["changes"][cid] = "ok"
        # 追加行の数値の出所
        unknown_nums = []
        for p in parsed["patches"]:
            for h in p["hunks"]:
                for line in h["lines"]:
                    if not line.startswith("+"):
                        continue
                    for m in CODE_NUM_RE.finditer(line[1:]):
                        k = num_key(m)
                        if k is None:
                            continue
                        is_hex = bool(m.group("hex") or m.group("bin"))
                        val = int(k[2:]) if k.startswith("i:") else None
                        if is_hex and val is not None and val <= 1:
                            continue
                        if not is_hex and (val is None or val < BIG_DECIMAL):
                            continue
                        if k not in corpus_nums:
                            unknown_nums.append(m.group(0))
        if unknown_nums:
            uniq = list(dict.fromkeys(unknown_nums))
            r.warn("DIFF_NUMBER_NO_ORIGIN", cid,
                   f"出所不明の数値: {', '.join(uniq)}（facts・settings・元のコードのどこにもない）")
    if changes:
        r.todo("CHANGE_MEANING", "changes", "差分が意図どおりに動くか・副作用がないかは照合していない")
        r.human("APPLY_GATE", "changes", "コードの変更は提案にとどまる。適用するかは人が差分を読んで決める")

    # ---- 要件
    for qid, q in reqs.items():
        origin = q.get("origin")
        if not _in(origin, ORIGINS):
            r.err("FIELD_INVALID", qid, f"origin が user / doc / inferred のどれでもない: {origin!r}")
        elif origin == "inferred":
            r.human("REQ_INFERRED", qid, f"{qid} はAIが推定した要件: 「{_s(q.get('text'))}」。依頼の意図に合うか確かめる")

    # ---- 検証
    covered = set()
    for vid, v in verifs.items():
        covers = _list(v.get("covers"))
        for x in covers:
            if isinstance(x, str) and (x in reqs or x in settings):
                covered.add(x)
            else:
                r.err("REF_MISSING", vid, f"covers にある {x!r} が要件にも設定項目にもない")
        res = v.get("result")
        if not _in(v.get("where"), WHERES):
            r.warn("FIELD_INVALID", vid, f"where が build / simulation / hardware のどれでもない: {v.get('where')!r}")
        if not _s(v.get("pass")).strip():
            r.err("FIELD_MISSING", vid, "合格条件（pass）がない")
        if not _in(res, RESULTS):
            r.err("FIELD_INVALID", vid, f"result が 未実施 / 合格 / 不合格 のどれでもない: {res!r}")
        elif res == "合格":
            if not _s(v.get("evidence")).strip():
                r.err("PASS_WITHOUT_EVIDENCE", vid, "「合格」と書かれているのに証拠（evidence）がない")
            else:
                r.todo("PASS_EVIDENCE", vid, f"{vid} は合格と記録され証拠もあるが、証拠が本物で合格条件を満たすかは照合していない")
        elif res == "不合格":
            r.human("VERIFY_FAILED", vid, f"{vid} は不合格と記録されている: {_s(v.get('what'))}")
        else:
            r.todo("VERIFY_NOT_RUN", vid, f"{vid}（{v.get('where')}）は未実施: {_s(v.get('what'))}")
    for qid in reqs:
        if qid not in covered:
            r.err("NOT_COVERED", qid, f"要件 {qid} を確かめる検証（verification）がない")
    for sid, s in settings.items():
        if s.get("status") == "add" and sid not in covered:
            r.err("NOT_COVERED", sid, f"追加する設定 {sid} を確かめる検証（verification）がない")

    # ---- 人の判断・不明点
    if not revision_known:
        r.human("NO_REVISION", "target.revision", "シリコン版が未指定。エラッタと版による違いを確定できない")
    if target.get("board") is None:
        r.human("NO_BOARD", "target.board", "ボードが未指定。ピン・クロック源・電気的条件はボードで変わる")
    for n, g in enumerate(_list(data.get("human_gate"))):
        if not isinstance(g, dict) or not _s(g.get("question")).strip():
            r.err("FIELD_INVALID", f"human_gate[{n}]", "question がない")
            continue
        for x in _list(g.get("look_at")):
            if not isinstance(x, str) or x not in ids:
                r.err("REF_MISSING", f"human_gate[{n}]", f"look_at の {x!r} が見つからない")
        r.human("HUMAN_GATE", f"human_gate[{n}]", _s(g.get("question")))
    unknowns = _list(data.get("unknowns"))
    if not unknowns:
        r.warn("NO_UNKNOWNS", "unknowns", "unknowns が空。分からないことが本当に何もないか見直す")
    for n, u in enumerate(unknowns):
        r.human("UNKNOWN", f"unknowns[{n}]", _s(u))
    if not _list(data.get("risks")):
        r.warn("NO_RISKS", "risks", "risks が空")
    return r.as_dict()


# ---------------------------------------------------------------- 表示
def format_text(res: dict, title: str) -> str:
    out = [f"提案の照合: {title}", f"注意: {res['disclaimer']}"]
    s = res["summary"]
    out.append(" / ".join(f"{label}: {s[key]} 件" for key, label in SECTIONS))
    for key, label in SECTIONS:
        out.append("")
        out.append(f"[{label}]")
        if not res[key]:
            out.append("  （なし）")
        for item in res[key]:
            out.append(f"  - {item['ref']} ({item['code']}): {item['msg']}")
    out.append("")
    if s["errors"]:
        out.append(f"結果: 機械照合で誤りが {s['errors']} 件ある。直してから人に渡す。")
    else:
        out.append("結果: 機械照合での誤りは 0 件。ただし「未照合」と「人の判断が必要」の項目は残っている。")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    index_docs.force_utf8_stdio()
    ap = argparse.ArgumentParser(prog="verify_proposal.py", description="proposal.json の機械照合")
    ap.add_argument("proposal")
    ap.add_argument("--index", required=True, help="index_docs.py build で作った索引フォルダ")
    ap.add_argument("--root", required=True, help="参照コードのフォルダ")
    ap.add_argument("--json", action="store_true")
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    try:
        res = verify(args.proposal, args.index, args.root)
    except (UsageError, index_docs.UsageError) as e:
        print(f"使い方の誤り: {e}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        print(format_text(res, args.proposal))
    return 1 if res["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
