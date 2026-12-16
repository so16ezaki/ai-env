#!/usr/bin/env python3
"""誤りの注入テスト：正しい地図に誤りを1つずつ入れ、verify_map が見つけるかを種類別に測る。

機械で見つかるはずの種類と、見つけられないはずの種類（説明の入れ替え）の両方を試す。
後者は verify_map が意味を照合しないため「検出不可：独立レビューが必要」と表示する。
確認コマンド（predictions の cmd）は実行しない。

使い方:
  python mutate_map.py codemap.json --root <project> [--seed N] [--json]

終了コード: 0 機械で見つかるはずの誤りをすべて検出 / 1 見逃しあり・元の地図が不合格 / 2 使い方の誤り
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import verify_map  # noqa: E402

UNDETECTABLE_LABEL = "検出不可：独立レビューが必要"
OUTCOME_JA = {"caught": "検出", "warning_only": "警告のみ（見逃し扱い）", "missed": "見逃し",
              "not_applicable": "適用不可（地図に対象がない）", "undetectable": UNDETECTABLE_LABEL}


# ---------------------------------------------------------------- 引用の列挙
def iter_cites(m):
    """(位置の表記, 引用 dict) を順に返す。"""
    for i, n in enumerate(m.get("nodes") or []):
        for j, c in enumerate(n.get("evidence") or []):
            yield f"nodes[{i}].evidence[{j}]", c
    for i, e in enumerate(m.get("edges") or []):
        for k in ("use", "def"):
            if isinstance(e.get(k), dict):
                yield f"edges[{i}].{k}", e[k]
    for i, f in enumerate(m.get("flows") or []):
        for j, s in enumerate(f.get("steps") or []):
            for k, c in enumerate(s.get("evidence") or []):
                yield f"flows[{i}].steps[{j}].evidence[{k}]", c
    for i, p in enumerate(m.get("predictions") or []):
        for k, c in enumerate(p.get("evidence") or []):
            yield f"predictions[{i}].evidence[{k}]", c


class _Files:
    def __init__(self, root):
        self.v = verify_map._Verifier({}, root, False, None, 1)

    def lines(self, rel):
        return self.v.read(rel)[0] or []


# ---------------------------------------------------------------- 機械で見つかるはずの誤り
def m_line_shift(m, rng, files):
    cands = []
    for loc, c in iter_cites(m):
        lines = files.lines(c["path"])
        for d in (1, -1):
            n = c["line"] + d
            if 1 <= n <= len(lines) and lines[n - 1].strip() != c["text"].strip():
                cands.append((loc, c, d))
    if not cands:
        return None
    loc, c, d = rng.choice(cands)
    old = c["line"]
    c["line"] = old + d
    return f"{loc} の行番号を {old} → {c['line']} にずらした"


def m_text_change(m, rng, files):
    cands = [(loc, c) for loc, c in iter_cites(m) if any(ch.isalnum() for ch in c["text"])]
    if not cands:
        return None
    loc, c = rng.choice(cands)
    text = c["text"]
    pos = [i for i, ch in enumerate(text) if ch.isalnum()]
    i = rng.choice(pos)
    repl = "x" if text[i] != "x" else "y"
    c["text"] = text[:i] + repl + text[i + 1:]
    return f"{loc} の text の {i + 1} 文字目を {text[i]!r} → {repl!r} に変えた"


def m_missing_file(m, rng, files):
    cands = list(iter_cites(m))
    if not cands:
        return None
    loc, c = rng.choice(cands)
    old = c["path"]
    base = old.rsplit("/", 1)
    new = (base[0] + "/" if len(base) == 2 else "") + "missing_" + base[-1]
    c["path"] = new
    # もっともらしく見えるよう files にも同じハッシュで載せる（実在しないことでしか見破れない）
    m["files"][new] = m["files"].get(old, "0" * 64)
    for n in m.get("nodes") or []:
        if old in (n.get("files") or []):
            n["files"].append(new)
    return f"{loc} のパスを実在しない {new} に変え、files にも載せた"


def m_hash_change(m, rng, files):
    keys = sorted(m.get("files") or {})
    if not keys:
        return None
    k = rng.choice(keys)
    h = m["files"][k]
    i = rng.randrange(len(h)) if h else 0
    ch = "0" if h[i:i + 1] != "0" else "1"
    m["files"][k] = h[:i] + ch + h[i + 1:]
    return f"files[{k!r}] のハッシュの {i + 1} 文字目を書き換えた"


def m_edge_retarget(m, rng, files):
    ids = [n.get("id") for n in m.get("nodes") or []]
    cands = []
    for i, e in enumerate(m.get("edges") or []):
        for nid in ids:
            if nid not in (e.get("from"), e.get("to")):
                cands.append((i, nid))
    if not cands:
        return None
    i, nid = rng.choice(cands)
    old = m["edges"][i]["to"]
    m["edges"][i]["to"] = nid
    return f"edges[{i}] の行き先を {old!r} → {nid!r} に入れ替えた"


def m_symbol_change(m, rng, files):
    cands = [i for i, e in enumerate(m.get("edges") or []) if isinstance(e.get("symbol"), str) and e["symbol"] and e.get("dynamic") is not True]
    if not cands:
        return None
    i = rng.choice(cands)
    old = m["edges"][i]["symbol"]
    # 末尾を1文字落とす：部分一致では通ってしまう誤りを、単語としての照合で見つけられるかを試す
    new = old[:-1] if len(old) > 2 else old + "_x"
    m["edges"][i]["symbol"] = new
    return f"edges[{i}] の symbol を {old!r} → {new!r} に変えた"


def m_flow_swap(m, rng, files):
    cands = []
    for fi, f in enumerate(m.get("flows") or []):
        steps = f.get("steps") or []
        for a in range(len(steps)):
            for b in range(a + 1, len(steps)):
                if steps[a].get("node") != steps[b].get("node"):
                    cands.append((fi, a, b))
    if not cands:
        return None
    fi, a, b = rng.choice(cands)
    steps = m["flows"][fi]["steps"]
    steps[a], steps[b] = steps[b], steps[a]
    return f"flows[{fi}] の段 {a + 1} と段 {b + 1} を入れ替えた"


def m_node_delete(m, rng, files):
    nodes = m.get("nodes") or []
    if len(nodes) < 2:
        return None
    i = rng.randrange(len(nodes))
    nid = nodes[i].get("id")
    del nodes[i]
    return f"node {nid!r} を削除した（edge や flow からの参照は残した）"


# ---------------------------------------------------------------- 見つけられないはずの誤り
def m_role_swap(m, rng, files):
    nodes = m.get("nodes") or []
    pairs = [(a, b) for a in range(len(nodes)) for b in range(a + 1, len(nodes))
             if nodes[a].get("role") != nodes[b].get("role")]
    if not pairs:
        return None
    a, b = rng.choice(pairs)
    nodes[a]["role"], nodes[b]["role"] = nodes[b]["role"], nodes[a]["role"]
    return f"node {nodes[a].get('id')!r} と {nodes[b].get('id')!r} の role（説明）を入れ替えた"


def m_why_swap(m, rng, files):
    edges = m.get("edges") or []
    pairs = [(a, b) for a in range(len(edges)) for b in range(a + 1, len(edges))
             if edges[a].get("why") != edges[b].get("why")]
    if not pairs:
        return None
    a, b = rng.choice(pairs)
    edges[a]["why"], edges[b]["why"] = edges[b]["why"], edges[a]["why"]
    return f"edges[{a}] と edges[{b}] の why（説明）を入れ替えた"


MECHANICAL = [
    ("line_shift", "行ずれ", m_line_shift),
    ("text_change", "text改変", m_text_change),
    ("missing_file", "存在しないファイル", m_missing_file),
    ("hash_change", "ハッシュ改変", m_hash_change),
    ("edge_retarget", "edge先の入れ替え", m_edge_retarget),
    ("symbol_change", "symbol改変", m_symbol_change),
    ("flow_swap", "flow段の入れ替え", m_flow_swap),
    ("node_delete", "node削除", m_node_delete),
]
SEMANTIC = [
    ("role_swap", "role を別の説明に入れ替え", m_role_swap),
    ("why_swap", "why を別の説明に入れ替え", m_why_swap),
]


class OriginalFails(Exception):
    def __init__(self, report):
        super().__init__("元の地図が機械照合で不合格です")
        self.report = report


def run_mutations(cmap, root, seed=0) -> dict:
    """誤りを1つずつ入れて照合する。元の地図が不合格なら OriginalFails を投げる。"""
    base = verify_map.verify(cmap, root)
    if not base["mechanical_ok"]:
        raise OriginalFails(base)
    base_warn = {(w["code"], w["where"]) for w in base["warnings"]}
    files = _Files(root)
    results = []
    for group, table in (("mechanical", MECHANICAL), ("semantic", SEMANTIC)):
        for kind, name, fn in table:
            rng = random.Random(f"{seed}:{kind}")
            m = copy.deepcopy(cmap)
            desc = fn(m, rng, files)
            rec = {"kind": kind, "name": name, "group": group, "description": desc or ""}
            if desc is None:
                rec.update(outcome="not_applicable", label=OUTCOME_JA["not_applicable"],
                           verify_errors=0, found=[])
                results.append(rec)
                continue
            rep = verify_map.verify(m, root)  # 確認コマンドは実行しない
            found = sorted({e["code"] for e in rep["errors"]})
            new_warn = [w for w in rep["warnings"] if (w["code"], w["where"]) not in base_warn]
            rec["verify_errors"] = len(rep["errors"])
            rec["found"] = found
            if group == "semantic":
                rec["outcome"] = "undetectable"
                rec["label"] = UNDETECTABLE_LABEL
                rec["note"] = "verify_map は説明の意味を照合しません。意味の誤りは独立したレビューで確かめてください。"
                if rep["errors"]:
                    rec["note"] += f"（別の理由で機械照合の誤り {len(rep['errors'])} 件：{', '.join(found)}）"
            elif rep["errors"]:
                rec["outcome"] = "caught"
            elif new_warn:
                rec["outcome"] = "warning_only"
                rec["found"] = sorted({w["code"] for w in new_warn})
            else:
                rec["outcome"] = "missed"
            rec.setdefault("label", OUTCOME_JA[rec["outcome"]])
            results.append(rec)
    mech = [r for r in results if r["group"] == "mechanical"]
    applied = [r for r in mech if r["outcome"] != "not_applicable"]
    return {
        "seed": seed,
        "results": results,
        "mechanical_applied": len(applied),
        "mechanical_caught": sum(1 for r in applied if r["outcome"] == "caught"),
        "all_mechanical_caught": all(r["outcome"] == "caught" for r in applied),
        "not_applicable": [r["kind"] for r in mech if r["outcome"] == "not_applicable"],
        "semantic": verify_map.SEMANTIC_STATUS,
    }


def _width(s):
    import unicodedata
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def _pad(s, w):
    return s + " " * max(0, w - _width(s))


def format_text(res, map_path):
    out = [f"誤りの注入テスト（seed={res['seed']}）：{map_path}",
           "元の地図：機械照合で誤りなし", ""]
    out.append("[機械で見つかるはずの誤り]")
    for r in res["results"]:
        if r["group"] != "mechanical":
            continue
        tail = f"  見つけた誤り：{', '.join(r['found'])}" if r["found"] else ""
        out.append(f"  {_pad(r['name'], 20)}{_pad(r['label'], 14)}{r['description']}{tail}")
    out.append("")
    out.append("[見つけられないはずの誤り（説明の意味）]")
    for r in res["results"]:
        if r["group"] != "semantic":
            continue
        out.append(f"  {_pad(r['name'], 26)}{r['label']}  {r['description']}")
    out.append("")
    out.append(f"まとめ：機械で見つかるはずの誤り {res['mechanical_applied']} 種類中 {res['mechanical_caught']} 種類を検出。")
    if res["not_applicable"]:
        out.append(f"  地図に対象がなく試せなかった種類：{', '.join(res['not_applicable'])}")
    if not res["all_mechanical_caught"]:
        out.append("  見逃しがあります。verify_map の照合か地図の作りを見直してください。")
    out.append(f"  説明の意味の誤り（role / why の入れ替え）は{UNDETECTABLE_LABEL}。")
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    verify_map.force_utf8_stdio()
    ap = argparse.ArgumentParser(description="地図に誤りを1つずつ入れて verify_map の検出力を測る")
    ap.add_argument("map", help="codemap.json")
    ap.add_argument("--root", required=True, help="対象プロジェクトのフォルダ")
    ap.add_argument("--seed", type=int, default=0, help="誤りを入れる場所を選ぶ乱数の種")
    ap.add_argument("--json", action="store_true", help="機械可読の JSON で出力")
    args = ap.parse_args(argv)
    if not os.path.isdir(args.root):
        print(f"root がフォルダではありません：{args.root}", file=sys.stderr)
        return 2
    if not os.path.isfile(args.map):
        print(f"地図のファイルがありません：{args.map}", file=sys.stderr)
        return 2
    cmap, reason = verify_map.load_map(args.map)
    try:
        if cmap is None:
            raise OriginalFails(verify_map.failed_load_report(reason))
        res = run_mutations(cmap, args.root, seed=args.seed)
    except OriginalFails as exc:
        msg = "元の地図が機械照合で不合格のため、誤りの注入テストは実行しません。先に verify_map.py で誤りを直してください。"
        if args.json:
            print(json.dumps({"original_ok": False, "message": msg, "errors": exc.report["errors"]},
                             ensure_ascii=False, indent=1))
        else:
            print(msg)
            for e in exc.report["errors"][:20]:
                print(f"  - [{e['code']}] {e['where']}：{e['message']}")
        return 1
    if args.json:
        print(json.dumps(dict(res, original_ok=True), ensure_ascii=False, indent=1))
    else:
        sys.stdout.write(format_text(res, args.map))
    return 0 if res["all_mechanical_caught"] else 1


if __name__ == "__main__":
    sys.exit(main())
