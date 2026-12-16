#!/usr/bin/env python3
"""技術資料（PDF / Markdown / テキスト）のページ単位の索引を作り、検索・表示する。

使い方:
  python index_docs.py build <pdf|md|txt>... -o <索引フォルダ> [--id ID ...]
  python index_docs.py search <索引フォルダ> "語句 語句..." [--doc ID] [--limit N] [--json]
  python index_docs.py page <索引フォルダ> <文書ID> <ページ> [--image out.png]

- PDF は外部プログラム pdftotext（poppler または Xpdf）の `-layout` で文字を取り出す。
  無ければ明確に失敗する。PDF のしおり（目次）は標準ライブラリだけでは確実に読めないため読まず、
  見出しは本文の形から推定する（推定であることを索引に記録する）。
- md / txt は 60 行を 1 ページとみなす（元の資料のページ番号ではない）。
- 文字がほとんど取れないページは low_text として報告する（落とさない）。
- 索引には資料の本文が入る。-o は必須で、作った場所に `.gitignore`（内容 `*`）を置く。
- 文書IDが重なる（別の資料に同じID）と止まる。--id で付け直す。同じ元ファイルの作り直しは可。
- PDF は使った取り出し方法を索引に残す（照合で同じ方法で作り直すため）。

終了コード: 0 成功 / 1 失敗（見つからない・取り出せない など）/ 2 使い方の誤り
Python 3.10 以上・標準ライブラリのみ。
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

SCHEMA = 1
INDEX_FILE = "index.json"
LINES_PER_PAGE = 60
LOW_TEXT_CHARS = 20
TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".text"}
PAGE_UNIT_FF = "改ページ記号で区切ったページ（元のPDFと同じ番号か、最初に数ページ確かめること）"
PAGE_UNIT_TEXT = f"{LINES_PER_PAGE}行=1ページ（元の資料のページ番号ではない）"
PAGE_UNIT_PDF = "PDFのページ"
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
ABSENCE_NOTE = "見つからない＝存在しない、ではない。"
LAYOUT_NOTE = ("表・ビット配置・図は文字の取り出しで崩れることがある。"
               "数値やビット位置は、ページの画像（--image）か元の資料で確かめること。")


class UsageError(Exception):
    """使い方の誤り（終了コード 2）。"""


class ToolError(Exception):
    """処理の失敗（終了コード 1）。"""


# ---------------------------------------------------------------- 共通
def force_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


UTF16_BOMS = {b"\xff\xfe": "utf-16-le", b"\xfe\xff": "utf-16-be"}


def normalize_newlines_bytes(data: bytes) -> bytes:
    """BOM（UTF-8）を除き、改行を LF に統一する。

    UTF-16（BOM あり）はバイト列のまま置き換えると「不」(U+4E0D) の 0x0D まで改行とみなして
    「上」に化けるため、先に文字に直してから改行を統一し、同じ UTF-16 に戻す。
    0x0D を含まない UTF-16 のファイルは、以前と同じバイト列（同じハッシュ）になる。
    """
    enc = UTF16_BOMS.get(data[:2])
    if enc:
        try:
            text = data[2:].decode(enc)
        except UnicodeDecodeError:
            pass  # 壊れた UTF-16 は以前と同じ扱い
        else:
            return data[:2] + text.replace("\r\n", "\n").replace("\r", "\n").encode(enc)
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def text_sha256(path: Path) -> str:
    """テキスト（コード・md・txt）のハッシュ。BOM を除き、改行を LF に統一する。"""
    return hashlib.sha256(normalize_newlines_bytes(Path(path).read_bytes())).hexdigest()


def doc_sha256(path: Path) -> str:
    """資料のハッシュ。md/txt は改行を統一したもの、それ以外（PDF）はバイト列そのまま。"""
    path = Path(path)
    if path.suffix.lower() in TEXT_SUFFIXES:
        return text_sha256(path)
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


QUOTE_CHARS = "\"'`´‘’‚‛“”„‟「」『』〝〞〟＂＇‹›«»"


# ハイフンの字形の違い（U+2010 など）は "-" とみなす。U+00AD（ソフトハイフン）は見えない字なので消す
_HYPHENS = {ord(c): "-" for c in "‐‑‒–−﹣－"}
_HYPHENS[0xAD] = None
_ASCII_ALNUM = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789")
_DIGITS = frozenset("0123456789")


def _anchor_norm(text: str) -> tuple[str, list[bool], list[int], str]:
    """語句照合用の正規化。戻り値は（正規化した文字列, 各文字の前に空白・引用符があったか, 元の位置, NFKC 後の文字列）。

    - NFKC・大文字小文字無視・引用符除去・空白除去。空白を消すのは、日本語の折り返し
      （「供給\\nされる」）と、英数字と日本語の間の空白の揺れ（「1 にする」「1にする」）を吸収するため。
      消した位置は「区切りがあった」として残し、語の境界の判定に使う。
    - ハイフン: 英字-英字のハイフンは無いものとして扱う（low-power = lowpower、行末の low-\\npower も同じ）。
      数字にかかるハイフン（-8、0-48）は残す。行末で切れた「16-\\nbit」「0-\\n48」はハイフンを残してつなぐ。
    """
    t = unicodedata.normalize("NFKC", text or "").translate(_HYPHENS)
    out: list[str] = []
    gaps: list[bool] = []
    pos: list[int] = []
    gap = False
    n = len(t)
    i = 0
    while i < n:
        c = t[i]
        if c.isspace() or c in QUOTE_CHARS:
            gap = True
            i += 1
            continue
        if c == "-" and out and not gap:
            j = i + 1
            while j < n and t[j] in " \t":
                j += 1
            broke = j < n and t[j] in "\r\n"
            if broke:
                while j < n and t[j].isspace():
                    j += 1
            nxt = t[j] if j < n else ""
            prev = t[pos[-1]]
            if j == i + 1 or broke:
                if prev.isalpha() and nxt.isalpha():
                    i = j  # 英字-英字: ハイフンを無いものとする（区切りもない）
                    continue
                if broke and (prev.isalnum() or prev == "_") and (nxt.isalnum() or nxt == "_"):
                    out.append("-")
                    gaps.append(False)
                    pos.append(i)
                    i = j  # 行末のハイフン: 改行だけを消してつなぐ
                    continue
        for k, cc in enumerate(c.casefold()):
            out.append(cc)
            gaps.append(gap if k == 0 else False)
            pos.append(i)
        gap = False
        i += 1
    gaps.append(True)  # 末尾の後ろは区切り
    return "".join(out), gaps, pos, t


def norm_anchor(text: str) -> str:
    """語句照合用の正規化した文字列（引用符・空白を除き、大文字小文字・字形・英字間のハイフンの違いを無視）。"""
    return _anchor_norm(text)[0]


def _edge_ok(pn: str, gaps: list[bool], s: int, e: int, na: str) -> bool:
    """pn[s:e]（= na）の両端が語や数の途中でないか。端が英数字のときだけ見る。"""
    first, last = na[0], na[-1]
    if first in _ASCII_ALNUM and s > 0 and not gaps[s]:
        p = pn[s - 1]
        if p in _ASCII_ALNUM or p == "_":
            return False  # 48 の中の 8、0x48 の中の 48
        if first in _DIGITS:
            before = pn[s - 2] if s >= 2 and not gaps[s - 1] else ""
            if p in ".," and before in _DIGITS:
                return False  # 1.48 / 1,048 の途中
            if p in "-+" and not (before in _ASCII_ALNUM or before == "_"):
                return False  # -8 の符号を落とした 8（0-48 の範囲の 48 は可）
    if first in "-+" and len(na) > 1 and na[1] in _DIGITS and s > 0 and not gaps[s] \
            and (pn[s - 1] in _ASCII_ALNUM or pn[s - 1] == "_"):
        return False  # 語句の -8 が、範囲 1-8 の一部
    if last in _ASCII_ALNUM and e < len(pn) and not gaps[e]:
        nx = pn[e]
        if nx in _ASCII_ALNUM or nx == "_":
            return False  # 8 MHz の続きが英数字（48h、80 など）
        if last in _DIGITS and nx in ".," and e + 1 < len(pn) and not gaps[e + 1] and pn[e + 1] in _DIGITS:
            return False  # 48.5 / 48,000 の途中
    return True


class AnchorPage:
    """1ページ分の正規化を持ち回す（同じページを何度も正規化しない）。"""

    def __init__(self, text: str):
        self.norm, self.gaps, self.pos, self.nfkc = _anchor_norm(text)

    def find(self, anchor: str) -> list[str]:
        """語句が境界を満たして現れる箇所の、ページ側の元の文字列（NFKC 後）の一覧。"""
        na = norm_anchor(anchor)
        if not na:
            return []
        found = []
        start = self.norm.find(na)
        while start != -1:
            end = start + len(na)
            if _edge_ok(self.norm, self.gaps, start, end, na):
                found.append(self.nfkc[self.pos[start]:self.pos[end - 1] + 1])
            start = self.norm.find(na, start + 1)
        return found


def find_anchor(anchor: str, page_text: str) -> list[str]:
    """語句がページにあるか（境界つき）。あれば、ページ側で一致した部分の文字列を返す。"""
    return AnchorPage(page_text).find(anchor)


def anchor_word_count(text: str) -> int:
    """語句の語数の目安。英数字は2文字以上のまとまりを1語、日本語は2文字で1語と数える。
    1文字ずつ区切った「A D C」は語に数えない（区切りで語数を水増しできないようにする）。"""
    t = unicodedata.normalize("NFKC", text or "")
    latin = [w for w in re.findall(r"[A-Za-z0-9]+(?:[._+-][A-Za-z0-9]+)*", t) if len(w) >= 2]
    cjk = re.findall(r"[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]", t)
    return len(latin) + len(cjk) // 2


def region_word_count(text: str) -> int:
    """ページ側で一致した部分の語数。記号（_ . = など）でも区切り、2文字以上の英数字を1語と数える。
    語句を「A D C」「AD CE N」のように区切って、ページの1語に当てる水増しを防ぐ。"""
    t = unicodedata.normalize("NFKC", text or "")
    latin = re.findall(r"[A-Za-z0-9]{2,}", t)
    cjk = re.findall(r"[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]", t)
    return len(latin) + len(cjk) // 2


def squash_term(text: str) -> str:
    """検索用: 英数字と日本語の文字だけを残す（_ や - や空白、大文字小文字の揺れを吸収）。"""
    t = unicodedata.normalize("NFKC", text).casefold()
    return "".join(ch for ch in t if ch.isalnum())


def check_doc_id(doc_id: str) -> str:
    if not isinstance(doc_id, str) or not ID_RE.match(doc_id):
        raise UsageError(f"文書IDが不正です: {doc_id!r}（英数字と _ . - だけ、64文字まで）")
    return doc_id


def load_index(index_dir: Path) -> dict:
    p = Path(index_dir) / INDEX_FILE
    if not p.is_file():
        raise UsageError(f"索引が見つかりません: {p}（先に build で作ってください）")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise UsageError(f"索引を読めません: {p}: {e}") from e
    if not isinstance(data, dict) or data.get("schema") != SCHEMA or not isinstance(data.get("docs"), dict):
        raise UsageError(f"索引の形式が違います（schema {SCHEMA} を想定）: {p}")
    for did, doc in data["docs"].items():
        pages = doc.get("pages") if isinstance(doc, dict) else None
        if not isinstance(pages, list) or not all(
                isinstance(x, dict) and isinstance(x.get("page"), int) and not isinstance(x.get("page"), bool)
                and isinstance(x.get("text"), str) for x in pages) \
                or not isinstance(doc.get("id", did), str) or not isinstance(doc.get("page_unit", ""), str) \
                or not isinstance(doc.get("kind", ""), str) or not isinstance(doc.get("low_text_pages", []), list):
            raise UsageError(f"索引の形式が違います（文書 {did!r} のページの形が壊れている。作り直してください）: {p}")
        doc.setdefault("id", did)
    return data


def find_doc(index: dict, doc_id: str) -> dict:
    check_doc_id(doc_id)
    doc = index["docs"].get(doc_id)
    if doc is None:
        known = ", ".join(sorted(index["docs"])) or "（なし）"
        raise ToolError(f"索引に文書ID {doc_id!r} がありません。ある文書: {known}")
    return doc


# ---------------------------------------------------------------- build
def _id_from_path(path: Path) -> str:
    stem = unicodedata.normalize("NFKC", path.stem)
    cand = re.sub(r"[^A-Za-z0-9_.-]+", "_", stem).strip("_.-")
    if not cand:
        cand = "doc_" + hashlib.sha256(path.name.encode("utf-8")).hexdigest()[:8]
    return cand[:64]


def decode_text(data: bytes) -> tuple[str, str]:
    """文字コードを順に試す。戻り値は（本文, 使った文字コード）。最後の手段では読めない字を置き換える。"""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace"), "utf-16"
    for enc in ("utf-8", "cp932"):  # cp932 は Windows の Shift_JIS
        try:
            return data.decode(enc), enc
        except UnicodeDecodeError:
            pass
    return data.decode("utf-8", "replace"), "utf-8（読めない文字を置き換えた）"


def _read_text_file(path: Path) -> tuple[str, str]:
    text, enc = decode_text(normalize_newlines_bytes(path.read_bytes()))
    return text.replace("\r\n", "\n").replace("\r", "\n"), enc


HEADING_RE = re.compile(r"^\s{0,3}(\d+(?:\.\d+){0,4})\.?\s+(\S.{0,78})$")


def _guess_headings(lines: list[str], page: int, first_line: int) -> list[dict]:
    out = []
    for i, line in enumerate(lines):
        m = HEADING_RE.match(line)
        if m and len(line.strip()) <= 80 and not re.search(r"[。、，．]$", line.strip()):
            out.append({"page": page, "line": first_line + i, "level": m.group(1).count(".") + 1,
                        "title": line.strip()})
    return out


def _pages_from_text(text: str, markdown: bool) -> tuple[list[dict], list[dict]]:
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    pages, headings = [], []
    if not markdown and "\f" in text:  # PDFから保存したテキストは、改ページ記号でページが分かる
        chunks = text.split("\f")
        if chunks[-1].strip() == "":
            chunks.pop()
        line = 1
        for pno, chunk in enumerate(chunks, start=1):
            part = chunk.split("\n")
            pages.append({"page": pno, "line_start": line, "text": chunk})
            headings.extend(_guess_headings(part, pno, line))
            line += len(part) - 1
        return pages, headings
    for start in range(0, max(len(lines), 1), LINES_PER_PAGE):
        chunk = lines[start:start + LINES_PER_PAGE]
        pno = start // LINES_PER_PAGE + 1
        pages.append({"page": pno, "line_start": start + 1, "text": "\n".join(chunk)})
        if markdown:
            for i, line in enumerate(chunk):
                m = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line)
                if m:
                    headings.append({"page": pno, "line": start + 1 + i, "level": len(m.group(1)),
                                     "title": m.group(2)})
        else:
            headings.extend(_guess_headings(chunk, pno, start + 1))
    return pages, headings


def _pdftotext(path: Path) -> str:
    exe = shutil.which("pdftotext")
    if not exe:
        raise ToolError(
            "pdftotext が見つかりません。PDF の索引を作るには poppler（または Xpdf）の pdftotext を"
            "インストールし、PATH に入れてください。PDF 以外（md / txt）はそのまま扱えます。")
    with tempfile.TemporaryDirectory(prefix="dgc_pdf_") as tmp:
        src = path
        try:
            str(path).encode("ascii")
        except UnicodeEncodeError:
            # 日本語などを含むパスを開けない pdftotext があるため、ASCII 名の一時コピーを使う
            src = Path(tmp) / "input.pdf"
            shutil.copyfile(path, src)
        out = Path(tmp) / "out.txt"
        proc = subprocess.run([exe, "-layout", "-enc", "UTF-8", str(src), str(out)],
                              capture_output=True)
        if proc.returncode != 0 or not out.is_file():
            msg = proc.stderr.decode("utf-8", "replace").strip()
            raise ToolError(f"pdftotext が失敗しました（終了コード {proc.returncode}）: {path}\n{msg}")
        return out.read_bytes().decode("utf-8", "replace")


def _pdfminer(path: Path) -> str:
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LTTextContainer
    pages = []
    for page in extract_pages(str(path)):
        pages.append("".join(x.get_text() for x in page if isinstance(x, LTTextContainer)))
    return "\f".join(p.replace("\f", " ") for p in pages) + "\f"


def _pypdf(path: Path) -> str:
    from pypdf import PdfReader
    return "\f".join((p.extract_text() or "").replace("\f", " ") for p in PdfReader(str(path)).pages) + "\f"


PDF_ENGINES = ("pdftotext", "pypdf", "pdfminer")


def _pdf_to_text(path: Path, engine: str = "auto") -> tuple[str, str]:
    """使える方法を順に探す。何も自動で入れない。戻り値は（本文, 使った方法）。"""
    import importlib.util
    ready = {"pdftotext": shutil.which("pdftotext") is not None,
             "pypdf": importlib.util.find_spec("pypdf") is not None,
             "pdfminer": importlib.util.find_spec("pdfminer") is not None}
    use = next((e for e in PDF_ENGINES if ready[e]), None) if engine == "auto" else engine
    if use is None or not ready[use]:
        raise ToolError(
            f"PDF を文字にする手段が見つかりません（{engine}）。次のどれかを人が選んでください。"
            "(1) PDF閲覧ソフトで「テキストとして保存」した .txt を渡す。"
            "(2) 社内で許可された pypdf か pdfminer.six、または pdftotext を入れる。"
            "(3) MarkItDown などで .md に変換して渡す（元のPDFのページ番号は失われることがある）。"
            "md / txt は追加の道具なしで扱えます。")
    if use == "pdftotext":
        return _pdftotext(path), use
    try:
        return (_pypdf if use == "pypdf" else _pdfminer)(path), use
    except Exception as e:  # 壊れた・暗号化されたPDFなど、原因は部品ごとに違う
        raise ToolError(f"{use} で PDF を読めませんでした: {path}（{type(e).__name__}: {e}）")


def _pages_from_pdf(path: Path, engine: str = "auto") -> tuple[list[dict], list[dict], str]:
    raw, used = _pdf_to_text(path, engine)
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    chunks = raw.split("\f")
    if chunks and chunks[-1].strip() == "":
        chunks.pop()
    pages, headings = [], []
    for i, chunk in enumerate(chunks, start=1):
        pages.append({"page": i, "line_start": 1, "text": chunk})
        headings.extend(_guess_headings(chunk.split("\n"), i, 1))
    return pages, headings, used


ID_HINT = ("--id で資料ごとにIDを付けてください（資料と同じ順に繰り返す。例: build rm.pdf errata.pdf -o 索引 "
           "--id rm --id errata）。日本語だけの名前や、別のフォルダの同じ名前のファイルは、自動のIDが重なりやすい。")


def _same_file(a: Path, b: Path) -> bool:
    return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))


def _same_source(entry: dict, path: Path) -> bool:
    """索引の既存の項目が、この元ファイルから作ったものか（同じ場所か、同じ中身）。"""
    old = entry.get("source_path")
    if isinstance(old, str) and old and _same_file(Path(old), path):
        return True
    return entry.get("source_sha256") == doc_sha256(path)


def _pages_of(path: Path, kind: str, pdf_engine: str) -> tuple[list[dict], list[dict], str | None, str | None, bool]:
    """（ページ, 見出し, PDFで使った方法, 読んだ文字コード, 改ページ記号で区切ったか）。kind は pdf / md / txt。"""
    ff = False
    if kind == "pdf":
        pages, headings, used = _pages_from_pdf(path, pdf_engine)
        enc = None
    else:
        body, enc = _read_text_file(path)
        pages, headings = _pages_from_text(body, kind == "md")
        used = None
        ff = kind == "txt" and "\f" in body
    for p in pages:
        p["low_text"] = len(re.sub(r"\s+", "", p["text"])) < LOW_TEXT_CHARS
    return pages, headings, used, enc, ff


def _doc_entry(doc_id: str, path: Path, pdf_engine: str) -> tuple[dict, list[str]]:
    notes = []
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        kind = "pdf"
    elif suffix in TEXT_SUFFIXES:
        kind = "md" if suffix in {".md", ".markdown"} else "txt"
    else:
        raise UsageError(f"対応していない形式です: {path}（pdf / md / txt）")
    pages, headings, used, enc, ff = _pages_of(path, kind, pdf_engine)
    if kind == "pdf":
        notes.append(f"{path.name}: {used} で文字を取り出しました。表や段組みの崩れ方は方法によって違います。")
        unit = PAGE_UNIT_PDF
        heading_source = "本文の形から推定（PDFのしおりは読んでいない）"
    else:
        if enc != "utf-8":
            notes.append(f"{path.name}: 文字コードを {enc} と推定して読みました。文字化けがないか、数か所を確かめてください。")
        unit = PAGE_UNIT_FF if ff else PAGE_UNIT_TEXT
        if not ff:
            notes.append(f"{path.name}: 元の資料のページ番号は分かりません。p. は行数で区切った番号です。"
                         "引用には章や表の番号も書き、人が元の資料で確かめてください。")
        heading_source = "Markdown の # 見出し" if kind == "md" else "本文の形から推定"
    entry = {
        "id": doc_id, "source_path": str(path.resolve()), "source_name": path.name,
        "source_sha256": doc_sha256(path), "kind": kind, "page_unit": unit,
        "heading_source": heading_source, "headings": headings, "pages": pages,
        "low_text_pages": [p["page"] for p in pages if p["low_text"]],
        "built_at": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    if used:
        entry["pdf_engine"] = used  # 照合で同じ方法で作り直せるように残す
    return entry, notes


def rebuild_pages(entry: dict, path: Path) -> tuple[list[dict] | None, str]:
    """索引の項目と同じ作り方で、元ファイルからページを作り直す。

    戻り値は（ページ, 理由）。作り直せないときはページが None で、理由を返す（未照合として扱う）。
    """
    kind = entry.get("kind")
    if kind not in ("pdf", "md", "txt"):
        return None, f"索引の kind が不明（{kind!r}）"
    engine = "auto"
    if kind == "pdf":
        engine = entry.get("pdf_engine")
        if engine not in PDF_ENGINES:
            return None, "索引に PDF の文字の取り出し方法が記録されていない（古い索引）。build で作り直すと照合できる"
    try:
        pages = _pages_of(Path(path), kind, engine)[0]
    except (ToolError, UsageError, OSError) as e:
        return None, f"元ファイルから本文を作り直せない（{e}）"
    return pages, ""


def build(files: list[str], out_dir: str, ids: list[str] | None = None, pdf_engine: str = "auto") -> dict:
    if not files:
        raise UsageError("資料ファイルを1つ以上指定してください。")
    if ids and len(ids) != len(files):
        raise UsageError(f"--id の数（{len(ids)}）と資料の数（{len(files)}）が合いません。")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    gi = out / ".gitignore"
    if not gi.exists():
        gi.write_text("*\n", encoding="utf-8", newline="\n")
    index_path = out / INDEX_FILE
    if index_path.is_file():
        index = load_index(out)
    else:
        index = {"schema": SCHEMA, "tool": "index_docs.py", "docs": {}}
    report = {"index": str(out), "docs": [], "notes": []}
    # 文書IDの重なりを、何かを書き換える前にすべて確かめる（黙って上書きしない）
    planned: dict[str, Path] = {}
    for n, f in enumerate(files):
        path = Path(f)
        if not path.is_file():
            raise ToolError(f"資料が見つかりません: {path}")
        doc_id = check_doc_id(ids[n] if ids else _id_from_path(path))
        if doc_id in planned and not _same_file(planned[doc_id], path):
            raise UsageError(
                f"文書ID {doc_id!r} が {planned[doc_id]} と {path} で重なります（ファイル名から付けたIDが同じ）。"
                + ID_HINT)
        planned[doc_id] = path
        old = index["docs"].get(doc_id)
        if isinstance(old, dict) and not _same_source(old, path):
            raise UsageError(
                f"文書ID {doc_id!r} は、この索引ですでに別の資料 {old.get('source_path')!r} に使われています。"
                "同じ資料を作り直すときは同じIDのままでよく、別の資料なら別のIDを付けてください。" + ID_HINT)
    for doc_id, path in planned.items():
        entry, notes = _doc_entry(doc_id, path, pdf_engine)
        report["notes"].extend(notes)
        index["docs"][doc_id] = entry
        pages = entry["pages"]
        unit, kind, headings, heading_source, low = (entry["page_unit"], entry["kind"], entry["headings"],
                                                     entry["heading_source"], entry["low_text_pages"])
        report["docs"].append({"id": doc_id, "source": str(path), "kind": kind, "pages": len(pages),
                               "page_unit": unit, "headings": len(headings),
                               "heading_source": heading_source, "low_text_pages": low})
    tmp = index_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8", newline="\n")
    os.replace(tmp, index_path)
    report["notes"].append("索引には資料の本文が入っています。公開するフォルダに置かないでください"
                           "（.gitignore を置きました）。")
    if _inside_git_worktree(out):
        report["notes"].append("索引フォルダは git の作業フォルダの中にあります。.gitignore で除外していますが、"
                               "できれば作業フォルダの外に置いてください。")
    return report


def _inside_git_worktree(path: Path) -> bool:
    p = path.resolve()
    for parent in [p, *p.parents]:
        if (parent / ".git").exists():
            return True
    return False


# ---------------------------------------------------------------- search
def _line_hits(lines_sq: list[str], term: str) -> list[int]:
    return [i for i, s in enumerate(lines_sq) if term in s]


def search(index: dict, query: str, doc_id: str | None = None, limit: int = 20) -> dict:
    terms = [squash_term(t) for t in query.split()]
    terms = [t for t in terms if t]
    if not terms:
        raise UsageError("検索語が空です。")
    if limit < 1:
        raise UsageError("--limit は 1 以上にしてください。")
    docs = [find_doc(index, doc_id)] if doc_id else list(index["docs"].values())
    hits = []
    low_pages = 0
    for doc in docs:
        for p in doc["pages"]:
            if p.get("low_text"):
                low_pages += 1
            page_sq = squash_term(p["text"])
            if not all(t in page_sq for t in terms):
                continue
            lines = p["text"].split("\n")
            lines_sq = [squash_term(x) for x in lines]
            first = None
            score = 0
            # 「E1」で「E14」が、「8」で「48」が先に並ばないよう、数字で始まる・終わる語は
            # 前後が数字でない行を優先する（除外はしない。検索は見つけるためのもので、照合ではない）
            exact = [i for i, s in enumerate(lines_sq)
                     if all(re.search((r"(?<!\d)" if t[0].isdigit() else "") + re.escape(t)
                                      + (r"(?!\d)" if t[-1].isdigit() else ""), s) for t in terms)]
            for t in terms:
                where = _line_hits(lines_sq, t)
                score += len(where) if where else 1
                if where and (first is None or where[0] < first):
                    first = where[0]
            if exact:
                first = exact[0]
            if first is None:
                first = 0
            ctx = {"before": lines[first - 1].strip() if first > 0 else "",
                   "line": lines[first].strip() if lines else "",
                   "after": lines[first + 1].strip() if first + 1 < len(lines) else ""}
            same_line = any(all(t in s for t in terms) for s in lines_sq)
            hits.append({"doc": doc["id"], "page": p["page"], "page_unit": doc["page_unit"],
                         "line_in_page": first + 1, "source_line": p.get("line_start", 1) + first
                         if doc["kind"] != "pdf" else None,
                         "score": score + (5 if same_line else 0), "exact": bool(exact), "context": ctx,
                         "low_text": bool(p.get("low_text"))})
    hits.sort(key=lambda h: (not h["exact"], -h["score"], h["doc"], h["page"]))
    total = len(hits)
    result = {"query": query, "terms": terms, "total": total, "hits": hits[:limit],
              "doc": doc_id, "notes": []}
    if total == 0:
        result["notes"].append(
            ABSENCE_NOTE + "語の言い換え（略称・正式名・日本語と英語）、別の章、表や図の中、"
                           "文字を取り出せないページの可能性がある。")
        if low_pages:
            result["notes"].append(f"検索対象のうち {low_pages} ページは文字がほとんど取れていない（low_text）。"
                                   "そこに書かれていても見つからない。")
    elif total > limit:
        result["notes"].append(f"{total} 件中 {limit} 件を表示（--limit で増やせる）。")
    return result


# ---------------------------------------------------------------- page
def get_page(index: dict, doc_id: str, page_no: int) -> dict:
    doc = find_doc(index, doc_id)
    for p in doc["pages"]:
        if p["page"] == page_no:
            return {"doc": doc, "page": p}
    raise ToolError(f"{doc_id} にページ {page_no} はありません（1〜{len(doc['pages'])}、"
                    f"単位: {doc['page_unit']}）。")


def render_page_image(doc: dict, page_no: int, out_png: str) -> Path:
    if doc["kind"] != "pdf":
        raise ToolError("画像にできるのは PDF だけです（md / txt は元のファイルを開いて確かめてください）。")
    exe = shutil.which("pdftoppm")
    if not exe:
        raise ToolError("pdftoppm が見つかりません。ページを画像にするには poppler の pdftoppm を"
                        "インストールし、PATH に入れてください。代わりに元の PDF の該当ページを開いて"
                        "確かめてください。")
    src = Path(doc["source_path"])
    if not src.is_file():
        raise ToolError(f"元の PDF が見つかりません: {src}")
    if doc_sha256(src) != doc["source_sha256"]:
        raise ToolError(f"元の PDF が索引を作ったときと違います（ハッシュ不一致）: {src}。索引を作り直してください。")
    out = Path(out_png)
    with tempfile.TemporaryDirectory(prefix="dgc_img_") as tmp:
        tsrc = Path(tmp) / "input.pdf"
        shutil.copyfile(src, tsrc)
        prefix = Path(tmp) / "page"
        proc = subprocess.run([exe, "-f", str(page_no), "-l", str(page_no), "-png", "-r", "150",
                               "-singlefile", str(tsrc), str(prefix)], capture_output=True)
        made = Path(str(prefix) + ".png")
        if proc.returncode != 0 or not made.is_file():
            msg = proc.stderr.decode("utf-8", "replace").strip()
            raise ToolError(f"pdftoppm が失敗しました（終了コード {proc.returncode}）。{msg}")
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(made, out)
    return out


# ---------------------------------------------------------------- CLI
def _print_build(rep: dict) -> None:
    print(f"索引を作りました: {rep['index']}")
    for d in rep["docs"]:
        print(f"- {d['id']}: {d['source']}（{d['kind']}、{d['pages']} ページ、単位: {d['page_unit']}）")
        print(f"  見出し {d['headings']} 件（{d['heading_source']}）")
        if d["low_text_pages"]:
            pages = ", ".join(str(x) for x in d["low_text_pages"])
            print(f"  low_text（文字がほとんど取れないページ。図や画像だけの可能性）: {pages}")
    for n in rep["notes"]:
        print(f"注意: {n}")


def _print_search(res: dict) -> None:
    print(f"検索: {res['query']}（AND、大文字小文字・_ ・空白の違いは無視）")
    if res["total"] == 0:
        print("0 件。")
    for h in res["hits"]:
        where = f"{h['doc']} p.{h['page']}"
        if h["source_line"]:
            where += f"（元ファイル {h['source_line']} 行目付近、{h['page_unit']}）"
        mark = " [low_text]" if h["low_text"] else ""
        print(f"[{where}]{mark}")
        c = h["context"]
        if c["before"]:
            print(f"    前: {c['before']}")
        print(f"  >>> {c['line']}")
        if c["after"]:
            print(f"    後: {c['after']}")
    for n in res["notes"]:
        print(f"注意: {n}")


def main(argv: list[str] | None = None) -> int:
    force_utf8_stdio()
    ap = argparse.ArgumentParser(prog="index_docs.py", description="技術資料のページ単位の索引")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="索引を作る")
    b.add_argument("files", nargs="+")
    b.add_argument("-o", "--out", required=True, help="索引フォルダ（必須。公開するフォルダに作らない）")
    b.add_argument("--id", action="append", dest="ids", help="文書ID（資料と同じ順に繰り返し指定）")
    b.add_argument("--pdf-engine", choices=("auto", *PDF_ENGINES), default="auto",
                   help="PDFを文字にする方法（既定は使えるものを自動で選ぶ）")
    b.add_argument("--json", action="store_true")
    s = sub.add_parser("search", help="語句を探す")
    s.add_argument("index")
    s.add_argument("query")
    s.add_argument("--doc")
    s.add_argument("--limit", type=int, default=20)
    s.add_argument("--json", action="store_true")
    p = sub.add_parser("page", help="ページ全文を表示する")
    p.add_argument("index")
    p.add_argument("doc")
    p.add_argument("page", type=int)
    p.add_argument("--image", help="ページの画像を書き出す（pdftoppm が必要）")
    p.add_argument("--json", action="store_true")
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    try:
        if args.cmd == "build":
            rep = build(args.files, args.out, args.ids, args.pdf_engine)
            if args.json:
                print(json.dumps(rep, ensure_ascii=False, indent=1))
            else:
                _print_build(rep)
            return 0
        index = load_index(Path(args.index))
        if args.cmd == "search":
            res = search(index, args.query, args.doc, args.limit)
            if args.json:
                print(json.dumps(res, ensure_ascii=False, indent=1))
            else:
                _print_search(res)
            return 0
        got = get_page(index, args.doc, args.page)
        doc, pg = got["doc"], got["page"]
        img = None
        img_err = None
        if args.image:
            try:
                img = render_page_image(doc, args.page, args.image)
            except ToolError as e:
                img_err = str(e)
        if args.json:
            print(json.dumps({"doc": doc["id"], "page": pg["page"], "page_unit": doc["page_unit"],
                              "line_start": pg.get("line_start"), "low_text": pg.get("low_text"),
                              "text": pg["text"], "image": str(img) if img else None,
                              "image_error": img_err, "note": LAYOUT_NOTE}, ensure_ascii=False, indent=1))
        else:
            head = f"=== {doc['id']} p.{pg['page']}（単位: {doc['page_unit']}"
            if doc["kind"] != "pdf":
                head += f"、元ファイル {pg['line_start']} 行目から"
            print(head + "）===")
            print(pg["text"])
            print("=== ここまで ===")
            if pg.get("low_text"):
                print("注意: このページは文字がほとんど取れていない（low_text）。図や画像だけの可能性がある。")
            print(f"注意: {LAYOUT_NOTE}")
            if img:
                print(f"画像を書き出しました: {img}")
        if img_err:
            print(f"画像を作れませんでした: {img_err}", file=sys.stderr)
            return 1
        return 0
    except UsageError as e:
        print(f"使い方の誤り: {e}", file=sys.stderr)
        return 2
    except ToolError as e:
        print(f"失敗: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
