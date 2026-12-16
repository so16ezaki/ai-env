#!/usr/bin/env python3
"""コード地図 codemap.json の機械照合。

照合するのは機械で判定できる事実だけ（引用行・参照・ハッシュ・網羅率・任意で確認コマンド）。
AI が書いた説明（role / why / what / answer）の意味は照合しない。結果の表示でも、
説明の意味が正しいとは決して表示しない。

使い方:
  python verify_map.py codemap.json --root <project> [--json] [--run-checks]
                       [--timeout 秒] [--min-coverage 百分率]
  python verify_map.py --root <project> --hash src/a.py ...   (files 用のハッシュを表示)

終了コード: 0 機械照合で誤りなし / 1 誤りあり / 2 使い方の誤り
Python 3.10 以上・標準ライブラリのみ。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import keyword
import os
import re
import subprocess
import sys

SCHEMA = 1
SEMANTIC_STATUS = "unverified"
DISCLAIMER = (
    "この照合で確かめるのは、引用行・参照・ハッシュなどの機械的な事実だけです。"
    "AIの説明（role / why / what / answer）の意味は照合しておらず、未検証です。"
)
SEMANTIC_NOTE = "AIの説明・意味は未検証（意味の誤りは独立したレビューでしか見つかりません）。"

# 網羅率の対象とする「ソースファイル」の拡張子
SOURCE_EXTS = {
    ".py", ".pyw", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts",
    ".vue", ".svelte", ".go", ".rs", ".java", ".kt", ".kts", ".scala", ".groovy",
    ".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".cs", ".fs", ".vb",
    ".m", ".mm", ".swift", ".rb", ".php", ".pl", ".pm", ".lua", ".r", ".jl",
    ".dart", ".ex", ".exs", ".erl", ".hs", ".ml", ".clj", ".elm", ".zig", ".nim",
    ".sh", ".bash", ".zsh", ".ps1", ".psm1", ".bat", ".cmd", ".sql",
}
# 網羅率の走査で入らないフォルダ（名前が . で始まるものも入らない）
SKIP_DIRS = {
    "__pycache__", "node_modules", "venv", "env", "site-packages",
    "dist", "build", "target", "vendor",
}
DEFAULT_TIMEOUT = 30.0
PYTHON_NAMES = ("python", "python3")


# ---------------------------------------------------------------- 入出力の下準備
def force_utf8_stdio() -> None:
    """Windows のコンソールでも UTF-8 で出力する。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


UTF16_BOMS = {b"\xff\xfe": "utf-16-le", b"\xfe\xff": "utf-16-be"}


def normalize_bytes(data: bytes) -> bytes:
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


def hash_bytes(data: bytes) -> str:
    return hashlib.sha256(normalize_bytes(data)).hexdigest()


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


def split_lines(data: bytes) -> list[str]:
    """正規化済みのバイト列を行に分ける。splitlines() は \\x0c や U+2028 でも切るので使わない。"""
    return decode_text(normalize_bytes(data))[0].replace("\r\n", "\n").split("\n")


# ---------------------------------------------------------------- パスの安全確認
def check_rel_path(path) -> str | None:
    """地図に書かれたパスの形を確かめる。問題があれば理由を返す（ファイルには触れない）。"""
    if not isinstance(path, str) or not path:
        return "パスが空か、文字列ではありません"
    if "\x00" in path:
        return "パスに NUL 文字が含まれています"
    if "\\" in path:
        return "区切りは / を使ってください（\\ は使えません）"
    if path.startswith("/"):
        return "絶対パスは使えません（root からの相対パスにしてください）"
    if ":" in path:
        return "ドライブ名や : を含むパスは使えません"
    parts = path.split("/")
    if any(p == ".." for p in parts):
        return "「..」で root の外に出るパスは使えません"
    if any(p in ("", ".") for p in parts):
        return "空の区切りや「.」を含まない、正規の相対パスにしてください"
    return None


def resolve_in_root(root_real: str, path) -> tuple[str | None, str | None]:
    """(実パス, 理由)。root の外を指すものは実パスを返さない。"""
    reason = check_rel_path(path)
    if reason:
        return None, reason
    full = os.path.realpath(os.path.join(root_real, *path.split("/")))
    try:
        inside = os.path.normcase(os.path.commonpath([root_real, full])) == os.path.normcase(root_real)
    except ValueError:
        inside = False
    if not inside:
        return None, "root の外を指しています（リンク経由を含む）"
    return full, None


# ---------------------------------------------------------------- glob
def glob_to_regex(pattern: str) -> re.Pattern:
    """`**` と `*` と `?` を扱う簡易 glob。区切りは / 。"""
    if pattern.endswith("/"):
        pattern += "**"
    out = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def list_source_files(root_real: str) -> list[str]:
    found = []
    for dirpath, dirnames, filenames in os.walk(root_real):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS)
        for name in sorted(filenames):
            if os.path.splitext(name)[1].lower() in SOURCE_EXTS:
                rel = os.path.relpath(os.path.join(dirpath, name), root_real)
                found.append(rel.replace(os.sep, "/"))
    return sorted(found)


# ---------------------------------------------------------------- 照合本体
def _is_str(v) -> bool:
    return isinstance(v, str) and v.strip() != ""


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def word_in(symbol: str, line: str) -> bool:
    return re.search(r"(?<!\w)" + re.escape(symbol) + r"(?!\w)", line) is not None


# 言語の予約語（その言語では関数・型・変数の名前にできない語）。拡張子で言語を決める。
# 予約語は def の行にも use の行にも必ず現れるので、symbol にするとつながりを示さない。
_C = {"auto", "break", "case", "char", "const", "continue", "default", "do", "double", "else", "enum",
      "extern", "float", "for", "goto", "if", "inline", "int", "long", "register", "restrict", "return",
      "short", "signed", "sizeof", "static", "struct", "switch", "typedef", "union", "unsigned", "void",
      "volatile", "while", "_Bool"}
_CPP = _C | {"bool", "catch", "class", "const_cast", "constexpr", "decltype", "delete", "dynamic_cast",
             "explicit", "false", "friend", "mutable", "namespace", "new", "noexcept", "nullptr", "operator",
             "private", "protected", "public", "reinterpret_cast", "static_cast", "template", "this", "throw",
             "true", "try", "typename", "using", "virtual"}
_JS = {"break", "case", "catch", "class", "const", "continue", "debugger", "default", "delete", "do", "else",
       "export", "extends", "false", "finally", "for", "function", "if", "import", "in", "instanceof", "let",
       "new", "null", "return", "super", "switch", "this", "throw", "true", "try", "typeof", "var", "void",
       "while", "with", "yield"}
_JAVA = {"abstract", "assert", "boolean", "break", "byte", "case", "catch", "char", "class", "const", "continue",
         "default", "do", "double", "else", "enum", "extends", "final", "finally", "float", "for", "goto", "if",
         "implements", "import", "instanceof", "int", "interface", "long", "native", "new", "package", "private",
         "protected", "public", "return", "short", "static", "strictfp", "super", "switch", "synchronized",
         "this", "throw", "throws", "transient", "try", "void", "volatile", "while", "true", "false", "null"}
_GO = {"break", "case", "chan", "const", "continue", "default", "defer", "else", "fallthrough", "for", "func",
       "go", "goto", "if", "import", "interface", "map", "package", "range", "return", "select", "struct",
       "switch", "type", "var"}
_RUST = {"as", "async", "await", "break", "const", "continue", "crate", "dyn", "else", "enum", "extern", "false",
         "fn", "for", "if", "impl", "in", "let", "loop", "match", "mod", "move", "mut", "pub", "ref", "return",
         "self", "Self", "static", "struct", "super", "trait", "true", "type", "unsafe", "use", "where", "while"}
_RUBY = {"alias", "and", "begin", "break", "case", "class", "def", "defined?", "do", "else", "elsif", "end",
         "ensure", "false", "for", "if", "in", "module", "next", "nil", "not", "or", "redo", "rescue", "retry",
         "return", "self", "super", "then", "true", "undef", "unless", "until", "when", "while", "yield"}
KEYWORDS_BY_EXT = {
    **{e: set(keyword.kwlist) for e in (".py", ".pyw")},
    # .h は C と C++ の両方で使われるので、C の予約語だけを見る（C では new や class は名前にできる）
    ".c": _C, ".h": _C, **{e: _CPP for e in (".cc", ".cpp", ".cxx", ".hpp", ".hh")},
    **{e: _JS for e in (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts")},
    ".java": _JAVA, ".go": _GO, ".rs": _RUST, ".rb": _RUBY,
}


def symbol_problem(symbol: str, paths) -> str | None:
    """symbol が名前として使えない（記号だけ・その言語の予約語）なら理由を返す。

    C++ の operator<< や Foo::bar、~Foo、Python の __init__、JavaScript の $、Ruby の empty? は通す。"""
    if not re.search(r"[\w$]", symbol):
        return "記号だけで、名前ではありません"
    for path in paths:
        if not isinstance(path, str):
            continue
        ext = os.path.splitext(path)[1].lower()
        if symbol in KEYWORDS_BY_EXT.get(ext, ()):
            return f"{path} の言語の予約語で、名前ではありません（どの行にも現れるため、つながりを示しません）"
    return None


class _Verifier:
    def __init__(self, cmap, root: str, run_checks: bool, min_coverage, timeout: float):
        self.cmap = cmap
        self.root_real = os.path.realpath(root)
        self.run_checks = run_checks
        self.min_coverage = min_coverage
        self.timeout = timeout
        self.errors: list[dict] = []
        self.warnings: list[dict] = []
        self.cites: dict[str, str] = {}
        self.cite_lines: dict[str, str] = {}
        self._file_cache: dict[str, tuple[list[str] | None, str | None, str | None]] = {}
        self.listed: dict[str, str] = {}
        self.node_files: dict[str, list[str]] = {}
        self.coverage: dict = {}
        self.predictions: list[dict] = []

    # -- 記録
    def err(self, code: str, where: str, message: str) -> None:
        self.errors.append({"code": code, "where": where, "message": message})

    def warn(self, code: str, where: str, message: str) -> None:
        self.warnings.append({"code": code, "where": where, "message": message})

    # -- ファイル
    def read(self, rel: str):
        """(行の配列, ハッシュ, 理由)。読めなければ行とハッシュは None。"""
        if rel in self._file_cache:
            return self._file_cache[rel]
        full, reason = resolve_in_root(self.root_real, rel)
        result: tuple
        if full is None:
            result = (None, None, reason)
        elif not os.path.isfile(full):
            result = (None, None, "ファイルが存在しません")
        else:
            try:
                with open(full, "rb") as fh:
                    data = fh.read()
                result = (split_lines(data), hash_bytes(data), None)
            except OSError as exc:
                result = (None, None, f"読み込めません（{exc.__class__.__name__}）")
        self._file_cache[rel] = result
        return result

    # -- 引用 1 件
    def cite(self, where: str, cite, allowed: list[str] | None, outside_code: str, outside_msg: str):
        """引用を照合し、一致した行の内容（前後の空白を除く）を返す。"""
        ok = self._cite(where, cite, allowed, outside_code, outside_msg)
        self.cites[where] = "ok" if ok is not None else "error"
        if ok is not None:
            self.cite_lines[where] = ok
        return ok

    def _cite(self, where, cite, allowed, outside_code, outside_msg):
        if not isinstance(cite, dict):
            self.err("cite_format", where, "引用は {path, line, text} の形にしてください")
            return None
        path, line, text = cite.get("path"), cite.get("line"), cite.get("text")
        if not isinstance(text, str) or not _is_int(line) or line < 1:
            self.err("cite_format", where, "引用の line は 1 以上の整数、text は文字列にしてください")
            return None
        reason = check_rel_path(path)
        if reason:
            self.err("path_invalid", where, f"引用のパス {path!r} は使えません：{reason}")
            return None
        want = text.strip()
        if not want or not any(ch.isalnum() for ch in want):
            self.err("cite_trivial", where, f"{path}:{line} 空行や記号だけの行は根拠にできません")
            return None
        if path not in self.listed:
            self.err("cite_file_unlisted", where, f"{path} が files に載っていません（ハッシュで鮮度を確かめられません）")
        if allowed is not None and path not in allowed:
            self.err(outside_code, where, outside_msg.format(path=path))
        lines, _h, why = self.read(path)
        if lines is None:
            self.err("file_missing" if why == "ファイルが存在しません" else "path_invalid", where, f"{path}：{why}")
            return None
        if line > len(lines):
            self.err("cite_mismatch", where, f"{path} は {len(lines)} 行しかありません（{line} 行目を引用）")
            return None
        actual = lines[line - 1].strip()
        if actual != want:
            hits = [i + 1 for i, l in enumerate(lines) if l.strip() == want]
            hint = f"（その内容は {', '.join(map(str, hits[:3]))} 行目にあります）" if hits else "（その内容の行はファイルにありません）"
            self.err("cite_mismatch", where, f"{path}:{line} の内容が引用と違います。実際は {actual[:80]!r}{hint}")
            return None
        if allowed is not None and path not in allowed:
            return None
        if path not in self.listed:
            return None
        return actual

    # -- 全体
    def run(self) -> dict:
        m = self.cmap
        if not isinstance(m, dict):
            self.err("schema", "$", "地図の最上位が JSON オブジェクトではありません")
            return self.report()
        if m.get("schema") != SCHEMA:
            self.err("schema", "schema", f"schema は {SCHEMA} にしてください")
        for key in ("project", "question"):
            if not _is_str(m.get(key)):
                self.err("field_missing", key, f"{key} が空か、ありません")
        gen = m.get("generated")
        if not isinstance(gen, dict) or not _is_str(gen.get("by")) or not _is_str(gen.get("at")):
            self.err("field_missing", "generated", "generated に by と at を書いてください")

        self._files(m.get("files"))
        self._excluded(m.get("excluded", []))
        node_ids = self._nodes(m.get("nodes"))
        pairs = self._edges(m.get("edges", []), node_ids)
        self._flows(m.get("flows", []), node_ids, pairs)
        self._predictions(m.get("predictions", []))
        self._unknowns(m)
        self._coverage(m.get("excluded", []))
        return self.report()

    def _files(self, files):
        if not isinstance(files, dict) or not files:
            self.err("field_missing", "files", "files に {パス: sha256} を1件以上書いてください")
            return
        for rel, digest in files.items():
            where = f"files[{rel!r}]"
            reason = check_rel_path(rel)
            if reason:
                self.err("path_invalid", where, f"パス {rel!r} は使えません：{reason}")
                continue
            self.listed[rel] = digest if isinstance(digest, str) else ""
            lines, actual, why = self.read(rel)
            if lines is None:
                self.err("file_missing" if why == "ファイルが存在しません" else "path_invalid", where, f"{rel}：{why}")
                continue
            if not isinstance(digest, str) or digest.lower() != actual:
                self.err("hash_mismatch", where, f"{rel} のハッシュが一致しません（地図の作成後に変更された可能性）。実際: {actual}")

    def _excluded(self, excluded):
        if not isinstance(excluded, list):
            self.err("field_format", "excluded", "excluded は配列にしてください")
            return
        for i, ex in enumerate(excluded):
            where = f"excluded[{i}]"
            if not isinstance(ex, dict) or not _is_str(ex.get("pattern")):
                self.err("field_format", where, "excluded の各項目に pattern を書いてください")
                continue
            if "\\" in ex["pattern"] or ".." in ex["pattern"].split("/"):
                self.err("path_invalid", where, "pattern は / 区切りで、「..」を含めないでください")
            if not _is_str(ex.get("why")):
                self.warn("excluded_why", where, f"{ex['pattern']} を除外した理由 why がありません")

    def _nodes(self, nodes) -> set:
        ids: set = set()
        if not isinstance(nodes, list) or not nodes:
            self.err("field_missing", "nodes", "nodes を1件以上書いてください")
            return ids
        for i, node in enumerate(nodes):
            where = f"nodes[{i}]"
            if not isinstance(node, dict):
                self.err("field_format", where, "node はオブジェクトにしてください")
                continue
            nid = node.get("id")
            if not _is_str(nid):
                self.err("field_missing", where, "node の id がありません")
                continue
            if nid in ids:
                self.err("duplicate_id", where, f"node の id {nid!r} が重複しています")
            ids.add(nid)
            for key in ("name", "role"):
                if not _is_str(node.get(key)):
                    self.err("field_missing", f"{where}.{key}", f"node {nid!r} の {key} がありません")
            files = node.get("files")
            valid_files = []
            if not isinstance(files, list) or not files:
                self.err("field_missing", f"{where}.files", f"node {nid!r} の files がありません")
            else:
                for j, rel in enumerate(files):
                    reason = check_rel_path(rel)
                    if reason:
                        self.err("path_invalid", f"{where}.files[{j}]", f"パス {rel!r} は使えません：{reason}")
                    elif rel not in self.listed:
                        self.err("node_file_unlisted", f"{where}.files[{j}]", f"{rel} が files に載っていません")
                    else:
                        valid_files.append(rel)
            self.node_files.setdefault(nid, []).extend(valid_files)
            ev = node.get("evidence")
            if not isinstance(ev, list) or not ev:
                self.err("field_missing", f"{where}.evidence", f"node {nid!r} の evidence がありません")
                continue
            for j, c in enumerate(ev):
                self.cite(f"{where}.evidence[{j}]", c, files if isinstance(files, list) else [],
                          "evidence_outside_node", f"{{path}} は node {nid!r} の files にありません")
        return ids

    def _edges(self, edges, node_ids) -> set:
        pairs: set = set()
        if not isinstance(edges, list):
            self.err("field_format", "edges", "edges は配列にしてください")
            return pairs
        for i, edge in enumerate(edges):
            where = f"edges[{i}]"
            if not isinstance(edge, dict):
                self.err("field_format", where, "edge はオブジェクトにしてください")
                continue
            a, b = edge.get("from"), edge.get("to")
            known = True
            for key, val in (("from", a), ("to", b)):
                if not isinstance(val, str) or val not in node_ids:
                    self.err("unknown_ref", f"{where}.{key}", f"edge の {key} {val!r} という node はありません")
                    known = False
            if known:
                pairs.add((a, b))
            symbol = edge.get("symbol")
            dynamic = edge.get("dynamic") is True
            if dynamic:  # 名前では結べない呼び出し。行の一致だけを見て、つながりは未照合と明示する
                self.warn("edge_dynamic", where, "動的な呼び出しです。行の一致だけを照合し、つながりは未照合です（独立レビューで確かめてください）")
                symbol = None
            elif not _is_str(symbol):
                self.err("field_missing", f"{where}.symbol", "edge の symbol がありません")
                symbol = None
            if not _is_str(edge.get("why")):
                self.err("field_missing", f"{where}.why", "edge の why がありません")
            use = self.cite(f"{where}.use", edge.get("use"), self.node_files.get(a, []) if known else None,
                            "edge_use_outside", f"use の {{path}} が from {a!r} の files にありません")
            dfn = self.cite(f"{where}.def", edge.get("def"), self.node_files.get(b, []) if known else None,
                            "edge_def_outside", f"def の {{path}} が to {b!r} の files にありません")
            u_c, d_c = edge.get("use"), edge.get("def")
            if isinstance(u_c, dict) and isinstance(d_c, dict) and _is_int(u_c.get("line")) \
                    and isinstance(u_c.get("path"), str) \
                    and (u_c.get("path"), u_c.get("line")) == (d_c.get("path"), d_c.get("line")):
                self.err("edge_use_is_def", where,
                         f"use と def が同じ行（{u_c.get('path')}:{u_c.get('line')}）です。"
                         "定義の行を、使う側の根拠にはできません")
                self.cites[f"{where}.use"] = "error"
                self.cites[f"{where}.def"] = "error"
            if symbol:
                why_bad = symbol_problem(symbol, [c.get("path") for c in (u_c, d_c) if isinstance(c, dict)])
                if why_bad:
                    self.err("symbol_invalid", f"{where}.symbol", f"symbol {symbol!r} は使えません：{why_bad}")
                    symbol = None
            if symbol:
                for label, line in (("use", use), ("def", dfn)):
                    if line is not None and not word_in(symbol, line):
                        self.err("symbol_missing", f"{where}.{label}",
                                 f"symbol {symbol!r} が {label} の行に単語として現れません：{line[:80]!r}")
                        self.cites[f"{where}.{label}"] = "error"
        return pairs

    def _flows(self, flows, node_ids, pairs):
        if not isinstance(flows, list):
            self.err("field_format", "flows", "flows は配列にしてください")
            return
        if not flows:
            self.warn("flows_empty", "flows", "flows がありません（代表的な処理を1つ以上書くと読みやすくなります）")
        seen = set()
        for i, flow in enumerate(flows):
            where = f"flows[{i}]"
            if not isinstance(flow, dict):
                self.err("field_format", where, "flow はオブジェクトにしてください")
                continue
            fid = flow.get("id")
            if not _is_str(fid):
                self.err("field_missing", where, "flow の id がありません")
            elif fid in seen:
                self.err("duplicate_id", where, f"flow の id {fid!r} が重複しています")
            else:
                seen.add(fid)
            if not _is_str(flow.get("title")):
                self.err("field_missing", f"{where}.title", "flow の title がありません")
            steps = flow.get("steps")
            if not isinstance(steps, list) or not steps:
                self.err("field_missing", f"{where}.steps", "flow の steps がありません")
                continue
            prev = None
            for j, step in enumerate(steps):
                sw = f"{where}.steps[{j}]"
                if not isinstance(step, dict):
                    self.err("field_format", sw, "step はオブジェクトにしてください")
                    prev = None
                    continue
                nid = step.get("node")
                if not isinstance(nid, str) or nid not in node_ids:
                    self.err("unknown_ref", f"{sw}.node", f"step の node {nid!r} という node はありません")
                    nid = None
                if not _is_str(step.get("what")):
                    self.err("field_missing", f"{sw}.what", "step の what がありません")
                if prev is not None and nid is not None and prev != nid \
                        and (prev, nid) not in pairs and (nid, prev) not in pairs:
                    self.err("flow_gap", sw, f"段 {j} → {j + 1}：{prev!r} と {nid!r} の間に edge がありません")
                ev = step.get("evidence", [])
                if not isinstance(ev, list):
                    self.err("field_format", f"{sw}.evidence", "evidence は配列にしてください")
                    ev = []
                for k, c in enumerate(ev):
                    self.cite(f"{sw}.evidence[{k}]", c, self.node_files.get(nid, []) if nid else None,
                              "evidence_outside_node", f"{{path}} は step の node {nid!r} の files にありません")
                prev = nid

    def _predictions(self, preds):
        if not isinstance(preds, list):
            self.err("field_format", "predictions", "predictions は配列にしてください")
            return
        if not preds:
            self.warn("predictions_empty", "predictions", "predictions がありません（読み手が先に予想する問いがありません）")
        for i, p in enumerate(preds):
            where = f"predictions[{i}]"
            rec = {"index": i, "status": "not_run", "detail": "未実行（--run-checks を付けると実行します）"}
            self.predictions.append(rec)
            if not isinstance(p, dict):
                self.err("field_format", where, "prediction はオブジェクトにしてください")
                rec.update(status="invalid", detail="形式の誤り")
                continue
            for key in ("question", "answer"):
                if not _is_str(p.get(key)):
                    self.err("field_missing", f"{where}.{key}", f"prediction の {key} がありません")
            check = p.get("check")
            cmd = check.get("cmd") if isinstance(check, dict) else None
            expect = check.get("expect") if isinstance(check, dict) else None
            if check is None:
                rec["detail"] = "未実行（確認コマンドなし）"
            elif not (isinstance(cmd, list) and cmd and all(isinstance(x, str) and x for x in cmd)) or not _is_str(expect):
                self.err("check_format", f"{where}.check", "check は {cmd: [文字列…], expect: 文字列} にしてください")
                rec.update(status="invalid", detail="check の形式の誤り")
                cmd = None
            ev = p.get("evidence", [])
            if not isinstance(ev, list):
                self.err("field_format", f"{where}.evidence", "evidence は配列にしてください")
                ev = []
            for k, c in enumerate(ev):
                self.cite(f"{where}.evidence[{k}]", c, None, "", "")
            if cmd and self.run_checks:
                self._run_check(where, rec, cmd, expect)

    def _run_check(self, where, rec, cmd, expect):
        argv = list(cmd)
        if argv[0] in PYTHON_NAMES:
            argv[0] = sys.executable
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1",
                   PYTHONDONTWRITEBYTECODE="1")  # 対象フォルダに __pycache__ を作らない
        rec["cmd"] = list(cmd)
        try:
            proc = subprocess.run(argv, cwd=self.root_real, shell=False, capture_output=True,
                                  stdin=subprocess.DEVNULL, timeout=self.timeout, env=env)
        except subprocess.TimeoutExpired:
            rec.update(status="timeout", detail=f"{self.timeout:g} 秒で打ち切りました")
            self.err("check_timeout", f"{where}.check", f"確認コマンドが {self.timeout:g} 秒以内に終わりません")
            return
        except OSError as exc:
            rec.update(status="error", detail=f"実行できません：{exc}")
            self.err("check_error", f"{where}.check", f"確認コマンドを実行できません：{exc}")
            return
        out = proc.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n")
        rec["returncode"] = proc.returncode
        rec["stdout_head"] = out[:500]
        if expect in out:
            rec.update(status="pass", detail="標準出力に期待した文字列がありました")
        else:
            rec.update(status="fail", detail="標準出力に期待した文字列がありません")
            self.err("check_failed", f"{where}.check", f"標準出力に {expect!r} がありません。出力の先頭：{out[:120]!r}")

    def _unknowns(self, m):
        if "unknowns" not in m:
            self.err("field_missing", "unknowns", "unknowns は必須です（確かめられなかったことを書いてください）")
            return
        u = m["unknowns"]
        if not isinstance(u, list) or not all(isinstance(x, str) for x in u):
            self.err("field_format", "unknowns", "unknowns は文字列の配列にしてください")
        elif not [x for x in u if x.strip()]:
            self.warn("unknowns_empty", "unknowns", "unknowns が空です。確かめられなかったことが本当に無いか見直してください")

    def _coverage(self, excluded):
        sources = list_source_files(self.root_real)
        patterns = []
        if isinstance(excluded, list):
            for ex in excluded:
                if isinstance(ex, dict) and _is_str(ex.get("pattern")):
                    patterns.append(glob_to_regex(ex["pattern"]))
        covered_set = {f for fs in self.node_files.values() for f in fs}
        covered, excl, uncovered = [], [], []
        for rel in sources:
            if rel in covered_set:
                covered.append(rel)
            elif any(p.match(rel) for p in patterns):
                excl.append(rel)
            else:
                uncovered.append(rel)
        denom = len(covered) + len(uncovered)
        ratio = (len(covered) / denom) if denom else 1.0
        self.coverage = {"sources": len(sources), "covered": len(covered), "excluded": len(excl),
                         "uncovered": uncovered, "percent": round(ratio * 100, 1)}
        for rel in uncovered:
            self.warn("uncovered", rel, f"{rel} は nodes にも excluded にもありません")
        if self.min_coverage is not None and ratio * 100 + 1e-9 < self.min_coverage:
            self.err("coverage_below", "coverage",
                     f"網羅率 {ratio * 100:.1f}% が指定の {self.min_coverage:g}% に届きません")

    def report(self) -> dict:
        n_ok = sum(1 for v in self.cites.values() if v == "ok")
        return {
            "mechanical_ok": not self.errors,
            "semantic": SEMANTIC_STATUS,
            "disclaimer": DISCLAIMER,
            "errors": self.errors,
            "warnings": self.warnings,
            "cites": self.cites,
            "cite_counts": {"matched": n_ok, "total": len(self.cites)},
            "coverage": self.coverage,
            "predictions": self.predictions,
            "checks_run": self.run_checks,
        }


def verify(cmap, root: str, run_checks: bool = False, min_coverage: float | None = None,
           timeout: float = DEFAULT_TIMEOUT) -> dict:
    """地図（読み込み済みの dict）を機械照合する。例外は投げず、誤りは結果に入れる。"""
    return _Verifier(cmap, root, run_checks, min_coverage, timeout).run()


def load_map(path: str):
    """(地図, 理由)。JSON として読めなければ地図は None。"""
    with open(path, "rb") as fh:
        raw = fh.read()
    try:
        return json.loads(raw.decode("utf-8-sig")), None
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, f"JSON として読めません：{exc}"


def failed_load_report(reason: str) -> dict:
    v = _Verifier({}, ".", False, None, DEFAULT_TIMEOUT)
    v.err("json_invalid", "$", reason)
    return v.report()


# ---------------------------------------------------------------- 表示
STATUS_JA = {"not_run": "未実行", "pass": "期待どおり", "fail": "期待と違う",
             "timeout": "時間切れ", "error": "実行できない", "invalid": "形式の誤り"}


def format_text(rep: dict, map_path: str = "") -> str:
    out = []
    out.append(f"コード地図の機械照合：{map_path}" if map_path else "コード地図の機械照合")
    out.append(f"※ {rep['disclaimer']}")
    out.append("")
    ne, nw = len(rep["errors"]), len(rep["warnings"])
    if ne:
        out.append(f"結果：機械照合で誤り {ne} 件、警告 {nw} 件")
    else:
        out.append(f"結果：機械照合で誤りなし（警告 {nw} 件）")
    if rep["errors"]:
        out.append("")
        out.append("誤り：")
        out.extend(f"  - [{e['code']}] {e['where']}：{e['message']}" for e in rep["errors"])
    if rep["warnings"]:
        out.append("")
        out.append("警告：")
        out.extend(f"  - [{w['code']}] {w['where']}：{w['message']}" for w in rep["warnings"])
    out.append("")
    cc = rep["cite_counts"]
    out.append(f"引用コード：{cc['total']} 件中 {cc['matched']} 件が実ファイルの行と一致（照合済み）")
    cov = rep.get("coverage") or {}
    if cov:
        out.append(f"網羅率：{cov['percent']}%（対象 {cov['covered'] + len(cov['uncovered'])} 件中 {cov['covered']} 件、除外 {cov['excluded']} 件）")
    preds = rep.get("predictions") or []
    if preds:
        if not rep.get("checks_run"):
            out.append(f"予想の確認コマンド：{len(preds)} 件とも未実行（--run-checks を付けると実行します）")
        else:
            out.append("予想の確認コマンド：")
            out.extend(f"  - predictions[{p['index']}]：{STATUS_JA.get(p['status'], p['status'])}（{p['detail']}）" for p in preds)
    out.append(f"説明（role / why / what / answer）：{SEMANTIC_NOTE}")
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    force_utf8_stdio()
    ap = argparse.ArgumentParser(description="codemap.json の機械照合（説明の意味は照合しません）")
    ap.add_argument("map", nargs="?", help="codemap.json")
    ap.add_argument("--root", required=True, help="対象プロジェクトのフォルダ")
    ap.add_argument("--json", action="store_true", help="機械可読の JSON で出力")
    ap.add_argument("--run-checks", action="store_true", help="predictions の cmd を実行する（既定は実行しない）")
    ap.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="確認コマンド1件の制限秒数")
    ap.add_argument("--min-coverage", type=float, default=None, help="網羅率の下限（百分率 0〜100）")
    ap.add_argument("--hash", nargs="+", metavar="PATH", help="root からの相対パスのハッシュを表示（files 用）")
    args = ap.parse_args(argv)

    if not os.path.isdir(args.root):
        print(f"root がフォルダではありません：{args.root}", file=sys.stderr)
        return 2
    if args.hash:
        root_real = os.path.realpath(args.root)
        result, bad = {}, False
        for rel in args.hash:
            full, reason = resolve_in_root(root_real, rel)
            if full is None or not os.path.isfile(full):
                print(f"{rel}：{reason or 'ファイルが存在しません'}", file=sys.stderr)
                bad = True
                continue
            with open(full, "rb") as fh:
                result[rel] = hash_bytes(fh.read())
        print(json.dumps(result, ensure_ascii=False, indent=1))
        return 1 if bad else 0
    if not args.map:
        ap.print_usage(sys.stderr)
        print("codemap.json を指定してください", file=sys.stderr)
        return 2
    if not os.path.isfile(args.map):
        print(f"地図のファイルがありません：{args.map}", file=sys.stderr)
        return 2
    if args.min_coverage is not None and not 0 <= args.min_coverage <= 100:
        print("--min-coverage は 0〜100 の百分率で指定してください", file=sys.stderr)
        return 2
    if args.timeout <= 0:
        print("--timeout は正の秒数で指定してください", file=sys.stderr)
        return 2

    cmap, reason = load_map(args.map)
    if cmap is None:
        rep = failed_load_report(reason)
    else:
        rep = verify(cmap, args.root, run_checks=args.run_checks,
                     min_coverage=args.min_coverage, timeout=args.timeout)
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=1))
    else:
        sys.stdout.write(format_text(rep, args.map))
    return 0 if rep["mechanical_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
