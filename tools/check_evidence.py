#!/usr/bin/env python3
"""証拠台帳（evidence/）の検査。標準ライブラリのみ。このファイルは外部と通信しない。

終了コード: 0 合格 / 1 誤りあり / 2 使い方の誤り / 3 --online で不明が残った
"""
import argparse
import hashlib
import html
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

SECTIONS = ["主張", "論拠", "反証・限界"]
KINDS = {"standard", "vendor", "research", "experiment"}
VERDICTS = {"accept", "reject", "revise"}
DATE_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
QUOTES = str.maketrans("\u2018\u2019\u201c\u201d", "''\"\"")  # 字形だけの違いを無視する
BRACKET_RE = re.compile(r"\[([^\[\]\n]{1,200})\]")
REF_ITEM_RE = re.compile(r"[Cc]-[0-9A-Za-z]+")
REVIEW_NAME_RE = re.compile(r"(C-\d+)--.+\.json")


def find_refs(text):
    """本文の [C-001] [C-008, C-014] [C-001][C-002] などの参照を、書かれたとおりに返す。

    括弧の中身がすべて C-xxx の並びのときだけ参照とみなす。数字を含まない [C-NNN] のような
    書式の説明は参照に数えない。[C-99] [c-998] [C-0999] は参照として拾い、存在しなければ誤りになる。"""
    refs = []
    for m in BRACKET_RE.finditer(text):
        items = [x.strip() for x in re.split(r"[,、，]", m.group(1))]
        if not all(REF_ITEM_RE.fullmatch(x) for x in items):
            continue
        refs += [x for x in items if re.search(r"\d", x)]
    return refs


class Unknown(Exception):
    """取得できない・判定できない（合格にも不合格にも数えない）。"""


class BadFile(Exception):
    """ファイルの形式が誤り。メッセージをそのまま利用者に見せる。"""


# ---------- 読み込み ----------
def normalized_text(path):
    try:
        text = Path(path).read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise BadFile("UTF-8 として読めません")
    return text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")


def claim_hash(path):
    return hashlib.sha256(normalized_text(path).encode("utf-8")).hexdigest()


def parse_claim(text):
    """(frontmatter dict, 本文) を返す。形式が誤りなら BadFile。"""
    lines = text.split("\n")
    if lines[0].strip() != "---":
        raise BadFile("先頭行が --- ではありません（frontmatter がありません）")
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        raise BadFile("frontmatter の終わり --- がありません")
    meta = {}
    for no, line in enumerate(lines[1:end], start=2):
        if not line.strip():
            continue
        key, sep, value = line.partition(":")
        key = key.strip()
        if not sep or not re.fullmatch(r"[A-Za-z0-9_-]+", key):
            raise BadFile(f"{no}行目が `key: value` の形ではありません: {line.strip()}")
        if key in meta:
            raise BadFile(f"{no}行目: キー {key} が重複しています")
        value = value.strip()
        try:
            meta[key] = json.loads(value)
        except ValueError:
            meta[key] = value
    return meta, "\n".join(lines[end + 1:])


def parse_date(value):
    if not isinstance(value, str) or not DATE_RE.match(value):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:  # 2026-02-30 や 13 月など、形は合っていても実在しない日時
        return None


# ---------- 個別の検査 ----------
def check_claim(meta, body, now):
    errs = []
    if meta.get("type") != "Claim":
        errs.append("type は Claim にしてください")
    for k in ("title", "status", "x-audit-impact"):
        if not isinstance(meta.get(k), str) or not meta[k]:
            errs.append(f"{k} が空か、ありません")
    gen = meta.get("generated")
    if not (isinstance(gen, dict) and gen.get("by") and parse_date(gen.get("at"))):
        errs.append('generated は {"by": ..., "at": "YYYY-MM-DDThh:mm:ssZ"} の形にしてください')
    stale = parse_date(meta.get("stale_after"))
    if stale is None:
        errs.append("stale_after は YYYY-MM-DDThh:mm:ssZ の形にしてください")
    elif stale < now:
        errs.append(f"期限切れです（stale_after: {meta['stale_after']}）")
    sources = meta.get("sources")
    if not (isinstance(sources, list) and sources):
        errs.append("sources が1件以上ありません")
    else:
        for i, s in enumerate(sources, 1):
            if not isinstance(s, dict) or not s.get("resource"):
                errs.append(f"sources[{i}] に resource がありません")
            elif not isinstance(s["resource"], str):
                errs.append(f"sources[{i}] の resource は文字列にしてください")
            elif not isinstance(s.get("x-audit-kind"), str) or s.get("x-audit-kind") not in KINDS:
                errs.append(f"sources[{i}] の x-audit-kind は {'/'.join(sorted(KINDS))} のどれかにしてください")
    parts = re.split(r"^## *(.+?) *$", body, flags=re.M)  # [前置き, 見出し, 本文, ...]
    found = {parts[i]: parts[i + 1].strip() for i in range(1, len(parts) - 1, 2)}
    for name in SECTIONS:
        if name not in found:
            errs.append(f"見出し「## {name}」がありません")
        elif not found[name]:
            errs.append(f"見出し「## {name}」の中身が空です")
    return errs


def check_review(d, claim_ids):
    errs = []
    if not isinstance(d, dict):
        return ["JSON のオブジェクトではありません"]
    if not isinstance(d.get("claim"), str) or d["claim"] not in claim_ids:
        errs.append(f"claim {d.get('claim')!r} に対応する主張がありません")
    if not (isinstance(d.get("claim_sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", d["claim_sha256"])):
        errs.append("claim_sha256 は 64桁の16進数にしてください")
    if not (isinstance(d.get("by"), str) and re.match(r"(human|agent):.+", d["by"])):
        errs.append("by は human:<id> か agent:<model> にしてください")
    if parse_date(d.get("at")) is None:
        errs.append("at は YYYY-MM-DDThh:mm:ssZ の形にしてください")
    if not isinstance(d.get("verdict"), str) or d["verdict"] not in VERDICTS:
        errs.append("verdict は accept / reject / revise のどれかにしてください")
    if not (isinstance(d.get("checked"), list) and all(isinstance(x, str) for x in d["checked"])):
        errs.append("checked は文字列の配列にしてください")
    return errs


def claim_status(valid_reviews):
    """有効な判定から状態を決める。reject と revise を accept より優先する。"""
    verdicts = {r["verdict"] for r in valid_reviews}
    if "reject" in verdicts:
        return "rejected"
    if "revise" in verdicts:
        return "revise"
    accepted = [r["by"] for r in valid_reviews if r["verdict"] == "accept"]
    if any(b.startswith("human:") for b in accepted):
        return "human-reviewed"
    return "agent-reviewed" if accepted else "unreviewed"


def _alnum(ch):
    return ch.isascii() and (ch.isalnum() or ch == "_")


def _edge_ok(page, s, e, a):
    """page[s:e]（= a）の両端が、英数字の語や数の途中でないか。端が英数字のときだけ見る。"""
    b1 = page[s - 1] if s >= 1 else ""
    b2 = page[s - 2] if s >= 2 else ""
    if a[0].isascii() and a[0].isalnum():
        if b1 and _alnum(b1):
            return False  # 48 の中の 8
        if a[0].isdigit() and (b1 in (".", ",") and b1 and b2.isdigit()
                               or b1 in ("-", "+") and b1 and not (b2 and _alnum(b2))):
            return False  # 1.48 の途中、-8 の符号を落とした 8
    a1 = page[e] if e < len(page) else ""
    a2 = page[e + 1] if e + 1 < len(page) else ""
    if a[-1].isascii() and a[-1].isalnum():
        if a1 and _alnum(a1):
            return False
        if a[-1].isdigit() and a1 in (".", ",") and a1 and a2.isdigit():
            return False  # 48.5 の途中
    return True


def phrase_in(phrase, page):
    """語句が、語や数の途中でない位置に1か所でもあるか。"""
    if not phrase:
        return False
    s = page.find(phrase)
    while s != -1:
        if _edge_ok(page, s, s + len(phrase), phrase):
            return True
        s = page.find(phrase, s + 1)
    return False


def plain_text(raw):
    raw = re.sub(r"(?is)<(script|style).*?</\1\s*>", " ", raw)
    raw = re.sub(r"<[^>]*>", " ", raw)
    text = html.unescape(raw).translate(QUOTES)
    return " ".join(text.split()).lower()


def load_fetcher():
    """外部通信をする部分は fetch_sources.py だけにある。なければ通信できない。"""
    try:
        import fetch_sources
    except ImportError:
        return None
    return lambda url: fetch_sources.default_fetch(url, Unknown)


def check_online(sources, fetch, errors, unknown, cid):
    for s in sources:
        url = s["resource"]
        anchors = s.get("x-audit-anchors")
        if not (isinstance(anchors, list) and anchors and all(isinstance(a, str) and a.strip() for a in anchors)):
            errors.append(f"{cid}: {url} に x-audit-anchors がありません（--online では必須）")
            continue
        try:
            page = plain_text(fetch(url))
        except Exception as e:  # 取得失敗は何であれ「不明」
            unknown.append(f"{cid}: {url} を確認できません（{type(e).__name__}: {e}）")
            continue
        for a in anchors:
            if not phrase_in(plain_text(a), page):
                errors.append(f"{cid}: {url} に anchor が見つかりません: {a}")


# ---------- 全体 ----------
def run_check(root, online=False, fetch=None, now=None):
    root = Path(root)
    now = now or datetime.now(timezone.utc)
    errors, warnings, unknown, claims = [], [], [], {}
    metas = {}
    for p in sorted((root / "evidence" / "claims").glob("C-*.md")):
        cid = p.stem
        try:
            text = normalized_text(p)
            meta, body = parse_claim(text)
        except BadFile as e:
            errors.append(f"{p.name}: {e}")
            claims[cid] = {"status": "unreviewed", "outdated": []}
            continue
        metas[cid] = meta
        errors += [f"{p.name}: {m}" for m in check_claim(meta, body, now)]
        for s in meta.get("sources") if isinstance(meta.get("sources"), list) else []:
            if isinstance(s, dict) and not s.get("x-audit-anchors"):
                warnings.append(f"{cid}: {s.get('resource')} に照合用の語句がなく、原典と照合できません")
        claims[cid] = {"status": "unreviewed", "outdated": [],
                       "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}

    valid = {cid: [] for cid in claims}
    human = {"total": 0, "outdated": 0}
    for p in sorted((root / "evidence" / "reviews").glob("*.json")):
        try:
            d = json.loads(p.read_bytes().decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError) as e:
            errors.append(f"{p.name}: JSON として読めません（{e}）")
            continue
        errs = check_review(d, claims)
        m = REVIEW_NAME_RE.fullmatch(p.name)
        if not m:
            errs.append("ファイル名は C-NNN--<任意>.json の形にしてください")
        elif isinstance(d, dict) and isinstance(d.get("claim"), str) and m.group(1) != d["claim"]:
            errs.append(f"ファイル名の番号 {m.group(1)} と、中の claim {d.get('claim')!r} が違います")
        errors += [f"{p.name}: {m}" for m in errs]
        if errs:
            continue
        c = claims[d["claim"]]
        is_human = d["by"].startswith("human:")
        human["total"] += is_human
        if c.get("sha256") == d["claim_sha256"]:
            valid[d["claim"]].append(d)
        else:
            human["outdated"] += is_human
            c["outdated"].append(p.name)
            warnings.append(f"{p.name}: 主張が変更されたため outdated（状態に数えません）")
    for cid, revs in valid.items():
        claims[cid]["status"] = claim_status(revs)

    referenced = set()
    docs = list((root / "kit").rglob("*.md")) + [root / "AGENTS.md"]
    for p in docs:
        if not p.is_file():
            continue
        try:
            refs = set(find_refs(normalized_text(p)))
        except BadFile as e:
            errors.append(f"{p.relative_to(root).as_posix()}: {e}")
            continue
        referenced |= refs
        for ref in sorted(refs - set(claims)):
            errors.append(f"{p.relative_to(root).as_posix()}: 参照先 [{ref}] がありません")
    if not claims:
        errors.append("主張が1件もありません")
    for cid in sorted(set(claims) & referenced):
        if claims[cid]["status"] == "rejected":
            errors.append(f"{cid}: 棄却された主張に、規則が依存しています")
        elif claims[cid]["status"] == "revise":
            warnings.append(f"{cid}: 修正が必要と判定された主張に、規則が依存しています")
    has_rules = (root / "kit").is_dir() or (root / "AGENTS.md").is_file()  # 規則のない台帳（利用者自身のもの）では参照を求めない
    for cid in sorted(set(claims) - referenced) if has_rules else []:
        warnings.append(f"{cid}: どこからも参照されていません")

    if online:
        fetch = fetch or load_fetcher()
        if fetch is None:
            raise RuntimeError("fetch_sources.py がありません")
        for cid, meta in metas.items():
            srcs = [s for s in meta.get("sources", []) if isinstance(s, dict) and isinstance(s.get("resource"), str)
                    and s.get("resource")] \
                if isinstance(meta.get("sources"), list) else []
            check_online(srcs, fetch, errors, unknown, cid)

    code = 1 if errors else 3 if unknown else 0
    return {"exit": code, "errors": errors, "warnings": warnings, "unknown": unknown, "claims": claims,
            "human_reviews": human}


def render(res):
    out = []
    for cid, c in sorted(res["claims"].items()):
        note = f"（outdated {len(c['outdated'])}件）" if c["outdated"] else ""
        out.append(f"{cid}: {c['status']}{note}")
    out += [f"誤り: {m}" for m in res["errors"]]
    out += [f"警告: {m}" for m in res["warnings"]]
    out += [f"不明: {m}（合格に数えません）" for m in res["unknown"]]
    h = res.get("human_reviews") or {"total": 0, "outdated": 0}
    out.append(f"人の判定: {h['total']}件" + (f"（うち outdated {h['outdated']}件）" if h["outdated"] else ""))
    verdict = {0: "合格", 1: "不合格（誤りあり）", 3: "未確定（不明が残っています）"}[res["exit"]]
    out.append(f"結果: {verdict}")
    return "\n".join(out)


def main(argv=None, fetch=None):
    ap = argparse.ArgumentParser(description="証拠台帳の検査")
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent), help="リポジトリのルート")
    ap.add_argument("--online", action="store_true", help="出典を取得して anchors を確認する")
    ap.add_argument("--json", action="store_true", help="機械可読の出力")
    ap.add_argument("--hash", metavar="C-001", help="主張のハッシュだけを表示する")
    args = ap.parse_args(argv)  # 使い方の誤りは argparse が終了コード 2 で終了する
    root = Path(args.root)
    if not (root / "evidence" / "claims").is_dir():
        print(f"使い方の誤り: {root} に evidence/claims がありません", file=sys.stderr)
        return 2
    if args.hash:
        p = root / "evidence" / "claims" / f"{args.hash}.md"
        if not p.is_file():
            print(f"使い方の誤り: {args.hash} がありません", file=sys.stderr)
            return 2
        try:
            print(claim_hash(p))
        except BadFile as e:
            print(f"{p.name}: {e}", file=sys.stderr)
            return 1
        return 0
    if args.online and fetch is None:
        fetch = load_fetcher()
        if fetch is None:
            print("この環境には外部通信の機能（fetch_sources.py）が入っていません。"
                  "原典は人がブラウザなどで開いて確かめてください。", file=sys.stderr)
            return 2
    res = run_check(root, online=args.online, fetch=fetch)
    print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else render(res))
    return res["exit"]


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    sys.exit(main())
