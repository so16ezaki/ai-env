#!/usr/bin/env python3
"""コード地図 codemap.json を、外部通信なしの単一 HTML にする。

内部で verify_map の機械照合を行い、不合格なら画面の最上部に赤い帯で示す（HTML は出力する）。
確認コマンド（predictions の cmd）は実行しない。
-o は、まだないファイルか、このツールが以前に作った HTML だけに書く（地図やコードを上書きしない）。
全体図は Python で層状に配置した inline SVG。地図の文字列はすべてエスケープする。

使い方:
  python render_map.py codemap.json --root <project> -o map.html

終了コード: 0 出力済み・機械照合で誤りなし / 1 出力済みだが機械照合で不合格 / 2 使い方の誤り
"""
from __future__ import annotations

import argparse
import html
import json
import os
import sys
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import verify_map  # noqa: E402

TAG_OK = "照合済み"
TAG_BAD = "不一致"
TAG_AI = "AIの説明・意味は未検証"
NO_CITE = '<p class="nocode">この段には引用がありません。</p>'
GENERATOR = "render_map.py"
OWN_MARKERS = (f'<meta name="generator" content="{GENERATOR}">', "render_map.py が生成した単一の HTML")
CONTEXT = 3

# ---------------------------------------------------------------- 文字幅と配置
LABEL_SIZE = 14.0
SUB_SIZE = 11.5
BOX_PAD = 12.0
BOX_H = 52.0
MIN_W, MAX_W = 120.0, 232.0
H_GAP = 32.0
DUMMY_W = 6.0
DUMMY_GAP = 14.0
V_GAP = 60.0
MARGIN = 14.0


def _char_w(ch: str, size: float, mono: bool = False) -> float:
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return size
    if unicodedata.combining(ch):
        return 0.0
    if mono:
        return 0.62 * size
    if ch in "il.,:;'|!`":
        return 0.34 * size
    if ch.isupper() or ch in "mwMW@%&":
        return 0.78 * size
    return 0.62 * size


def text_width(s: str, size: float, mono: bool = False) -> float:
    return sum(_char_w(c, size, mono) for c in s)


def truncate(s: str, size: float, max_w: float, mono: bool = False) -> str:
    if text_width(s, size, mono) <= max_w:
        return s
    ell = text_width("…", size, mono)
    out, w = [], 0.0
    for c in s:
        cw = _char_w(c, size, mono)
        if w + cw + ell > max_w:
            break
        out.append(c)
        w += cw
    return "".join(out).rstrip() + "…"


def _crossings(upper: list, lower: list, links: list) -> int:
    pu = {v: i for i, v in enumerate(upper)}
    pl = {v: i for i, v in enumerate(lower)}
    segs = [(pu[a], pl[b]) for a, b in links if a in pu and b in pl]
    n = 0
    for i in range(len(segs)):
        for j in range(i + 1, len(segs)):
            if (segs[i][0] - segs[j][0]) * (segs[i][1] - segs[j][1]) < 0:
                n += 1
    return n


def layout(nodes: list, edges: list) -> dict:
    """層状の自動配置。

    nodes: [(名前, 補足)]、edges: [(u, v)]（添字）。
    戻り値: width, height, boxes [{x,y,w,h,label,sub}], edges [{u,v,points,reversed,d}]
    箱どうしは重ならず、辺は層をまたぐとき仮の点を通るので箱を貫かない。
    """
    n = len(nodes)
    if n == 0:
        return {"width": 2 * MARGIN, "height": 2 * MARGIN, "boxes": [], "edges": []}
    inner = [max(text_width(str(lbl), LABEL_SIZE), text_width(str(sub), SUB_SIZE, True)) for lbl, sub in nodes]
    W = min(MAX_W, max(MIN_W, max(inner) + 2 * BOX_PAD))
    labels = [truncate(str(lbl), LABEL_SIZE, W - 2 * BOX_PAD) for lbl, _ in nodes]
    subs = [truncate(str(sub), SUB_SIZE, W - 2 * BOX_PAD, True) for _, sub in nodes]

    uniq, seen = [], set()
    for u, v in edges:
        if not (0 <= u < n and 0 <= v < n) or u == v or (u, v) in seen:
            continue
        seen.add((u, v))
        uniq.append((u, v))

    # 循環を断つ：深さ優先で戻り辺を見つけて向きを反転
    out_adj = {i: [v for (u, v) in uniq if u == i] for i in range(n)}
    color = [0] * n
    back = set()

    def dfs(s):
        stack = [(s, iter(out_adj[s]))]
        color[s] = 1
        while stack:
            node, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                color[node] = 2
                stack.pop()
            elif color[nxt] == 1:
                back.add((node, nxt))
            elif color[nxt] == 0:
                color[nxt] = 1
                stack.append((nxt, iter(out_adj[nxt])))

    for i in range(n):
        if color[i] == 0:
            dfs(i)
    dag = [((v, u) if (u, v) in back else (u, v)) for (u, v) in uniq]

    # 層：最長経路
    layer = [0] * n
    indeg = [0] * n
    for _, v in dag:
        indeg[v] += 1
    queue = [i for i in range(n) if indeg[i] == 0]
    succ = {i: [] for i in range(n)}
    for a, b in dag:
        succ[a].append(b)
    while queue:
        a = queue.pop(0)
        for b in succ[a]:
            layer[b] = max(layer[b], layer[a] + 1)
            indeg[b] -= 1
            if indeg[b] == 0:
                queue.append(b)
    # 出る辺だけの節は、行き先の直前の層まで下げて辺を短くする
    for a in sorted(range(n), key=lambda i: -layer[i]):
        if succ[a] and not any(a == b for _, b in dag):
            layer[a] = max(layer[a], min(layer[b] for b in succ[a]) - 1)

    # 層をまたぐ辺に仮の点を入れる
    width = {i: W for i in range(n)}
    el_layer = {i: layer[i] for i in range(n)}
    chains = []
    links = []
    nid = n
    for a, b in dag:
        chain = [a]
        for L in range(layer[a] + 1, layer[b]):
            el_layer[nid] = L
            width[nid] = DUMMY_W
            chain.append(nid)
            nid += 1
        chain.append(b)
        chains.append(chain)
        links.extend(zip(chain, chain[1:]))
    depth = max(el_layer.values()) + 1
    layers = [[] for _ in range(depth)]
    for el in sorted(el_layer):
        layers[el_layer[el]].append(el)

    up = {el: [] for el in el_layer}
    down = {el: [] for el in el_layer}
    for a, b in links:
        down[a].append(b)
        up[b].append(a)

    # 並び順：重心法を数回往復し、交差の最も少ない並びを採る
    def total_cross(ls):
        return sum(_crossings(ls[i], ls[i + 1], links) for i in range(len(ls) - 1))

    best = [list(L) for L in layers]
    best_c = total_cross(best)
    cur = [list(L) for L in layers]
    for it in range(12):
        rng = range(1, depth) if it % 2 == 0 else range(depth - 2, -1, -1)
        for i in rng:
            ref = cur[i - 1] if it % 2 == 0 else cur[i + 1]
            pos = {v: k for k, v in enumerate(ref)}
            nb = up if it % 2 == 0 else down

            def key(el, _pos=pos, _nb=nb, _row=cur[i]):
                ps = [_pos[x] for x in _nb[el] if x in _pos]
                return sum(ps) / len(ps) if ps else _row.index(el)
            cur[i] = sorted(cur[i], key=key)
        c = total_cross(cur)
        if c < best_c:
            best, best_c = [list(L) for L in cur], c
    layers = best

    def sep(a, b):
        gap = H_GAP if (a < n and b < n) else DUMMY_GAP
        return (width[a] + width[b]) / 2 + gap

    # 横位置：つながる相手の平均に寄せ、間隔の制約を守る
    x = {}
    for row in layers:
        cx = 0.0
        for k, el in enumerate(row):
            cx = cx + (sep(row[k - 1], el) if k else width[el] / 2)
            x[el] = cx
        mid = (x[row[0]] + x[row[-1]]) / 2
        for el in row:
            x[el] -= mid
    for it in range(10):
        order = range(depth) if it % 2 == 0 else range(depth - 1, -1, -1)
        for i in order:
            row = layers[i]
            want = []
            for el in row:
                nbs = up[el] + down[el]
                want.append(sum(x[v] for v in nbs) / len(nbs) if nbs else x[el])
            placed = []
            for k, el in enumerate(row):
                p = want[k] if k == 0 else max(want[k], placed[-1] + sep(row[k - 1], el))
                placed.append(p)
            shift = sum(w - p for w, p in zip(want, placed)) / len(row)
            for k, el in enumerate(row):
                x[el] = placed[k] + shift
    left = min(x[el] - width[el] / 2 for el in x)
    for el in x:
        x[el] += MARGIN - left
    total_w = max(x[el] + width[el] / 2 for el in x) + MARGIN

    def ytop(L):
        return MARGIN + L * (BOX_H + V_GAP)

    total_h = ytop(depth - 1) + BOX_H + MARGIN
    boxes = [{"x": round(x[i] - W / 2, 2), "y": ytop(layer[i]), "w": W, "h": BOX_H,
              "label": labels[i], "sub": subs[i]} for i in range(n)]

    # 出入口の位置：同じ箱から出る（入る）辺を横に散らす
    def ports(groups):
        res = {}
        for el, items in groups.items():
            items.sort(key=lambda t: t[1])
            k = len(items)
            step = min(12.0, (W * 0.6) / max(1, k - 1)) if k > 1 else 0.0
            for j, (ci, _) in enumerate(items):
                res[(el, ci)] = (j - (k - 1) / 2) * step
        return res

    outs, ins = {}, {}
    for ci, ch in enumerate(chains):
        outs.setdefault(ch[0], []).append((ci, x[ch[1]]))
        ins.setdefault(ch[-1], []).append((ci, x[ch[-2]]))
    pout, pin = ports(outs), ports(ins)

    out_edges = []
    for ci, ((u, v), ch) in enumerate(zip(uniq, chains)):
        a, b = ch[0], ch[-1]
        pts = [(x[a] + pout[(a, ci)], ytop(layer[a]) + BOX_H)]
        for d in ch[1:-1]:
            pts.append((x[d], ytop(el_layer[d])))
            pts.append((x[d], ytop(el_layer[d]) + BOX_H))
        pts.append((x[b] + pin[(b, ci)], ytop(layer[b])))
        pts = [(round(px, 2), round(py, 2)) for px, py in pts]
        dpath = f"M{pts[0][0]},{pts[0][1]}"
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            if x1 == x2:
                dpath += f" L{x2},{y2}"
            else:
                my = round((y1 + y2) / 2, 2)
                dpath += f" C{x1},{my} {x2},{my} {x2},{y2}"
        out_edges.append({"u": u, "v": v, "points": pts, "reversed": (u, v) in back, "d": dpath})
    return {"width": round(total_w, 2), "height": round(total_h, 2), "boxes": boxes, "edges": out_edges}


# ---------------------------------------------------------------- HTML の部品
def esc(s) -> str:
    return html.escape("" if s is None else str(s), quote=True)


def _s(v) -> str:
    return v if isinstance(v, str) else ""


def _list(v) -> list:
    return v if isinstance(v, list) else []


def _dict(v) -> dict:
    return v if isinstance(v, dict) else {}


def json_for_script(obj) -> str:
    s = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    for a, b in (("<", "\\u003c"), (">", "\\u003e"), ("&", "\\u0026"),
                 (" ", "\\u2028"), (" ", "\\u2029")):
        s = s.replace(a, b)
    return s


class Page:
    def __init__(self, cmap, rep, root):
        self.m = cmap if isinstance(cmap, dict) else {}
        self.rep = rep
        self.files = verify_map._Verifier({}, root, False, None, 1)
        self.listed = _dict(self.m.get("files"))
        self.err_by_loc = {}
        for e in rep["errors"]:
            self.err_by_loc.setdefault(e["where"], []).append(e)

    def ai(self, text, cls="ai") -> str:
        if not _s(text).strip():
            return f'<p class="{cls} empty"><span class="tag tag-ai">{TAG_AI}</span><span class="txt">（説明がありません）</span></p>'
        return f'<p class="{cls}"><span class="tag tag-ai">{TAG_AI}</span><span class="txt">{esc(text)}</span></p>'

    def code(self, loc, cite) -> str:
        c = _dict(cite)
        path, line, text = c.get("path"), c.get("line"), c.get("text")
        status = self.rep["cites"].get(loc, "error")
        label = f"{path}:{line}" if isinstance(path, str) else "（パスなし）"
        ok = status == "ok"
        tag = f'<span class="tag tag-ok">{TAG_OK}</span>' if ok else f'<span class="tag tag-bad">{TAG_BAD}</span>'
        body = ""
        lines = None
        if isinstance(path, str) and path in self.listed and verify_map.check_rel_path(path) is None:
            lines = self.files.read(path)[0]  # root の外を指すパスは read が読まない
        if lines is not None and isinstance(line, int) and not isinstance(line, bool) and 1 <= line <= len(lines):
            lo, hi = max(1, line - CONTEXT), min(len(lines), line + CONTEXT)
            if hi == len(lines) and lines[-1] == "" and hi > line:
                hi -= 1
            rows = []
            for k in range(lo, hi + 1):
                hit = " hit" if k == line else ""
                rows.append(f'<span class="row{hit}"><span class="ln" aria-hidden="true">{k}</span>'
                            f'<span class="src">{esc(lines[k - 1])}</span></span>')
            body = '<pre><code>' + "\n".join(rows) + '</code></pre>'
        else:
            body = '<p class="nocode">このパス・行のコードは表示できません（root の外、files にない、または存在しない行）。</p>'
        extra = ""
        if not ok:
            msgs = "".join(f"<li><code>{esc(e['code'])}</code> {esc(e['message'])}</li>"
                           for e in self.err_by_loc.get(loc, []))
            extra = (f'<div class="claim">地図が引用した内容：<code>{esc(text)}</code>'
                     + (f"<ul>{msgs}</ul>" if msgs else "") + "</div>")
        cls = "code ok" if ok else "code bad"
        return (f'<figure class="{cls}"><figcaption><span class="loc">{esc(label)}</span>{tag}</figcaption>'
                f"{body}{extra}</figure>")


def render_html(cmap, rep, root) -> str:
    pg = Page(cmap, rep, root)
    m = pg.m
    nodes = [n for n in _list(m.get("nodes")) if isinstance(n, dict)]
    node_pos = {}
    all_nodes = _list(m.get("nodes"))
    idx_of = {}
    for i, n in enumerate(nodes):
        nid = n.get("id")
        if isinstance(nid, str) and nid not in idx_of:
            idx_of[nid] = i
    for i, n in enumerate(all_nodes):
        if isinstance(n, dict):
            node_pos[id(n)] = i

    # 辺のまとまり（同じ向きの同じ組）
    groups, group_of, group_edges = [], {}, []
    edges = _list(m.get("edges"))
    for ei, e in enumerate(edges):
        if not isinstance(e, dict):
            continue
        u, v = idx_of.get(_s(e.get("from"))), idx_of.get(_s(e.get("to")))  # 文字列でない ID は結ばない
        if u is None or v is None:
            continue
        key = (u, v)
        if key not in group_of:
            group_of[key] = len(groups)
            groups.append(key)
            group_edges.append([])
        group_edges[group_of[key]].append(ei)

    def files_label(n):
        fs = [f for f in _list(n.get("files")) if isinstance(f, str)]
        if not fs:
            return ""
        return fs[0] + (f" ほか{len(fs) - 1}" if len(fs) > 1 else "")

    lay = layout([(_s(n.get("name")) or _s(n.get("id")) or "（名前なし）", files_label(n)) for n in nodes],
                 [g for g in groups if g[0] != g[1]])
    lay_edge = {(e["u"], e["v"]): e for e in lay["edges"]}

    # ---- 全体図 SVG
    svg = []
    W, H = lay["width"], lay["height"]
    svg.append(f'<svg class="graph" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
               f'style="min-width:{min(W, 480)}px" role="group" aria-label="全体図：箱は部品、矢印は呼び出しの向き">')
    svg.append('<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
               'orient="auto-start-reverse"><path class="arrowhead" d="M0,0 L10,5 L0,10 z"/></marker>'
               '<marker id="arrow-on" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
               'orient="auto-start-reverse"><path class="arrowhead-on" d="M0,0 L10,5 L0,10 z"/></marker></defs>')
    svg.append('<g class="edges">')
    for g, (u, v) in enumerate(groups):
        le = lay_edge.get((u, v))
        if not le:
            continue
        syms = ", ".join(_s(edges[ei].get("symbol")) for ei in group_edges[g])
        title = f"{_s(nodes[u].get('name'))} → {_s(nodes[v].get('name'))}：{syms}"
        rev = " rev" if le["reversed"] else ""
        svg.append(f'<g class="edge" data-group="{g}"><title>{esc(title)}</title>'
                   f'<path class="edge-hit" d="{le["d"]}"/><path class="edge-line{rev}" d="{le["d"]}"/></g>')
    svg.append("</g><g class=\"nodes\">")
    for i, (n, b) in enumerate(zip(nodes, lay["boxes"])):
        cx = round(b["x"] + b["w"] / 2, 2)
        name = _s(n.get("name")) or _s(n.get("id"))
        svg.append(f'<g class="node" data-node="{i}" tabindex="0" role="button" '
                   f'aria-label="{esc(name)}（{esc(files_label(n))}）を選ぶ">'
                   f"<title>{esc(name)}</title>"
                   f'<rect x="{b["x"]}" y="{b["y"]}" width="{b["w"]}" height="{b["h"]}" rx="8"/>'
                   f'<text class="nlabel" x="{cx}" y="{b["y"] + 22}" text-anchor="middle">{esc(b["label"])}</text>'
                   f'<text class="nsub" x="{cx}" y="{b["y"] + 40}" text-anchor="middle">{esc(b["sub"])}</text></g>')
    svg.append("</g></svg>")

    # ---- パネル：流れの段
    views = []
    flow_items = [(fi, f) for fi, f in enumerate(_list(m.get("flows"))) if isinstance(f, dict)]
    flows = [f for _, f in flow_items]
    flow_data = []
    for fi_local, (fi, f) in enumerate(flow_items):
        steps = [s for s in _list(f.get("steps"))]
        sd = []
        prev = None
        for si, s in enumerate(steps):
            s = _dict(s)
            ni = idx_of.get(_s(s.get("node")))
            g = None
            if prev is not None and ni is not None and prev != ni:
                g = group_of.get((prev, ni), group_of.get((ni, prev)))
            sd.append({"node": ni, "group": g})
            node = nodes[ni] if ni is not None else {}
            hidden = "" if (fi_local == 0 and si == 0) else " hidden"
            via = ""
            if g is not None:
                gu, gv = groups[g]
                syms = "、".join(_s(edges[ei].get("symbol")) for ei in group_edges[g])
                arrow = "→" if (gu, gv) == (prev, ni) else "←"
                via = (f'<p class="via"><span class="from">{esc(_s(nodes[prev].get("name")))}</span> {arrow} '
                       f'<code>{esc(syms)}</code></p>')
            figs = "".join(pg.code(f"flows[{fi}].steps[{si}].evidence[{k}]", c)
                           for k, c in enumerate(_list(s.get("evidence"))))
            views.append(
                f'<article class="view step-view" data-flow="{fi_local}" data-step="{si}"{hidden}>'
                f'<p class="crumb">段 {si + 1} / {len(steps)}</p>'
                f'<h3>{esc(_s(node.get("name")) or s.get("node"))} <span class="nid">{esc(s.get("node"))}</span></h3>'
                f"{via}{pg.ai(s.get('what'))}{figs or NO_CITE}</article>")
            prev = ni
        flow_data.append({"steps": sd})

    # ---- パネル：部品
    node_groups = [[g for g, (u, v) in enumerate(groups) if i in (u, v)] for i in range(len(nodes))]
    for i, n in enumerate(nodes):
        pi = node_pos[id(n)]
        links = []
        for g in node_groups[i]:
            u, v = groups[g]
            syms = "、".join(_s(edges[ei].get("symbol")) for ei in group_edges[g])
            if u == i and v == i:
                text = f"自分自身 ・ {syms}"
            elif u == i:
                text = f"→ {_s(nodes[v].get('name'))} ・ {syms}"
            else:
                text = f"← {_s(nodes[u].get('name'))} ・ {syms}"
            links.append(f'<li><button type="button" class="link" data-group="{g}">{esc(text)}</button></li>')
        files = "".join(f"<li><code>{esc(f)}</code></li>" for f in _list(n.get("files")))
        figs = "".join(pg.code(f"nodes[{pi}].evidence[{k}]", c) for k, c in enumerate(_list(n.get("evidence"))))
        views.append(
            f'<article class="view node-view" data-node="{i}" hidden>'
            f'<p class="crumb">部品</p><h3>{esc(_s(n.get("name")))} <span class="nid">{esc(n.get("id"))}</span></h3>'
            f'{pg.ai(n.get("role"))}'
            f'<div class="facts"><div><h4>ファイル</h4><ul class="plain">{files}</ul></div>'
            + (f'<div><h4>つながり</h4><ul class="plain">{"".join(links)}</ul></div>' if links else "")
            + f"</div>{figs}</article>")

    # ---- パネル：つながり
    for g, (u, v) in enumerate(groups):
        parts = []
        for ei in group_edges[g]:
            e = edges[ei]
            parts.append(
                f'<section class="edge-item"><p class="sym">呼び出し：<code>{esc(_s(e.get("symbol")))}</code>{"（動的：つながりは未照合）" if e.get("dynamic") is True else ""}</p>'
                f'{pg.ai(e.get("why"))}'
                f'<h4>呼ぶ側（use）</h4>{pg.code(f"edges[{ei}].use", e.get("use"))}'
                f'<h4>定義（def）</h4>{pg.code(f"edges[{ei}].def", e.get("def"))}</section>')
        views.append(
            f'<article class="view edge-view" data-group="{g}" hidden><p class="crumb">つながり</p>'
            f'<h3>{esc(_s(nodes[u].get("name")))} → {esc(_s(nodes[v].get("name")))}</h3>{"".join(parts)}</article>')

    if not flows:
        views.insert(0, '<article class="view intro-view"><p class="crumb">案内</p>'
                        '<p>地図に代表的な処理の流れ（flows）がありません。全体図の箱を選ぶと、説明と該当コードを表示します。</p></article>')

    # ---- 予想
    preds_html = []
    pred_status = {p["index"]: p for p in rep.get("predictions", [])}
    for pi, p in enumerate(_list(m.get("predictions"))):
        p = _dict(p)
        check = _dict(p.get("check"))
        cmd = " ".join(str(x) for x in _list(check.get("cmd")))
        st = pred_status.get(pi, {})
        st_text = {"not_run": "未実行", "pass": "期待どおり", "fail": "期待と違う"}.get(st.get("status"), "未実行")
        figs = "".join(pg.code(f"predictions[{pi}].evidence[{k}]", c) for k, c in enumerate(_list(p.get("evidence"))))
        preds_html.append(
            f'<li class="pred"><p class="q"><span class="qn">問 {pi + 1}</span>{esc(_s(p.get("question")))}</p>'
            f'<details><summary>予想を決めたら、答えを見る</summary><div class="answer">'
            f'{pg.ai(p.get("answer"))}'
            f'<p class="check">'
            + (f'確かめ方：<code>{esc(cmd)}</code> の標準出力に <code>{esc(_s(check.get("expect")))}</code> が含まれるはず'
               if cmd else "確認コマンドなし（コードを読んで確かめてください）")
            + f' <span class="tag tag-muted">{st_text}</span>'
            + ('<span class="hint">verify_map.py --run-checks で実行できます</span>' if cmd and st_text == "未実行" else "")
            + f"</p>{figs}</div></details></li>")

    # ---- 分かっていないこと
    unknowns = [u for u in _list(m.get("unknowns")) if isinstance(u, str) and u.strip()]
    if unknowns:
        unk_html = '<ul class="unknowns">' + "".join(f"<li>{esc(u)}</li>" for u in unknowns) + "</ul>"
    else:
        unk_html = ('<p class="warnbox">unknowns が空です。確かめられなかったことが本当に無いのかは、'
                    "誰も確かめていません。</p>")

    # ---- 照合の詳細
    cc = rep["cite_counts"]
    cov = rep.get("coverage") or {}
    n_files = len(pg.listed)
    hash_bad = sum(1 for e in rep["errors"] if e["code"] == "hash_mismatch")
    detail_rows = [
        ("引用コード", f"{cc['total']} 件中 {cc['matched']} 件が実ファイルの行と一致"),
        ("ファイルのハッシュ", f"{n_files} 件中 {n_files - hash_bad} 件が一致" if n_files else "files がありません"),
    ]
    if cov:
        detail_rows.append(("網羅率", f"{cov['percent']}%（対象 {cov['covered'] + len(cov['uncovered'])} 件中 "
                                     f"{cov['covered']} 件、除外 {cov['excluded']} 件）"))
    detail_rows.append(("予想の確認コマンド", "未実行（このページは実行しません）"))
    detail_rows.append(("説明の意味", "未検証（独立したレビューが必要）"))
    dl = "".join(f"<div><dt>{esc(k)}</dt><dd>{esc(v)}</dd></div>" for k, v in detail_rows)
    lists = ""
    if rep["warnings"]:
        lists += ("<h3>警告</h3><ul class=\"issues\">" + "".join(
            f"<li><code>{esc(w['code'])}</code> {esc(w['where'])}：{esc(w['message'])}</li>" for w in rep["warnings"]) + "</ul>")
    excl = [x for x in _list(m.get("excluded")) if isinstance(x, dict)]
    if excl:
        lists += ("<h3>対象外にしたもの</h3><ul class=\"issues\">" + "".join(
            f"<li><code>{esc(x.get('pattern'))}</code> {esc(_s(x.get('why')))}</li>" for x in excl) + "</ul>")

    # ---- 帯
    n_err = len(rep["errors"])
    if rep["mechanical_ok"]:
        banner = (f'<div id="verify-passed" class="banner banner-pass"><strong>機械照合：誤りなし</strong>'
                  f'<span>引用 {cc["matched"]}/{cc["total"]} 件が実ファイルと一致し、ハッシュも一致しています。'
                  f"説明の意味は未検証です。</span></div>")
    else:
        items = "".join(f"<li><code>{esc(e['code'])}</code> {esc(e['where'])}：{esc(e['message'])}</li>"
                        for e in rep["errors"][:50])
        more = f"<li>ほか {n_err - 50} 件</li>" if n_err > 50 else ""
        banner = (f'<div id="verify-failed" class="banner banner-fail" role="alert">'
                  f"<strong>機械照合で不合格：誤り {n_err} 件</strong>"
                  f"<span>この地図の引用や参照が実際のコードと合っていません。内容を信用せず、地図を直してから使ってください。</span>"
                  f'<details><summary>誤りの一覧</summary><ul>{items}{more}</ul></details></div>')

    gen = _dict(m.get("generated"))
    flow_opts = ""
    if len(flows) > 1:
        flow_opts = ('<label class="flowsel"><span>流れ</span><select id="flow-select">' + "".join(
            f'<option value="{i}">{esc(_s(f.get("title")))}</option>' for i, f in enumerate(flows)) + "</select></label>")
    elif flows:
        flow_opts = f'<p class="flowname">{esc(_s(flows[0].get("title")))}</p>'
    stepper = ""
    if flows:
        n0 = len(flow_data[0]["steps"])
        stepper = (f'<div class="flowbar">{flow_opts}<div class="stepper">'
                   f'<button type="button" id="prev" disabled>← 前へ</button>'
                   f'<span id="counter" aria-live="polite">1 / {n0}</span>'
                   f'<button type="button" id="next"{" disabled" if n0 <= 1 else ""}>次へ →</button></div>'
                   f'<div class="progress" aria-hidden="true"><span id="bar" style="width:{100 / max(1, n0):.1f}%"></span></div></div>')

    data = {"flows": flow_data, "groups": [{"u": u, "v": v} for u, v in groups], "nodeGroups": node_groups}
    title = f"コード地図：{_s(m.get('project')) or '（名前なし）'}"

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
{banner}
<header class="top">
<p class="eyebrow">コード地図 ・ {esc(_s(m.get("project")))}</p>
<h1>{esc(_s(m.get("question")) or "（問いがありません）")}</h1>
<p class="meta">生成：{esc(_s(gen.get("by")))} ・ {esc(_s(gen.get("at")))}</p>
<div class="legend"><span class="tag tag-ok sample">{TAG_OK}</span><span>引用したコードが実ファイルの行と一致</span>
<span class="tag tag-ai sample">{TAG_AI}</span><span>AIが書いた説明。正しさは誰も確かめていない</span></div>
</header>
<main>
<section class="overview" aria-label="全体図と流れ">
<div class="diagram-col">
<h2>全体図</h2>
<p class="hint">箱を選ぶと説明とコードを表示します。キーボード：Tab で箱へ移り Enter、← → で流れを進める、Esc で流れに戻る。</p>
<div class="diagram">{"".join(svg)}</div>
</div>
<aside class="panel" id="panel" aria-label="詳細">
{stepper}
<button type="button" id="back" class="back" hidden>← 流れに戻る</button>
<div class="views">{"".join(views)}</div>
</aside>
</section>
<section class="block" id="predictions">
<h2>先に予想する</h2>
<p class="lead">答えを開く前に、自分の予想を決めてください。</p>
{('<ol class="preds">' + "".join(preds_html) + "</ol>") if preds_html else '<p class="muted">予想の問いはありません。</p>'}
</section>
<section class="block" id="unknowns">
<h2>分かっていないこと</h2>
{unk_html}
</section>
<section class="block" id="checks">
<h2>機械照合の詳細</h2>
<p class="muted">{esc(rep["disclaimer"])}</p>
<dl class="facts-dl">{dl}</dl>
{lists}
</section>
</main>
<footer><p>render_map.py が生成した単一の HTML です。外部への通信はありません。</p></footer>
<script type="application/json" id="map-data">{json_for_script(data)}</script>
<script>{JS}</script>
</body>
</html>
"""


CSS = r"""
:root{color-scheme:light dark;
--bg:#f8f7f4;--surface:#fff;--ink:#1d2127;--muted:#5b636e;--line:#dedad2;--soft:#efede8;
--accent:#2456c3;--accent-soft:#e7edfb;--ok:#1d6a40;--ok-soft:#e3f1e8;--ai:#77570c;--ai-soft:#f6eed8;
--bad:#b3261e;--bad-soft:#fcebea;--code:#f4f3ef;--hit:#fff1bd;--edge:#8b929c;--band:#b3261e}
@media (prefers-color-scheme:dark){:root{
--bg:#141619;--surface:#1b1e22;--ink:#e6e8eb;--muted:#a0a8b2;--line:#30353b;--soft:#22262b;
--accent:#86a8ff;--accent-soft:#1e2a45;--ok:#86d3a5;--ok-soft:#163021;--ai:#e2c473;--ai-soft:#33290f;
--bad:#ff8f86;--bad-soft:#3a1714;--code:#101215;--hit:#3b3413;--edge:#6d747e;--band:#a3221b}}
*{box-sizing:border-box}
[hidden]{display:none!important}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.75 system-ui,-apple-system,"Hiragino Sans","Hiragino Kaku Gothic ProN","Yu Gothic UI","Meiryo",sans-serif;}
code,pre,.nsub{font-family:ui-monospace,"Cascadia Mono",Consolas,"BIZ UDGothic",Menlo,monospace}
h1,h2,h3,h4{line-height:1.4;margin:0}
.banner{padding:.7rem max(1rem,calc((100vw - 1200px)/2));display:flex;flex-wrap:wrap;gap:.25rem 1rem;align-items:baseline;font-size:.95rem}
.banner-pass{background:var(--surface);border-bottom:1px solid var(--line);color:var(--muted)}
.banner-pass strong{color:var(--ok)}
.banner-fail{background:var(--band);color:#fff}
.banner-fail strong{font-size:1.05rem}
.banner-fail details{flex-basis:100%}
.banner-fail summary{cursor:pointer;text-decoration:underline}
.banner-fail code{background:rgba(255,255,255,.16);color:#fff;padding:0 .3em;border-radius:3px}
.banner-fail ul{margin:.4rem 0 0;padding-left:1.2rem;font-size:.9rem}
.top,main,footer{max-width:1200px;margin:0 auto;padding:0 1rem}
.top{padding-top:1.6rem;padding-bottom:1rem}
.eyebrow{margin:0;color:var(--muted);font-size:.85rem;letter-spacing:.04em}
h1{font-size:1.45rem;font-weight:700;margin:.2rem 0 .3rem;text-wrap:pretty}
.meta{margin:0;color:var(--muted);font-size:.82rem}
.legend{display:flex;flex-wrap:wrap;gap:.3rem .6rem;align-items:center;margin-top:.8rem;font-size:.82rem;color:var(--muted)}
.legend span:not(.tag){margin-right:.8rem}
.tag{display:inline-block;font-size:.72rem;line-height:1.5;font-weight:600;padding:0 .45em;border-radius:4px;white-space:nowrap;vertical-align:.08em}
.tag-ok{color:var(--ok);background:var(--ok-soft)}
.tag-ok::before{content:"✓ "}
.tag-bad{color:var(--bad);background:var(--bad-soft)}
.tag-bad::before{content:"✕ "}
.tag-ai{color:var(--ai);background:var(--ai-soft)}
.tag-muted{color:var(--muted);background:var(--soft)}
.overview{display:grid;grid-template-columns:minmax(0,1.1fr) minmax(0,1fr);gap:1.5rem;align-items:start}
.diagram-col{position:sticky;top:1rem;max-height:calc(100vh - 2rem);overflow:auto}
h2{font-size:1.05rem;font-weight:700;margin-bottom:.2rem}
.hint{margin:0 0 .6rem;color:var(--muted);font-size:.8rem}
.diagram{background:var(--surface);border:1px solid var(--line);border-radius:10px;padding:.5rem;overflow-x:auto}
.graph{display:block;margin:0 auto;max-width:100%;height:auto}
.node{cursor:pointer;outline:none}
.node rect{fill:var(--surface);stroke:var(--line);stroke-width:1.3;transition:fill .15s,stroke .15s}
.node:hover rect{stroke:var(--accent)}
.node:focus-visible rect{stroke:var(--accent);stroke-width:3;stroke-dasharray:5 3}
.nlabel{fill:var(--ink);font-size:14px;font-weight:600}
.nsub{fill:var(--muted);font-size:11.5px}
.edge{cursor:pointer}
.edge-hit{fill:none;stroke:transparent;stroke-width:12;pointer-events:stroke}
.edge-line{fill:none;stroke:var(--edge);stroke-width:1.4;marker-end:url(#arrow)}
.edge-line.rev{marker-end:none;marker-start:url(#arrow)}
.arrowhead{fill:var(--edge)}.arrowhead-on{fill:var(--accent)}
.graph .node,.graph .edge{transition:opacity .15s}
.graph.has-focus .node:not(.on){opacity:.5}
.graph.has-focus .edge:not(.on){opacity:.25}
.node.on rect{fill:var(--accent-soft);stroke:var(--accent);stroke-width:2.2}
.edge.on .edge-line{stroke:var(--accent);stroke-width:2.6;marker-end:url(#arrow-on)}
.edge.on .edge-line.rev{marker-end:none;marker-start:url(#arrow-on)}
.panel{background:var(--surface);border:1px solid var(--line);border-radius:10px;padding:1rem 1.1rem 1.2rem;min-width:0}
.flowbar{border-bottom:1px solid var(--line);padding-bottom:.7rem;margin-bottom:.8rem}
.flowname{margin:0 0 .4rem;font-weight:600}
.flowsel{display:flex;gap:.5rem;align-items:center;margin-bottom:.5rem;font-size:.9rem}
.flowsel select{font:inherit;padding:.2rem .4rem;background:var(--surface);color:var(--ink);border:1px solid var(--line);border-radius:6px;max-width:100%}
.stepper{display:flex;align-items:center;gap:.7rem}
.stepper button,.back,.link{font:inherit;cursor:pointer;color:var(--ink);background:var(--surface);border:1px solid var(--line);border-radius:7px;padding:.3rem .8rem}
.stepper button:hover:not(:disabled),.back:hover,.link:hover{border-color:var(--accent);color:var(--accent)}
.stepper button:disabled{opacity:.4;cursor:default}
button:focus-visible,summary:focus-visible,select:focus-visible{outline:3px solid var(--accent);outline-offset:2px}
#counter{font-variant-numeric:tabular-nums;color:var(--muted);min-width:3.5em;text-align:center}
.progress{height:3px;background:var(--soft);border-radius:2px;margin-top:.6rem;overflow:hidden}
.progress span{display:block;height:100%;background:var(--accent);transition:width .2s}
.back{font-size:.85rem;padding:.15rem .6rem;margin-bottom:.6rem}
.crumb{margin:0;color:var(--muted);font-size:.8rem}
.view h3{font-size:1.15rem;margin:.1rem 0 .5rem}
.nid{font:500 .75rem ui-monospace,Consolas,monospace;color:var(--muted);margin-left:.3rem}
.via{margin:0 0 .5rem;font-size:.88rem;color:var(--muted)}
.ai{margin:.4rem 0 .8rem}
.ai .tag{margin-right:.5rem}
.ai .txt{white-space:pre-wrap}
.facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(12rem,1fr));gap:.4rem 1rem;margin:.2rem 0 .6rem}
h4{font-size:.78rem;color:var(--muted);font-weight:600;margin:.6rem 0 .2rem}
ul.plain{list-style:none;margin:0;padding:0}
ul.plain li{margin:.15rem 0}
.link{font-size:.85rem;padding:.1rem .55rem;text-align:left}
.code{margin:.5rem 0 .9rem;border:1px solid var(--line);border-radius:8px;overflow:hidden;background:var(--code)}
.code figcaption{display:flex;justify-content:space-between;gap:.5rem;align-items:center;padding:.25rem .6rem;font-size:.78rem;border-bottom:1px solid var(--line);background:var(--surface)}
.code .loc{font-family:ui-monospace,Consolas,monospace;color:var(--muted);overflow-wrap:anywhere}
.code.bad{border-color:var(--bad)}
.code pre{margin:0;padding:.45rem 0;overflow-x:auto;font-size:13px;line-height:1.6;tab-size:4}
.row{display:inline-block;min-width:100%;padding-right:.8rem}
.row.hit{background:var(--hit)}
.ln{display:inline-block;width:3.2em;padding-right:.8em;text-align:right;color:var(--muted);user-select:none;opacity:.8}
.row.hit .ln{color:var(--ink);font-weight:700;opacity:1}
.nocode{font-size:.85rem;color:var(--muted);margin:.4rem .6rem}
.claim{font-size:.82rem;padding:.4rem .6rem;border-top:1px dashed var(--bad);color:var(--bad);background:var(--bad-soft)}
.claim ul{margin:.2rem 0 0;padding-left:1.1rem}
.edge-item+.edge-item{border-top:1px solid var(--line);margin-top:.8rem;padding-top:.6rem}
.sym{margin:.2rem 0}
.block{margin-top:2.4rem}
.lead,.muted{color:var(--muted);font-size:.9rem;margin:.1rem 0 .8rem}
.preds{list-style:none;padding:0;margin:0;display:grid;gap:.8rem}
.pred{background:var(--surface);border:1px solid var(--line);border-radius:10px;padding:.8rem 1rem}
.q{margin:0 0 .4rem;font-weight:600}
.qn{color:var(--muted);font-weight:500;font-size:.8rem;margin-right:.6rem}
.pred summary{cursor:pointer;color:var(--accent);font-size:.9rem;width:max-content;max-width:100%}
.answer{margin-top:.5rem;border-top:1px solid var(--line);padding-top:.4rem}
.check{font-size:.85rem;color:var(--muted);margin:.2rem 0 .4rem}
.check .tag{margin-left:.3rem}
.check .hint{margin-left:.5rem;font-size:.78rem}
.unknowns{margin:0;padding-left:1.3rem}
.unknowns li{margin:.25rem 0}
.warnbox{border-left:4px solid var(--ai);background:var(--ai-soft);padding:.5rem .8rem;margin:0}
.facts-dl{display:grid;grid-template-columns:repeat(auto-fit,minmax(15rem,1fr));gap:.5rem 1.2rem;margin:.6rem 0}
.facts-dl div{border-left:3px solid var(--line);padding-left:.7rem}
.facts-dl dt{font-size:.78rem;color:var(--muted)}
.facts-dl dd{margin:0}
#checks h3{font-size:.95rem;margin-top:1rem}
.issues{font-size:.85rem;padding-left:1.2rem;color:var(--muted)}
.issues code,.check code,.sym code,.via code,ul.plain code{background:var(--soft);padding:0 .3em;border-radius:3px;font-size:.88em;overflow-wrap:anywhere}
footer{margin-top:3rem;padding-bottom:2rem;color:var(--muted);font-size:.8rem}
@media (max-width:860px){
.overview{grid-template-columns:minmax(0,1fr)}
.diagram-col{position:static;max-height:none}
h1{font-size:1.25rem}
}
@media (prefers-reduced-motion:reduce){*{transition:none!important}}
@media print{.diagram-col{position:static;max-height:none}.view[hidden]{display:block!important}.stepper,.back{display:none}}
"""

JS = r"""
(function(){
'use strict';
var D = JSON.parse(document.getElementById('map-data').textContent);
function $(s, r){ return (r || document).querySelector(s); }
function $$(s, r){ return Array.prototype.slice.call((r || document).querySelectorAll(s)); }
var graph = $('.graph'), views = $$('#panel .view'), back = $('#back');
var prevB = $('#prev'), nextB = $('#next'), counter = $('#counter'), bar = $('#bar'), sel = $('#flow-select');
var flow = 0, step = 0, mode = D.flows.length ? 'flow' : 'none';

function show(el){ views.forEach(function(v){ v.hidden = (v !== el); }); }
function highlight(nodes, groups){
  if (!graph) return;
  graph.classList.toggle('has-focus', nodes.length + groups.length > 0);
  $$('.node', graph).forEach(function(n){ n.classList.toggle('on', nodes.indexOf(+n.getAttribute('data-node')) >= 0); });
  $$('.edge', graph).forEach(function(e){ e.classList.toggle('on', groups.indexOf(+e.getAttribute('data-group')) >= 0); });
}
function renderFlow(){
  if (!D.flows.length) return;
  mode = 'flow';
  var f = D.flows[flow], s = f.steps[step];
  show($('.step-view[data-flow="' + flow + '"][data-step="' + step + '"]'));
  highlight(s.node === null ? [] : [s.node], s.group === null ? [] : [s.group]);
  counter.textContent = (step + 1) + ' / ' + f.steps.length;
  prevB.disabled = step === 0;
  nextB.disabled = step === f.steps.length - 1;
  bar.style.width = ((step + 1) / f.steps.length * 100).toFixed(1) + '%';
  back.hidden = true;
}
function go(delta){
  if (!D.flows.length) return;
  if (mode !== 'flow') { renderFlow(); return; }
  var n = D.flows[flow].steps.length, t = Math.max(0, Math.min(n - 1, step + delta));
  if (t !== step) { step = t; renderFlow(); }
}
function selectNode(i){
  mode = 'node';
  show($('.node-view[data-node="' + i + '"]'));
  highlight([i], D.nodeGroups[i] || []);
  back.hidden = !D.flows.length;
}
function selectGroup(g){
  mode = 'edge';
  var gr = D.groups[g];
  show($('.edge-view[data-group="' + g + '"]'));
  highlight([gr.u, gr.v], [g]);
  back.hidden = !D.flows.length;
}
$$('.node').forEach(function(n){
  var i = +n.getAttribute('data-node');
  n.addEventListener('click', function(){ selectNode(i); });
  n.addEventListener('keydown', function(ev){
    if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); selectNode(i); }
  });
});
$$('.edge').forEach(function(e){
  e.addEventListener('click', function(){ selectGroup(+e.getAttribute('data-group')); });
});
$$('.link').forEach(function(b){
  b.addEventListener('click', function(){ selectGroup(+b.getAttribute('data-group')); });
});
if (prevB) prevB.addEventListener('click', function(){ go(-1); });
if (nextB) nextB.addEventListener('click', function(){ go(1); });
if (back) back.addEventListener('click', function(){ renderFlow(); });
if (sel) sel.addEventListener('change', function(){ flow = +sel.value; step = 0; renderFlow(); });
document.addEventListener('keydown', function(ev){
  if (ev.altKey || ev.ctrlKey || ev.metaKey) return;
  var t = ev.target, tag = t && t.tagName;
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (t && t.isContentEditable)) return;
  if (ev.key === 'ArrowRight') { ev.preventDefault(); go(1); }
  else if (ev.key === 'ArrowLeft') { ev.preventDefault(); go(-1); }
  else if (ev.key === 'Escape' && mode !== 'flow') { renderFlow(); }
});
if (D.flows.length) renderFlow();
})();
"""


# ---------------------------------------------------------------- 実行
class OutputRefused(Exception):
    """-o が既存のファイルを壊すおそれがある（終了コード 2）。"""


def is_own_output(path: str) -> bool:
    """このツールが以前に書き出した HTML か（先頭が DOCTYPE で、生成の印がある）。"""
    try:
        with open(path, "rb") as fh:
            data = fh.read(64 << 20)
    except OSError:
        return False
    text = data.decode("utf-8", "replace")
    if not text.lstrip("\ufeff").lstrip().lower().startswith("<!doctype html"):
        return False
    return any(m in text for m in OWN_MARKERS)


def check_output_path(out_path: str) -> None:
    """-o が既存のファイル（地図の JSON、--root のコードなど）を壊さないか確かめる。

    書けるのは、まだないファイルか、このツールが以前に作った HTML だけ。"""
    if os.path.isdir(out_path):
        raise OutputRefused(f"-o にフォルダは指定できません：{out_path}")
    if os.path.exists(out_path) and not is_own_output(out_path):
        raise OutputRefused(
            f"-o のファイルはすでにあり、render_map.py が作った HTML ではないため上書きしません：{out_path}。"
            "地図の JSON や --root のコードを壊さないためです。別の名前（例: map.html）を指定してください。")


def render_file(map_path: str, root: str, out_path: str) -> int:
    """HTML を書き出す。戻り値は 0（機械照合で誤りなし）か 1（不合格）。既存のファイルを壊すなら OutputRefused。"""
    check_output_path(out_path)
    cmap, reason = verify_map.load_map(map_path)
    if cmap is None:
        rep = verify_map.failed_load_report(reason)
        cmap = {}
    else:
        rep = verify_map.verify(cmap, root)  # 確認コマンドは実行しない
    page = render_html(cmap, rep, root)
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(page)
    return 0 if rep["mechanical_ok"] else 1


def main(argv=None) -> int:
    verify_map.force_utf8_stdio()
    ap = argparse.ArgumentParser(description="codemap.json を単一の HTML にする（外部通信なし）")
    ap.add_argument("map", help="codemap.json")
    ap.add_argument("--root", required=True, help="対象プロジェクトのフォルダ")
    ap.add_argument("-o", "--output", required=True, help="出力する HTML のパス")
    args = ap.parse_args(argv)
    if not os.path.isdir(args.root):
        print(f"root がフォルダではありません：{args.root}", file=sys.stderr)
        return 2
    if not os.path.isfile(args.map):
        print(f"地図のファイルがありません：{args.map}", file=sys.stderr)
        return 2
    try:
        code = render_file(args.map, args.root, args.output)
    except OutputRefused as e:
        print(f"使い方の誤り：{e}", file=sys.stderr)
        return 2
    if code == 0:
        print(f"HTML を書き出しました：{args.output}（機械照合で誤りなし。説明の意味は未検証）")
    else:
        print(f"HTML を書き出しました：{args.output}（機械照合で不合格。ページ上部に赤い帯で表示しています）")
    return code


if __name__ == "__main__":
    sys.exit(main())
