#!/usr/bin/env python3
"""proposal.json を、人が読んで判断するための単一 HTML（外部通信なし）にする。

使い方:
  python render_proposal.py <proposal.json> --index <索引フォルダ> --root <コードのフォルダ> -o proposal.html

- --index と --root を指定すると verify_proposal.py の照合を内部で行い、誤りがあれば赤い帯で示す。
  省略すると照合せず、「未照合」と表示する。
- 画面の順序: ①依頼と対象 ②人が判断すること ③落としてはならない設定 ④コード差分と論拠
  ⑤検証の計画と結果 ⑥リスクと不明点（付録: 資料の根拠、機械照合の詳細）。
- 予想・判断の記入はページ内のメモリだけに置き（保存しない）、「Markdownで書き出す」で保存できる。
- 見た目は code-map の render_map.py に合わせている（このスキルからは読み込まない）。
- -o は、まだないファイルか、このツールが以前に作った HTML だけに書く（入力やコードを上書きしない）。

終了コード: 0 書き出した（機械照合で誤りなし、または未照合）/ 1 書き出した（照合で誤りあり）/ 2 使い方の誤り
Python 3.10 以上・標準ライブラリのみ。
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import index_docs  # noqa: E402
import verify_proposal as vp  # noqa: E402

TAG_OK = "照合済み"
TAG_BAD = "照合で誤り"
TAG_AI = "AIの説明・意味は未検証"
TAG_TODO = "未照合"
STATUS_LABEL = {"add": "追加する", "exists": "既存", "not_applicable": "当てはまらない", "unknown": "未確定"}
CAT_LABEL = {
    "clock": "クロック", "reset": "リセット", "pin": "ピン", "register_protection": "書き込み保護",
    "init_order": "初期化の順序", "timing": "時間", "interrupt": "割り込み", "dma": "DMA",
    "memory_cache": "メモリ・キャッシュ", "power_mode": "電力モード", "electrical": "電気的条件",
    "safety_watchdog": "安全・監視", "concurrency": "並行動作", "errata": "エラッタ",
    "device_variant": "品種差",
}
CONTEXT_LINES = 3
GENERATOR = "render_proposal.py"
OWN_MARKERS = (f'<meta name="generator" content="{GENERATOR}">', "render_proposal.py が生成した単一の HTML")


def esc(s) -> str:
    return html.escape("" if s is None else str(s), quote=True)


def _s(v) -> str:
    return v if isinstance(v, str) else ("" if v is None else str(v))


def _list(v) -> list:
    return v if isinstance(v, list) else []


def _dict(v) -> dict:
    return v if isinstance(v, dict) else {}


def _key(v):
    """表の鍵にする ID。文字列でない ID（配列など）も落とさず、表示できる文字列にする。"""
    return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)


def anchor(prefix: str, raw) -> str:
    """HTML の id に使える文字だけにする（それ以外は _xxxx に置き換え）。"""
    s = _s(raw)
    return prefix + "-" + "".join(ch if re.match(r"[A-Za-z0-9_-]", ch) else "_%04x" % ord(ch) for ch in s)


def tag(kind: str, text: str) -> str:
    return f'<span class="tag tag-{kind}">{esc(text)}</span>'


def ai_text(text, cls: str = "ai") -> str:
    return f'<div class="{cls}">{tag("ai", TAG_AI)}<span class="txt">{esc(text)}</span></div>'


# ---------------------------------------------------------------- 部品
class Ctx:
    def __init__(self, data: dict, rep: dict | None, root: Path | None):
        self.data = data
        self.rep = rep
        self.root = root
        self.docs = {_key(d.get("id")): d for d in _list(data.get("documents")) if isinstance(d, dict)}
        self.facts = {_key(f.get("id")): f for f in _list(data.get("facts")) if isinstance(f, dict)}
        self.reqs = {_key(q.get("id")): q for q in _list(data.get("requirements")) if isinstance(q, dict)}
        self.changes = {_key(c.get("id")): c for c in _list(data.get("changes")) if isinstance(c, dict)}
        self.settings = {_key(s.get("id")): s for s in _list(data.get("settings")) if isinstance(s, dict)}
        self.issues: dict[str, list[tuple[str, dict]]] = {}
        if rep:
            for sec in ("errors", "warnings"):
                for item in rep[sec]:
                    key = _s(item.get("ref")).split(" ")[0]
                    self.issues.setdefault(key, []).append((sec, item))

    def status(self, group: str, key: str) -> str | None:
        if not self.rep:
            return None
        return self.rep["status"].get(group, {}).get(key)

    def issue_html(self, key: str) -> str:
        items = self.issues.get(_s(key))
        if not items:
            return ""
        lis = "".join(f'<li class="{"e" if sec == "errors" else "w"}">'
                      f'{tag("bad" if sec == "errors" else "warn", "誤り" if sec == "errors" else "警告")} '
                      f'<code>{esc(i["code"])}</code> {esc(i["msg"])}</li>' for sec, i in items)
        return f'<ul class="issues">{lis}</ul>'

    def check_tag(self, group: str, key: str, ok_text: str = TAG_OK, partial_text: str = "一部未照合") -> str:
        st = self.status(group, key)
        if st is None:
            return tag("muted", TAG_TODO)
        if st == "ok":
            return tag("ok", ok_text)
        if st == "partial":
            return tag("warn", partial_text)
        return tag("bad", TAG_BAD)

    def link(self, prefix: str, ident, table: dict) -> str:
        label = esc(ident)
        if isinstance(ident, str) and ident in table:
            return f'<a class="ref" href="#{esc(anchor(prefix, ident))}">{label}</a>'
        return f'<span class="ref missing" title="見つからない">{label}</span>'

    def fact_links(self, ids) -> str:
        ids = _list(ids)
        if not ids:
            return '<span class="muted">なし</span>'
        return " ".join(self.link("fact", i, self.facts) for i in ids)

    def any_links(self, ids) -> str:
        out = []
        for i in _list(ids):
            if not isinstance(i, str):
                out.append(self.link("x", i, {}))
            elif i in self.facts:
                out.append(self.link("fact", i, self.facts))
            elif i in self.settings:
                out.append(self.link("set", i, self.settings))
            elif i in self.reqs:
                out.append(self.link("req", i, self.reqs))
            elif i in self.changes:
                out.append(self.link("chg", i, self.changes))
            else:
                out.append(self.link("x", i, {}))
        return " ".join(out) or '<span class="muted">なし</span>'

    def doc_label(self, did) -> str:
        d = self.docs.get(_key(did)) or {}
        title = _s(d.get("title")) or _s(did)
        ver = _s(d.get("version")) or "版の記載なし"
        return f"{title}（{ver}）"

    def code_block(self, cite: dict, sid: str) -> str:
        path, line = cite.get("path"), cite.get("line")
        loc = f"{_s(path)}:{_s(line)}"
        st = self.check_tag("code", sid)
        rows = ""
        full = vp.safe_path(self.root, path) if self.root else None
        if full is not None and full.is_file() and isinstance(line, int) and not isinstance(line, bool):
            lines = vp.read_lines(full)
            lo, hi = max(1, line - CONTEXT_LINES), min(len(lines), line + CONTEXT_LINES)
            for n in range(lo, hi + 1) if 1 <= line <= len(lines) else ():
                hit = " hit" if n == line else ""
                rows += f'<span class="row{hit}"><span class="ln">{n}</span>{esc(lines[n - 1])}</span>\n'
        if not rows:
            rows = f'<span class="row"><span class="ln">?</span>{esc(cite.get("text"))}</span>\n'
            body = (f'<pre>{rows}</pre><p class="nocode">実ファイルの行を表示できない'
                    f'（--root 未指定、またはパスが不正）。上は提案に書かれた引用。</p>')
        else:
            body = f"<pre>{rows}</pre>"
        bad = " bad" if self.status("code", sid) == "error" else ""
        return (f'<figure class="code{bad}" id="{esc(anchor("code", sid))}"><figcaption>'
                f'<span class="loc">{esc(loc)}</span>{st}</figcaption>{body}</figure>')


def diff_block(diff: str) -> str:
    rows = []
    for line in _s(diff).replace("\r\n", "\n").split("\n"):
        if line.startswith("+++") or line.startswith("---"):
            cls = "dh"
        elif line.startswith("@@"):
            cls = "dk"
        elif line.startswith("+"):
            cls = "da"
        elif line.startswith("-"):
            cls = "dd"
        else:
            cls = "dc"
        rows.append(f'<span class="row {cls}">{esc(line) or " "}</span>')
    return "<pre>" + "\n".join(rows) + "</pre>"


# ---------------------------------------------------------------- 各節
def sec_request(c: Ctx) -> str:
    d = c.data
    t = _dict(d.get("target"))
    rev = t.get("revision")
    board = t.get("board")
    rev_known = isinstance(rev, str) and rev.strip()  # 空文字は未指定と同じ（verify_proposal と合わせる）
    rev_html = esc(rev) if rev_known else '<span class="warn-txt">未指定（エラッタと版の違いを確定できない）</span>'
    board_html = esc(board) if board is not None else '<span class="warn-txt">未指定</span>'
    docs = []
    for did, doc in c.docs.items():
        docs.append(f'<tr><td><code>{esc(did)}</code></td><td>{esc(doc.get("title"))}</td>'
                    f'<td>{esc(doc.get("version")) or "<span class=warn-txt>記載なし</span>"}</td>'
                    f'<td class="mono">{esc(_s(doc.get("sha256"))[:12])}…</td>'
                    f'<td>{c.check_tag("documents", did, "ハッシュ一致")}{c.issue_html(did)}</td></tr>')
    reqs = []
    origin_label = {"user": "依頼者", "doc": "資料", "inferred": "AIの推定"}
    for qid, q in c.reqs.items():
        o = q.get("origin")
        otag = tag("ai", "AIの推定・要確認") if o == "inferred" else tag("muted", origin_label.get(o, _s(o)) if isinstance(o, str) else _s(o))
        reqs.append(f'<li id="{esc(anchor("req", qid))}"><code>{esc(qid)}</code> {esc(q.get("text"))} {otag}</li>')
    gen = _dict(d.get("generated"))
    return f"""<section class="block" id="sec-1" aria-labelledby="h-1">
<h2 id="h-1"><span class="num">①</span>依頼と対象</h2>
<p class="request">{esc(d.get("request"))}</p>
<dl class="facts-dl">
<div><dt>型番</dt><dd>{esc(t.get("device"))}</dd></div>
<div><dt>シリコン版</dt><dd>{rev_html}</dd></div>
<div><dt>ボード</dt><dd>{board_html}</dd></div>
<div><dt>作成</dt><dd>{esc(gen.get("by"))} ・ {esc(gen.get("at"))}</dd></div>
</dl>
<h3>使った資料</h3>
<div class="tablewrap"><table><thead><tr><th>ID</th><th>資料</th><th>版</th><th>SHA-256</th><th>照合</th></tr></thead>
<tbody>{"".join(docs)}</tbody></table></div>
<h3>要件</h3>
<ul class="plain">{"".join(reqs) or '<li class="muted">なし</li>'}</ul>
</section>"""


def sec_gate(c: Ctx) -> str:
    items = []
    for n, g in enumerate(_list(c.data.get("human_gate"))):
        if not isinstance(g, dict):
            continue
        ai = g.get("ai_view")
        ai_html = ""
        if isinstance(ai, str) and ai.strip():
            ai_html = (f'<button type="button" class="btn reveal" aria-expanded="false" '
                       f'aria-controls="ai-{n}">AIの見解を開く</button>'
                       f'<div class="aiview" id="ai-{n}" hidden>{ai_text(ai)}</div>')
        else:
            ai_html = '<p class="muted small">AIの見解は書かれていない。</p>'
        items.append(f"""<li class="gate" data-n="{n}">
<p class="q"><span class="qn">問い {n + 1}</span><span class="gate-q">{esc(g.get("question"))}</span></p>
<p class="why"><span class="lbl">なぜ人が判断するか</span> <span class="gate-why">{esc(g.get("why"))}</span></p>
<p class="look"><span class="lbl">見るもの</span> <span class="gate-look">{c.any_links(g.get("look_at"))}</span></p>
<label class="lbl" for="ans-{n}">あなたの予想・判断（AIの見解を開く前に書く）</label>
<textarea id="ans-{n}" class="ans" rows="3"></textarea>
{ai_html}
</li>""")
    extra = ""
    if c.rep:
        lis = "".join(f'<li><code>{esc(i["ref"])}</code> {esc(i["msg"])}</li>' for i in c.rep["human"])
        extra = (f'<details class="more"><summary>照合器が挙げた、人が確かめる点（{len(c.rep["human"])} 件）</summary>'
                 f'<ul class="issues">{lis}</ul></details>')
    body = ('<ol class="preds">' + "".join(items) + "</ol>") if items else '<p class="muted">human_gate がない。</p>'
    return f"""<section class="block" id="sec-2" aria-labelledby="h-2">
<h2 id="h-2"><span class="num">②</span>人が判断すること</h2>
<p class="lead">答えを開く前に、自分の予想・判断を書いてください。記入はこのページの中だけにあり、保存されません。残すときは「Markdownで書き出す」を使います。</p>
{body}
<div class="export">
<button type="button" class="btn primary" id="export-md">Markdownで書き出す</button>
<span class="muted small" id="export-note" aria-live="polite"></span>
<textarea id="md-out" class="mdout" rows="8" readonly hidden aria-label="書き出した Markdown"></textarea>
</div>
{extra}
</section>"""


def sec_settings(c: Ctx) -> str:
    counts = {}
    rows = []
    for sid, s in c.settings.items():
        st = _s(s.get("status"))
        counts[st] = counts.get(st, 0) + 1
        cat = _s(s.get("category"))
        code = s.get("code")
        code_html = ""
        if isinstance(code, dict):
            code_html = (f'<a class="ref" href="#{esc(anchor("code", sid))}">{esc(code.get("path"))}:{esc(code.get("line"))}</a>'
                         f' {c.check_tag("code", sid)}')
        chg = s.get("change")
        chg_html = c.link("chg", chg, c.changes) if chg else ""
        st_cls = st if st in STATUS_LABEL else "other"
        code_fig = c.code_block(code, sid) if isinstance(code, dict) else ""
        rows.append(f"""<tr class="srow st-{esc(st_cls)}" data-status="{esc(st_cls)}" id="{esc(anchor("set", sid))}">
<td data-label="ID"><code>{esc(sid)}</code></td>
<td data-label="状態"><span class="st st-{esc(st_cls)}">{esc(STATUS_LABEL.get(st, st or "不明"))}</span></td>
<td data-label="category">{esc(CAT_LABEL.get(cat, cat))}<br><code class="small">{esc(cat)}</code></td>
<td data-label="項目">{esc(s.get("item"))}</td>
<td data-label="値">{esc(s.get("value"))}</td>
<td data-label="根拠（資料）">{c.fact_links(s.get("facts"))}</td>
<td data-label="コード・変更">{code_html}{(" " + chg_html) if chg_html else ""}</td>
<td data-label="理由と照合">{ai_text(s.get("why"), "ai small")}{c.issue_html(sid)}{code_fig}</td>
</tr>""")
    cat_issues = ""
    if c.rep:
        miss = [i for i in c.rep["errors"] if i["code"] == "CATEGORY_MISSING"]
        if miss:
            cat_issues = ('<div class="alert" role="alert"><strong>抜けている category があります</strong><ul>'
                          + "".join(f"<li>{esc(i['msg'])}</li>" for i in miss) + "</ul></div>")
    buttons = [f'<button type="button" class="btn filt" data-filter="all" aria-pressed="true">すべて（{len(c.settings)}）</button>']
    for st, label in STATUS_LABEL.items():
        buttons.append(f'<button type="button" class="btn filt" data-filter="{st}" aria-pressed="false">'
                       f'{label}（{counts.get(st, 0)}）</button>')
    return f"""<section class="block" id="sec-3" aria-labelledby="h-3">
<h2 id="h-3"><span class="num">③</span>落としてはならない設定</h2>
<p class="lead">決められた {len(vp.CATEGORIES)} 種類の category すべてについて、追加・既存・当てはまらない・未確定のどれかを示しています。根拠の ID を選ぶと資料の該当ページと語句へ、コードの位置を選ぶと該当行へ移ります。</p>
{cat_issues}
<div class="filters" role="group" aria-label="状態で絞り込む">{"".join(buttons)}</div>
<div class="tablewrap"><table class="settings"><thead><tr><th>ID</th><th>状態</th><th>category</th><th>項目</th><th>値</th><th>根拠（資料）</th><th>コード・変更</th><th>理由と照合</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table></div>
<p class="muted small" id="filter-count" aria-live="polite"></p>
</section>"""


def sec_changes(c: Ctx) -> str:
    items = []
    for cid, ch in c.changes.items():
        reqs = " ".join(c.link("req", r, c.reqs) for r in _list(ch.get("requirements"))) or '<span class="muted">なし</span>'
        st = c.check_tag("changes", cid, "差分を当てられる（一時フォルダで確認）")
        bad = " bad" if c.status("changes", cid) == "error" else ""
        items.append(f"""<article class="change" id="{esc(anchor("chg", cid))}">
<h3><code>{esc(cid)}</code> {esc(ch.get("summary"))}</h3>
<p class="meta">ファイル <code>{esc(ch.get("file"))}</code> ・ 要件 {reqs} ・ 根拠 {c.fact_links(ch.get("facts"))}</p>
{c.issue_html(cid)}
<figure class="code diff{bad}"><figcaption><span class="loc">{esc(ch.get("file"))}（AIの提案・未適用）</span>{st}</figcaption>
{diff_block(ch.get("diff"))}</figure>
</article>""")
    body = "".join(items) or '<p class="muted">コードの変更はない。</p>'
    return f"""<section class="block" id="sec-4" aria-labelledby="h-4">
<h2 id="h-4"><span class="num">④</span>コード差分と論拠</h2>
<p class="lead">差分は提案です。作業コピーには当てていません。適用するかは、差分と根拠を読んだ人が決めます。</p>
{body}
</section>"""


def sec_verification(c: Ctx) -> str:
    rows = []
    for v in _list(c.data.get("verification")):
        if not isinstance(v, dict):
            continue
        res = _s(v.get("result"))
        cls = {"合格": "ok", "不合格": "bad"}.get(res, "muted")
        ev = v.get("evidence")
        ev_html = f'<pre class="ev">{esc(ev)}</pre>' if _s(ev).strip() else '<span class="muted">なし</span>'
        rows.append(f"""<tr id="{esc(anchor("ver", v.get("id")))}">
<td><code>{esc(v.get("id"))}</code></td><td>{esc(v.get("what"))}</td><td>{esc(v.get("how"))}</td>
<td>{esc(v.get("pass"))}</td><td>{esc(v.get("where"))}</td><td>{c.any_links(v.get("covers"))}</td>
<td>{tag(cls, "記録: " + (res or "不明"))}{c.issue_html(v.get("id"))}</td><td>{ev_html}</td></tr>""")
    return f"""<section class="block" id="sec-5" aria-labelledby="h-5">
<h2 id="h-5"><span class="num">⑤</span>検証の計画と結果</h2>
<p class="lead">結果は提案に記録された内容です。証拠が本物か、合格条件を満たすかは照合していません。</p>
<div class="tablewrap"><table><thead><tr><th>ID</th><th>何を</th><th>どうやって</th><th>合格条件</th><th>場所</th><th>対象</th><th>結果</th><th>証拠</th></tr></thead>
<tbody>{"".join(rows) or '<tr><td colspan="8" class="muted">検証の計画がない。</td></tr>'}</tbody></table></div>
</section>"""


def sec_risks(c: Ctx) -> str:
    risks = "".join(f'<li><span class="rtxt">{esc(r.get("text"))}</span><br><span class="lbl">間違っていたら</span> {esc(r.get("if_wrong"))}</li>'
                    for r in _list(c.data.get("risks")) if isinstance(r, dict))
    unk = "".join(f"<li>{esc(u)}</li>" for u in _list(c.data.get("unknowns")))
    return f"""<section class="block" id="sec-6" aria-labelledby="h-6">
<h2 id="h-6"><span class="num">⑥</span>リスクと不明点</h2>
<h3>リスク</h3>
<ul class="unknowns">{risks or '<li class="muted">書かれていない</li>'}</ul>
<h3>分かっていないこと</h3>
<div class="warnbox"><ul class="unknowns">{unk or '<li>書かれていない（本当に何もないか疑う）</li>'}</ul></div>
</section>"""


def sec_facts(c: Ctx) -> str:
    cards = []
    for fid, f in c.facts.items():
        cites = []
        for n, ct in enumerate(_list(f.get("cites"))):
            if not isinstance(ct, dict):
                continue
            did = ct.get("doc")
            cites.append(f'<li><span class="docname">{esc(c.doc_label(did))}</span> ・ '
                         f'<strong>p.{esc(ct.get("page"))}</strong> ・ 「<span class="phrase">{esc(ct.get("text"))}</span>」 '
                         f'{c.check_tag("cites", f"{fid}#{n}", "照合済み（このページに語句あり）", "未照合（索引の本文にはあるが、元ファイルと照合できていない）")}'
                         f'<br><code class="small cmd">python index_docs.py page &lt;索引&gt; {esc(did)} {esc(ct.get("page"))}</code></li>')
        kind = _s(f.get("kind"))
        kind_html = ""
        if kind in ("table", "figure"):
            kind_html = (tag("ok", "画像で確認済みと記録") if f.get("image_checked") is True
                         else tag("warn", "文字抽出だけで確認（表・図は崩れることがある）"))
        cards.append(f"""<article class="fact" id="{esc(anchor("fact", fid))}">
<h3><code>{esc(fid)}</code> {kind_html}</h3>
{ai_text(f.get("text"))}
<ul class="plain cites">{"".join(cites) or '<li class="muted">引用なし</li>'}</ul>
{c.issue_html(fid)}
</article>""")
    return f"""<section class="block" id="sec-facts" aria-labelledby="h-f">
<h2 id="h-f">付録：資料の根拠</h2>
<p class="lead">「照合済み」は、書かれたページに書かれた語句があることだけを示します。事実の文がその語句から正しく読めるかは、人が資料で確かめてください。</p>
<div class="factgrid">{"".join(cards)}</div>
</section>"""


def sec_checks(c: Ctx) -> str:
    if not c.rep:
        return """<section class="block" id="checks"><h2>機械照合の詳細</h2>
<p class="muted">照合していません（--index と --root を指定すると照合します）。</p></section>"""
    parts = []
    for key, label in vp.SECTIONS:
        items = c.rep[key]
        lis = "".join(f'<li><code>{esc(i["ref"])}</code> <code>{esc(i["code"])}</code> {esc(i["msg"])}</li>' for i in items)
        parts.append(f'<details{" open" if key == "errors" and items else ""}><summary>{esc(label)}（{len(items)} 件）</summary>'
                     f'<ul class="issues">{lis or "<li>なし</li>"}</ul></details>')
    return f"""<section class="block" id="checks"><h2>機械照合の詳細</h2>
<p class="muted">{esc(c.rep["disclaimer"])}</p>{"".join(parts)}</section>"""


def banner(c: Ctx) -> str:
    if c.rep is None:
        return ('<div id="verify-none" class="banner banner-none" role="status"><strong>未照合</strong>'
                f'<span>この HTML は照合せずに作りました。{esc(vp.DISCLAIMER)}</span></div>')
    errs = c.rep["errors"]
    s = c.rep["summary"]
    if not errs:
        return ('<div id="verify-passed" class="banner banner-pass"><strong>機械照合：誤りなし</strong>'
                f'<span>照合済み {s["verified"]} 件 ・ 警告 {s["warnings"]} 件 ・ 未照合 {s["unverified"]} 件 ・ '
                f'人の判断が必要 {s["human"]} 件。{esc(vp.DISCLAIMER)}</span></div>')
    items = "".join(f"<li><code>{esc(e['code'])}</code> {esc(e['ref'])}：{esc(e['msg'])}</li>" for e in errs[:50])
    more = f"<li>ほか {len(errs) - 50} 件</li>" if len(errs) > 50 else ""
    return (f'<div id="verify-failed" class="banner banner-fail" role="alert">'
            f"<strong>機械照合で不合格：誤り {len(errs)} 件</strong>"
            f"<span>引用・ハッシュ・差分などが資料やコードと合っていません。この提案を使わず、直してから読んでください。"
            f"{esc(vp.DISCLAIMER)}</span>"
            f'<details><summary>誤りの一覧</summary><ul>{items}{more}</ul></details></div>')


def render_html(data: dict, rep: dict | None, root: Path | None) -> str:
    c = Ctx(data, rep, root)
    t = _dict(data.get("target"))
    title = f"実装提案：{_s(t.get('device'))} ・ {_s(data.get('request'))[:40]}"
    toc = "".join(f'<a href="#sec-{n}">{label}</a>' for n, label in (
        (1, "①依頼と対象"), (2, "②人が判断すること"), (3, "③設定"), (4, "④差分"), (5, "⑤検証"), (6, "⑥リスク")))
    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'">
<meta name="color-scheme" content="light dark">
<meta name="generator" content="{GENERATOR}">
<title>{esc(title)}</title>
<style>{CSS}</style>
</head>
<body>
{banner(c)}
<header class="top">
<p class="eyebrow">資料に基づく実装提案 ・ {esc(t.get("device"))}</p>
<h1>{esc(data.get("request")) or "（依頼文がありません）"}</h1>
<div class="legend"><span class="tag tag-ok sample">{TAG_OK}</span><span>資料のそのページに語句がある／コードの行が一致</span>
<span class="tag tag-ai sample">{TAG_AI}</span><span>AIが書いた説明。正しさは誰も確かめていない</span>
<span class="tag tag-muted sample">{TAG_TODO}</span><span>機械では照合していない</span></div>
<nav class="toc" aria-label="目次">{toc}</nav>
</header>
<main>
{sec_request(c)}
{sec_gate(c)}
{sec_settings(c)}
{sec_changes(c)}
{sec_verification(c)}
{sec_risks(c)}
{sec_facts(c)}
{sec_checks(c)}
</main>
<footer><p>render_proposal.py が生成した単一の HTML です。外部への通信はありません。{esc(vp.DISCLAIMER)}</p></footer>
<script>{JS}</script>
</body>
</html>
"""


CSS = r"""
:root{color-scheme:light dark;
--bg:#f8f7f4;--surface:#fff;--ink:#1d2127;--muted:#5b636e;--line:#dedad2;--soft:#efede8;
--accent:#2456c3;--accent-soft:#e7edfb;--ok:#1d6a40;--ok-soft:#e3f1e8;--ai:#77570c;--ai-soft:#f6eed8;
--bad:#b3261e;--bad-soft:#fcebea;--code:#f4f3ef;--hit:#fff1bd;--band:#b3261e;--add:#e3f1e8;--del:#fcebea}
@media (prefers-color-scheme:dark){:root{
--bg:#141619;--surface:#1b1e22;--ink:#e6e8eb;--muted:#a0a8b2;--line:#30353b;--soft:#22262b;
--accent:#86a8ff;--accent-soft:#1e2a45;--ok:#86d3a5;--ok-soft:#163021;--ai:#e2c473;--ai-soft:#33290f;
--bad:#ff8f86;--bad-soft:#3a1714;--code:#101215;--hit:#3b3413;--band:#a3221b;--add:#163021;--del:#3a1714}}
*{box-sizing:border-box}
[hidden]{display:none!important}
html{-webkit-text-size-adjust:100%;scroll-padding-top:1rem}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.75 system-ui,-apple-system,"Hiragino Sans","Hiragino Kaku Gothic ProN","Yu Gothic UI","Meiryo",sans-serif;}
code,pre,.mono{font-family:ui-monospace,"Cascadia Mono",Consolas,"BIZ UDGothic",Menlo,monospace}
h1,h2,h3{line-height:1.4;margin:0}
a{color:var(--accent)}
a:focus-visible,button:focus-visible,summary:focus-visible,textarea:focus-visible{outline:3px solid var(--accent);outline-offset:2px}
.banner{padding:.7rem max(1rem,calc((100vw - 1200px)/2));display:flex;flex-wrap:wrap;gap:.25rem 1rem;align-items:baseline;font-size:.95rem}
.banner-pass,.banner-none{background:var(--surface);border-bottom:1px solid var(--line);color:var(--muted)}
.banner-pass strong{color:var(--ok)}
.banner-none strong{color:var(--ai)}
.banner-fail{background:var(--band);color:#fff}
.banner-fail strong{font-size:1.05rem}
.banner-fail details{flex-basis:100%}
.banner-fail summary{cursor:pointer;text-decoration:underline}
.banner-fail code{background:rgba(255,255,255,.16);color:#fff;padding:0 .3em;border-radius:3px}
.banner-fail ul{margin:.4rem 0 0;padding-left:1.2rem;font-size:.9rem}
.top,main,footer{max-width:1200px;margin:0 auto;padding:0 1rem}
.top{padding-top:1.6rem;padding-bottom:.5rem}
.eyebrow{margin:0;color:var(--muted);font-size:.85rem;letter-spacing:.04em}
h1{font-size:1.45rem;font-weight:700;margin:.2rem 0 .3rem;text-wrap:pretty;overflow-wrap:anywhere}
.legend{display:flex;flex-wrap:wrap;gap:.3rem .6rem;align-items:center;margin-top:.8rem;font-size:.82rem;color:var(--muted)}
.legend span:not(.tag){margin-right:.8rem}
.toc{display:flex;flex-wrap:wrap;gap:.3rem .9rem;margin-top:.8rem;font-size:.88rem}
.tag{display:inline-block;font-size:.72rem;line-height:1.5;font-weight:600;padding:0 .45em;border-radius:4px;white-space:nowrap;vertical-align:.08em}
.tag-ok{color:var(--ok);background:var(--ok-soft)}
.tag-ok::before{content:"✓ "}
.tag-bad{color:var(--bad);background:var(--bad-soft)}
.tag-bad::before{content:"✕ "}
.tag-warn{color:var(--ai);background:var(--ai-soft)}
.tag-warn::before{content:"! "}
.tag-ai{color:var(--ai);background:var(--ai-soft)}
.tag-muted{color:var(--muted);background:var(--soft)}
h2{font-size:1.15rem;font-weight:700;margin-bottom:.3rem}
h2 .num{color:var(--accent);margin-right:.35rem}
h3{font-size:.98rem;margin:1rem 0 .3rem}
.block{margin-top:2.4rem}
.lead,.muted{color:var(--muted);font-size:.9rem;margin:.1rem 0 .8rem}
.small{font-size:.8rem}
.request{font-size:1.05rem;background:var(--surface);border:1px solid var(--line);border-radius:10px;padding:.7rem 1rem;margin:.4rem 0 .8rem;white-space:pre-wrap;overflow-wrap:anywhere}
.facts-dl{display:grid;grid-template-columns:repeat(auto-fit,minmax(13rem,1fr));gap:.5rem 1.2rem;margin:.6rem 0}
.facts-dl div{border-left:3px solid var(--line);padding-left:.7rem}
.facts-dl dt{font-size:.78rem;color:var(--muted)}
.facts-dl dd{margin:0;overflow-wrap:anywhere}
.warn-txt{color:var(--ai);font-weight:600}
.tablewrap{overflow-x:auto;border:1px solid var(--line);border-radius:10px;background:var(--surface)}
table{border-collapse:collapse;width:100%;font-size:.88rem}
th,td{text-align:left;vertical-align:top;padding:.45rem .6rem;border-bottom:1px solid var(--line)}
th{font-size:.78rem;color:var(--muted);font-weight:600;background:var(--soft);white-space:nowrap}
tr:last-child td{border-bottom:0}
td{overflow-wrap:anywhere}
table.settings td:nth-child(8){min-width:18rem}
tr:target,article:target,figure:target{outline:3px solid var(--accent);outline-offset:-3px}
.st{font-size:.78rem;font-weight:700;padding:.05rem .4rem;border-radius:4px;white-space:nowrap}
.st-add{color:var(--accent);background:var(--accent-soft)}
.st-exists{color:var(--ok);background:var(--ok-soft)}
.st-not_applicable{color:var(--muted);background:var(--soft)}
.st-unknown{color:var(--ai);background:var(--ai-soft)}
.filters{display:flex;flex-wrap:wrap;gap:.4rem;margin:.2rem 0 .7rem}
.btn{font:inherit;font-size:.88rem;cursor:pointer;color:var(--ink);background:var(--surface);border:1px solid var(--line);border-radius:7px;padding:.25rem .75rem}
.btn:hover{border-color:var(--accent);color:var(--accent)}
.btn[aria-pressed="true"]{background:var(--accent-soft);border-color:var(--accent);color:var(--accent);font-weight:600}
.btn.primary{border-color:var(--accent);color:var(--accent);font-weight:600}
.ai{margin:.2rem 0 .4rem}
.ai .tag{margin-right:.5rem}
.ai .txt{white-space:pre-wrap;overflow-wrap:anywhere}
.ai.small{font-size:.85rem}
.ref{font-family:ui-monospace,Consolas,monospace;font-size:.85em;margin-right:.25rem}
.ref.missing{color:var(--bad);text-decoration:line-through}
.preds{list-style:none;padding:0;margin:0;display:grid;gap:.8rem}
.gate{background:var(--surface);border:1px solid var(--line);border-radius:10px;padding:.8rem 1rem}
.q{margin:0 0 .3rem;font-weight:600;overflow-wrap:anywhere}
.qn{color:var(--muted);font-weight:500;font-size:.8rem;margin-right:.6rem}
.why,.look{margin:.1rem 0;font-size:.9rem;overflow-wrap:anywhere}
.lbl{font-size:.78rem;color:var(--muted);font-weight:600;margin-right:.3rem}
label.lbl{display:block;margin-top:.5rem}
textarea{width:100%;font:inherit;font-size:.92rem;color:var(--ink);background:var(--bg);border:1px solid var(--line);border-radius:7px;padding:.4rem .6rem;resize:vertical}
.reveal{margin-top:.5rem}
.aiview{margin-top:.5rem;border-top:1px solid var(--line);padding-top:.4rem}
.export{margin-top:1rem;display:flex;flex-wrap:wrap;gap:.6rem;align-items:center}
.mdout{flex-basis:100%;font-family:ui-monospace,Consolas,monospace;font-size:.82rem}
details.more{margin-top:1rem}
details summary{cursor:pointer;color:var(--accent);font-size:.9rem}
.issues{font-size:.85rem;padding-left:1.2rem;color:var(--muted);margin:.3rem 0}
.issues li.e{color:var(--bad)}
.issues code,ul.plain code,.meta code,td code{background:var(--soft);padding:0 .3em;border-radius:3px;font-size:.88em;overflow-wrap:anywhere}
.alert{border-left:4px solid var(--bad);background:var(--bad-soft);padding:.5rem .8rem;margin:.4rem 0 .8rem}
.alert ul{margin:.2rem 0 0;padding-left:1.2rem}
ul.plain{list-style:none;margin:0;padding:0}
ul.plain li{margin:.25rem 0;overflow-wrap:anywhere}
.code{margin:.5rem 0 .6rem;border:1px solid var(--line);border-radius:8px;overflow:hidden;background:var(--code)}
.code figcaption{display:flex;justify-content:space-between;gap:.5rem;align-items:center;padding:.25rem .6rem;font-size:.78rem;border-bottom:1px solid var(--line);background:var(--surface)}
.code .loc{font-family:ui-monospace,Consolas,monospace;color:var(--muted);overflow-wrap:anywhere}
.code.bad{border-color:var(--bad)}
.code pre{margin:0;padding:.45rem 0;overflow-x:auto;font-size:13px;line-height:1.6;tab-size:4}
.row{display:inline-block;min-width:100%;padding:0 .8rem 0 .4rem;white-space:pre}
.row.hit{background:var(--hit)}
.ln{display:inline-block;width:3.2em;padding-right:.8em;text-align:right;color:var(--muted);user-select:none;opacity:.8}
.row.hit .ln{color:var(--ink);font-weight:700;opacity:1}
.da{background:var(--add)}.dd{background:var(--del)}.dk{color:var(--accent)}.dh{color:var(--muted);font-weight:600}
.nocode{font-size:.8rem;color:var(--muted);margin:.3rem .6rem}
.change{background:var(--surface);border:1px solid var(--line);border-radius:10px;padding:.6rem 1rem;margin:.8rem 0}
.change h3{margin:.2rem 0 .2rem;overflow-wrap:anywhere}
.meta{margin:0;color:var(--muted);font-size:.85rem}
.ev{margin:0;white-space:pre-wrap;font-size:.8rem;max-width:22rem}
.unknowns{margin:0;padding-left:1.3rem}
.unknowns li{margin:.3rem 0;overflow-wrap:anywhere}
.warnbox{border-left:4px solid var(--ai);background:var(--ai-soft);padding:.5rem .8rem;margin:0}
.factgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,22rem),1fr));gap:.7rem}
.fact{background:var(--surface);border:1px solid var(--line);border-radius:10px;padding:.5rem .9rem}
.fact h3{margin:.2rem 0}
.cites li{font-size:.86rem}
.docname{color:var(--muted)}
.phrase{background:var(--hit);padding:0 .15em}
.cmd{color:var(--muted)}
#checks details{margin:.3rem 0}
footer{margin-top:3rem;padding-bottom:2rem;color:var(--muted);font-size:.8rem}
@media (max-width:860px){h1{font-size:1.25rem}table.settings td:nth-child(8){min-width:14rem}}
@media (max-width:700px){
table.settings thead{display:none}
table.settings,table.settings tbody,table.settings tr,table.settings td{display:block;width:100%}
table.settings tr{border-bottom:2px solid var(--line);padding:.3rem 0}
table.settings tr[hidden]{display:none!important}
table.settings td{border:0;padding:.15rem .7rem}
table.settings td:nth-child(8){min-width:0}
table.settings td::before{content:attr(data-label);display:block;font-size:.72rem;color:var(--muted);font-weight:600}
}
@media (prefers-reduced-motion:reduce){*{transition:none!important}}
@media print{.filters,.export button,.reveal{display:none}.aiview[hidden]{display:block!important}tr[hidden]{display:table-row!important}}
"""

JS = r"""
(function(){
'use strict';
function $(s, r){ return (r || document).querySelector(s); }
function $$(s, r){ return Array.prototype.slice.call((r || document).querySelectorAll(s)); }
var openedBeforeWriting = {};

$$('.reveal').forEach(function(b){
  b.addEventListener('click', function(){
    var box = document.getElementById(b.getAttribute('aria-controls'));
    var gate = b.closest('.gate');
    var n = gate ? gate.getAttribute('data-n') : '';
    var open = box.hidden;
    if (open && !(n in openedBeforeWriting)) {
      var ta = gate ? $('textarea', gate) : null;
      openedBeforeWriting[n] = !(ta && ta.value.trim());
    }
    box.hidden = !open;
    b.setAttribute('aria-expanded', open ? 'true' : 'false');
    b.textContent = open ? 'AIの見解を閉じる' : 'AIの見解を開く';
  });
});

var rows = $$('tr.srow'), filts = $$('.filt'), count = $('#filter-count');
function applyFilter(f){
  var shown = 0;
  rows.forEach(function(r){
    var on = (f === 'all' || r.getAttribute('data-status') === f);
    r.hidden = !on;
    if (on) shown++;
  });
  filts.forEach(function(b){ b.setAttribute('aria-pressed', b.getAttribute('data-filter') === f ? 'true' : 'false'); });
  if (count) count.textContent = shown + ' / ' + rows.length + ' 件を表示';
}
filts.forEach(function(b){ b.addEventListener('click', function(){ applyFilter(b.getAttribute('data-filter')); }); });

function revealTarget(){
  var id = decodeURIComponent(location.hash.slice(1));
  if (!id) return;
  var el = document.getElementById(id);
  if (!el) return;
  var row = el.closest('tr.srow');
  if (row && row.hidden) applyFilter('all');
}
window.addEventListener('hashchange', revealTarget);

function text(el){ return el ? el.textContent.replace(/\s+/g, ' ').trim() : ''; }
function buildMarkdown(){
  var out = [];
  out.push('# 人が判断すること（記入）');
  out.push('');
  out.push('- 依頼: ' + text($('.request')));
  out.push('- 書き出し: ' + new Date().toISOString());
  out.push('');
  $$('.gate').forEach(function(g, i){
    var n = g.getAttribute('data-n');
    var ans = $('textarea', g).value.trim();
    var box = $('.aiview', g);
    out.push('## 問い ' + (i + 1) + ': ' + text($('.gate-q', g)));
    out.push('');
    out.push('- なぜ人が判断するか: ' + text($('.gate-why', g)));
    out.push('- 見るもの: ' + text($('.gate-look', g)));
    out.push('- 自分の予想・判断:');
    out.push('');
    (ans ? ans.split(/\r?\n/) : ['（未記入）']).forEach(function(l){ out.push('    ' + l); });
    out.push('');
    if (box) {
      if (n in openedBeforeWriting) {
        out.push('- AIの見解: 開いた（' + (openedBeforeWriting[n] ? '自分の判断を書く前に開いた' : '書いてから開いた') + '）');
        out.push('- AIの見解（未検証）: ' + text($('.txt', box)));
      } else {
        out.push('- AIの見解: 開いていない');
      }
      out.push('');
    }
  });
  return out.join('\n') + '\n';
}
var exp = $('#export-md'), mdOut = $('#md-out'), note = $('#export-note');
if (exp) exp.addEventListener('click', function(){
  var md = buildMarkdown();
  mdOut.value = md;
  mdOut.hidden = false;
  try {
    var blob = new Blob([md], {type: 'text/markdown;charset=utf-8'});
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url;
    a.download = 'proposal-judgement.md';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(function(){ URL.revokeObjectURL(url); }, 1000);
    note.textContent = 'proposal-judgement.md として保存しました。保存されない場合は下の欄から写してください。';
  } catch (e) {
    note.textContent = '保存できませんでした。下の欄から写してください。';
  }
});
applyFilter('all');
revealTarget();
})();
"""


# ---------------------------------------------------------------- 実行
def is_own_output(path: Path) -> bool:
    """このツールが以前に書き出した HTML か（先頭が DOCTYPE で、生成の印がある）。"""
    try:
        with open(path, "rb") as fh:
            head = fh.read(64)
            rest = fh.read(64 << 20)
    except OSError:
        return False
    text = (head + rest).decode("utf-8", "replace")
    if not text.lstrip("\ufeff").lstrip().lower().startswith("<!doctype html"):
        return False
    return any(m in text for m in OWN_MARKERS)


def check_output_path(out_path) -> None:
    """-o が既存のファイル（入力の JSON、索引、資料、コードなど）を壊さないか確かめる。

    書けるのは、まだないファイルか、このツールが以前に作った HTML だけ。"""
    out = Path(out_path)
    if out.is_dir():
        raise vp.UsageError(f"-o にフォルダは指定できません: {out}")
    if out.exists() and not is_own_output(out):
        raise vp.UsageError(
            f"-o のファイルはすでにあり、render_proposal.py が作った HTML ではないため上書きしません: {out}。"
            "入力の proposal.json・索引・資料・コードを壊さないためです。別の名前（例: proposal.html）を指定してください。")


def render(proposal_path, out_path, index_dir=None, root=None) -> int:
    proposal_path = Path(proposal_path)
    if not proposal_path.is_file():
        raise vp.UsageError(f"proposal.json が見つかりません: {proposal_path}")
    check_output_path(out_path)
    try:
        data = json.loads(proposal_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise vp.UsageError(f"proposal.json を JSON として読めません: {e}") from e
    if not isinstance(data, dict):
        raise vp.UsageError("proposal.json の最上位がオブジェクトではありません。")
    rep = None
    root_p = Path(root) if root else None
    if index_dir and root:
        rep = vp.verify_data(data, proposal_path.resolve().parent, index_dir, root_p)
    page = render_html(data, rep, root_p)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8", newline="\n")
    return 1 if rep and rep["errors"] else 0


def main(argv: list[str] | None = None) -> int:
    index_docs.force_utf8_stdio()
    ap = argparse.ArgumentParser(prog="render_proposal.py", description="proposal.json を単一の HTML にする（外部通信なし）")
    ap.add_argument("proposal")
    ap.add_argument("--index", help="索引フォルダ（--root と一緒に指定すると照合する）")
    ap.add_argument("--root", help="参照コードのフォルダ")
    ap.add_argument("-o", "--output", required=True)
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    if bool(args.index) != bool(args.root):
        print("使い方の誤り: 照合するには --index と --root を両方指定してください。", file=sys.stderr)
        return 2
    try:
        code = render(args.proposal, args.output, args.index, args.root)
    except (vp.UsageError, index_docs.UsageError) as e:
        print(f"使い方の誤り: {e}", file=sys.stderr)
        return 2
    if not args.index:
        print(f"HTML を書き出しました: {args.output}（未照合。--index と --root で照合できます）")
    elif code == 0:
        print(f"HTML を書き出しました: {args.output}（機械照合で誤りなし。{vp.DISCLAIMER}）")
    else:
        print(f"HTML を書き出しました: {args.output}（機械照合で誤りあり。ページ上部に赤い帯で表示しています）")
    return code


if __name__ == "__main__":
    sys.exit(main())
