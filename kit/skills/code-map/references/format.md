# codemap.json の書式
```json
{
 "schema": 1,
 "project": "名前",
 "question": "この地図が答える問い",
 "generated": {"by": "製品/モデル", "at": "2026-12-16T12:00:00Z"},
 "files": {"src/cli.py": "SHA-256", "src/parser.py": "SHA-256"},
 "excluded": [{"pattern": "tests/**", "why": "この問いに関係しない"}],
 "nodes": [
  {"id": "cli", "name": "入口", "role": "入力を受け取り、解析に渡す", "files": ["src/cli.py"],
   "evidence": [{"path": "src/cli.py", "line": 8, "text": "def main():"}]}
 ],
 "edges": [
  {"from": "cli", "to": "parser", "symbol": "parse", "why": "入力文字列を構造に変えるため",
   "use": {"path": "src/cli.py", "line": 10, "text": "tree = parse(line)"},
   "def": {"path": "src/parser.py", "line": 3, "text": "def parse(s):"}}
 ],
 "flows": [
  {"id": "main", "title": "1行が計算されるまで",
   "steps": [{"node": "cli", "what": "文字列を受け取る", "evidence": [{"path": "src/cli.py", "line": 9, "text": "line = input()"}]}]}
 ],
 "predictions": [
  {"question": "空の入力ではどうなる?", "answer": "何も表示しない",
   "check": {"cmd": ["python", "-c", "..."], "expect": "標準出力に含まれる文字列"},
   "evidence": [{"path": "src/cli.py", "line": 11, "text": "if not line: return"}]}
 ],
 "unknowns": ["確かめられなかったこと"]
}
```
- パスは `--root` からの相対で、区切りは `/`。
- `files` には根拠に使ったファイルをすべて入れる。SHA-256は改行をLFに統一した内容で計算する。
- `text` はその行の全文（前後の空白は無視）。空行や記号だけの行は使えない。
- edge の `symbol` は、`use` と `def` の両方の行に単語として現れること。記号だけの語と、そのファイルの言語の予約語（`def` など）は使えない。`use` と `def` は別の行にする。矢印は「使う側 → 使われる側」。
- 関数を値として渡す、`__call__` やイベント経由など、名前では結べない呼び出しは `"dynamic": true` を付け、`symbol` は省くか、呼び出しを表す短い説明にする。行の一致だけが照合され、「つながりは未照合」と表示される。照合を通すために、たまたま両方の行にある語を `symbol` にしない。
- flow の隣り合う段は、同じ node か、edge でつながった node にする（向きは問わない）。
- `check` は省略できる。省略した予想は「未実行」と表示される。
