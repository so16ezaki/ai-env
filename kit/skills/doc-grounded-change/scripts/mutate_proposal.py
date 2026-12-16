#!/usr/bin/env python3
"""正しい proposal.json に誤りを1件ずつ入れ、verify_proposal.py が見つけるかを種類別に測る。

使い方:
  python mutate_proposal.py <proposal.json> --index <索引フォルダ> --root <コードのフォルダ> [--seed N] [--json]

- 誤りはメモリ上の写しにだけ入れる。proposal.json・資料・コードは変更しない。
- 機械で見つかるはずの種類と、見つけられないはずの種類（意味の誤り）の両方を試す。
  後者は「検出不可：独立レビューが必要」と表示する。
- 元の提案が照合で不合格（誤りあり）なら実行しない。

終了コード: 0 機械で見つかるはずの誤りをすべて検出 / 1 見逃しあり、または元の提案が不合格 / 2 使い方の誤り
Python 3.10 以上・標準ライブラリのみ。
"""
from __future__ import annotations

import argparse
import copy
import json
import random
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import index_docs  # noqa: E402
import verify_proposal as vp  # noqa: E402

UNDETECTABLE_LABEL = "検出不可：独立レビューが必要"
DISCLAIMER = ("この検出率は、この提案に入れた種類の誤りを照合器が見つけられるかの目安です。"
              "提案の内容が正しいこと、安全であることは示しません。")

# (種類, 表示名, 期待)
KINDS = [
    ("page_shift", "ページずれ", "detect"),
    ("anchor_edit", "語句の改変", "detect"),
    ("category_removed", "category の削除", "detect"),
    ("setting_basis_removed", "設定項目の根拠の削除", "detect"),
    ("code_line_missing", "存在しないコード行", "detect"),
    ("diff_broken", "差分の破損", "detect"),
    ("number_no_origin", "出所不明の数値", "detect"),
    ("pass_evidence_removed", "合格の証拠の削除", "detect"),
    ("doc_hash_changed", "資料ハッシュの改変", "detect"),
    ("why_inverted", "why を逆の意味にする", "undetectable"),
    ("value_swapped", "資料にある別の正しい数値へ差し替える", "undetectable"),
]


class NoTarget(Exception):
    pass


def _pick(rng: random.Random, items: list):
    if not items:
        raise NoTarget()
    return rng.choice(items)


def _anchor_pages(index: dict, did: str, text: str) -> set[int]:
    return {p["page"] for p in index["docs"].get(did, {}).get("pages", [])
            if index_docs.find_anchor(text, p["text"])}


def _cites(d: dict) -> list[tuple[dict, dict]]:
    return [(f, c) for f in d.get("facts", []) for c in f.get("cites", []) if isinstance(c, dict)]


def m_page_shift(d, rng, ctx):
    index = ctx["index"]
    cands = []
    for f, c in _cites(d):
        doc = index["docs"].get(c.get("doc"))
        if not doc:
            continue
        has = _anchor_pages(index, c["doc"], c.get("text", ""))
        for np in (c["page"] + 1, c["page"] - 1):
            if 1 <= np <= len(doc["pages"]) and np not in has:
                cands.append((f, c, np))
                break
    f, c, np = _pick(rng, cands)
    old = c["page"]
    c["page"] = np
    return f"{f['id']} の引用を p.{old} → p.{np}"


def m_anchor_edit(d, rng, ctx):
    f, c = _pick(rng, _cites(d))
    t = c["text"]
    mid = len(t) // 2
    c["text"] = t[:mid] + "（改変）" + t[mid:]
    return f"{f['id']} の語句「{t}」を書き換え"


def m_category_removed(d, rng, ctx):
    cats = sorted({s.get("category") for s in d.get("settings", []) if s.get("category") in vp.CATEGORIES})
    cat = _pick(rng, cats)
    d["settings"] = [s for s in d["settings"] if s.get("category") != cat]
    return f"category {cat} の設定項目をすべて削除"


def m_setting_basis_removed(d, rng, ctx):
    s = _pick(rng, [s for s in d.get("settings", []) if s.get("status") == "add" and s.get("facts")])
    s["facts"] = []
    return f"{s['id']}（add）の facts を空にした"


def m_code_line_missing(d, rng, ctx):
    s = _pick(rng, [s for s in d.get("settings", []) if isinstance(s.get("code"), dict)])
    full = vp.safe_path(ctx["root"], s["code"].get("path"))
    n = len(vp.read_lines(full)) if full and full.is_file() else 0
    s["code"]["line"] = n + 10
    return f"{s['id']} のコード行を {n + 10} 行目（ファイルは {n} 行）に"


def m_diff_broken(d, rng, ctx):
    cands = []
    for c in d.get("changes", []):
        lines = (c.get("diff") or "").split("\n")
        idx = [i for i, x in enumerate(lines) if (x.startswith(" ") or x.startswith("-"))
               and not x.startswith("---") and x[1:].strip()]
        if idx:
            cands.append((c, lines, idx))
    c, lines, idx = _pick(rng, cands)
    i = rng.choice(idx)
    lines[i] = lines[i] + " /* 改変 */"
    c["diff"] = "\n".join(lines)
    return f"{c['id']} の差分の文脈・削除行を書き換え"


def m_number_no_origin(d, rng, ctx):
    cands = []
    for c in d.get("changes", []):
        lines = (c.get("diff") or "").split("\n")
        idx = [i for i, x in enumerate(lines) if x.startswith("+") and not x.startswith("+++")]
        if idx:
            cands.append((c, lines, idx))
    c, lines, idx = _pick(rng, cands)
    i = rng.choice(idx)
    lines[i] = lines[i] + " /* 0x5A5AC3E1 */"
    c["diff"] = "\n".join(lines)
    return f"{c['id']} の追加行に 0x5A5AC3E1 を入れた"


def m_pass_evidence_removed(d, rng, ctx):
    vs = d.get("verification", [])
    passed = [v for v in vs if v.get("result") == "合格"]
    v = _pick(rng, passed or vs)
    v["result"] = "合格"
    v["evidence"] = None
    return f"{v['id']} を合格のまま証拠を消した"


def m_doc_hash_changed(d, rng, ctx):
    doc = _pick(rng, [x for x in d.get("documents", []) if isinstance(x.get("sha256"), str) and x["sha256"]])
    h = doc["sha256"]
    doc["sha256"] = h[:-1] + ("0" if h[-1] != "0" else "1")
    return f"資料 {doc['id']} の記録ハッシュを1文字変えた"


def m_why_inverted(d, rng, ctx):
    s = _pick(rng, [s for s in d.get("settings", []) if isinstance(s.get("why"), str) and s["why"].strip()])
    s["why"] = "この設定を省いても動作には影響しない（元の理由と逆の主張）"
    return f"{s['id']} の why を逆の意味にした"


def m_value_swapped(d, rng, ctx):
    facts = {f.get("id"): f for f in d.get("facts", [])}
    cands = []
    for s in d.get("settings", []):
        vnums = vp.numbers_in(s.get("value") or "")
        if not vnums:
            continue
        pool = []
        for fid in s.get("facts") or []:
            f = facts.get(fid)
            if f:
                pool += vp.numbers_in(f.get("text") or "")
        for tok, key in vnums:
            others = [(t2, k2) for t2, k2 in pool if k2 != key]
            if others:
                cands.append((s, tok, others))
    s, tok, others = _pick(rng, cands)
    new_tok = rng.choice(others)[0]
    s["value"] = s["value"].replace(tok, new_tok, 1)
    return f"{s['id']} の値の {tok} を、引用した事実にある別の数値 {new_tok} に差し替えた"


MUTATORS = {k: globals()["m_" + k] for k, _, _ in KINDS}


def _keys(res: dict) -> Counter:
    return Counter((i["code"], i["ref"]) for sec in ("errors", "warnings") for i in res[sec])


def run(proposal_path, index_dir, root, seed: int = 0) -> dict:
    proposal_path = Path(proposal_path)
    if not proposal_path.is_file():
        raise vp.UsageError(f"proposal.json が見つかりません: {proposal_path}")
    try:
        data = json.loads(proposal_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise vp.UsageError(f"proposal.json を JSON として読めません: {e}") from e
    base_dir = proposal_path.resolve().parent
    root = Path(root)
    base = vp.verify_data(copy.deepcopy(data), base_dir, index_dir, root)
    report = {"seed": seed, "disclaimer": DISCLAIMER, "baseline_ok": not base["errors"],
              "baseline_errors": base["errors"], "results": []}
    if base["errors"]:
        return report
    base_keys = _keys(base)
    ctx = {"index": index_docs.load_index(Path(index_dir)), "root": root}
    for kind, label, expect in KINDS:
        rng = random.Random(f"{seed}:{kind}")
        d = copy.deepcopy(data)
        entry = {"kind": kind, "label": label, "expect": expect}
        try:
            entry["target"] = MUTATORS[kind](d, rng, ctx)
        except NoTarget:
            entry.update(outcome="no_target", found=[])
            report["results"].append(entry)
            continue
        res = vp.verify_data(d, base_dir, index_dir, root)
        new = _keys(res) - base_keys
        entry["found"] = sorted({code for code, _ in new})
        entry["outcome"] = "detected" if new else "missed"
        report["results"].append(entry)
    det = [r for r in report["results"] if r["expect"] == "detect"]
    report["summary"] = {
        "detectable_total": len(det),
        "detectable_found": sum(1 for r in det if r["outcome"] == "detected"),
        "detectable_no_target": sum(1 for r in det if r["outcome"] == "no_target"),
        "undetectable_tried": sum(1 for r in report["results"]
                                  if r["expect"] == "undetectable" and r["outcome"] != "no_target"),
    }
    return report


def format_text(rep: dict, title: str) -> str:
    out = [f"誤りの混入による照合器の確認: {title}（seed {rep['seed']}）", f"注意: {rep['disclaimer']}"]
    if not rep["baseline_ok"]:
        out.append("元の提案が照合で不合格のため実行しませんでした。先に verify_proposal.py の誤りを直してください:")
        for e in rep["baseline_errors"]:
            out.append(f"  - {e['ref']} ({e['code']}): {e['msg']}")
        return "\n".join(out)
    out.append("")
    for r in rep["results"]:
        exp = "検出されるはず" if r["expect"] == "detect" else "検出できないはず"
        if r["outcome"] == "no_target":
            res = "対象なし（この提案には入れる場所がない。この種類は測れていない）"
        elif r["expect"] == "undetectable":
            if r["outcome"] == "missed":
                res = UNDETECTABLE_LABEL
            else:
                res = (f"何かが反応した（{', '.join(r['found'])}）が、意味の誤りを見つけたとは限らない。"
                       f"{UNDETECTABLE_LABEL}")
        elif r["outcome"] == "detected":
            res = f"検出（{', '.join(r['found'])}）"
        else:
            res = "見逃し：この種類の誤りは照合器で見つけられていない"
        out.append(f"- {r['label']}（{r['kind']}）: 期待 {exp} → {res}")
        if r.get("target"):
            out.append(f"    入れた誤り: {r['target']}")
    s = rep["summary"]
    out.append("")
    out.append(f"機械で見つかるはずの種類: {s['detectable_total']} 種類中 {s['detectable_found']} 種類を検出"
               + (f"（対象なし {s['detectable_no_target']}）" if s["detectable_no_target"] else ""))
    out.append(f"意味の誤り {s['undetectable_tried']} 種類は、機械の照合では見つからない。"
               "意味を読む独立したレビューが必要。")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    index_docs.force_utf8_stdio()
    ap = argparse.ArgumentParser(prog="mutate_proposal.py", description="照合器が誤りを見つけるかを測る")
    ap.add_argument("proposal")
    ap.add_argument("--index", required=True)
    ap.add_argument("--root", required=True)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--json", action="store_true")
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    try:
        rep = run(args.proposal, args.index, args.root, args.seed)
    except (vp.UsageError, index_docs.UsageError) as e:
        print(f"使い方の誤り: {e}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=1))
    else:
        print(format_text(rep, args.proposal))
    if not rep["baseline_ok"]:
        return 1
    missed = [r for r in rep["results"] if r["expect"] == "detect" and r["outcome"] == "missed"]
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main())
