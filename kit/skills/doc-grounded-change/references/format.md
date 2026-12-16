# proposal.json の書式
- `DOC` = `{"doc": "文書ID", "page": ページ番号, "text": "そのページにある3語以上の短い語句"}`。1文字ずつ区切った英数字は語に数えない。語や数の途中（48 の中の 8、1.48 の 48）では一致としない。ページは索引の番号（PDFの先頭を1とする）。紙面に印刷された番号とは違うことがある。
- `CODE` = `{"path": "rootからの相対パス", "line": 行番号, "text": "その行の内容"}`。SHA-256は、コードと md/txt の資料では改行をLFに統一した内容、PDFでは元ファイルそのままで計算する。UTF-16（BOMあり）は、文字に直してから改行を統一する。索引を作ると資料の値が得られる。資料の版は表紙や改訂履歴の表記を写し、見つからなければ `null` にする。

| 項目 | 中身 |
|---|---|
| `schema` | `1` |
| `request` | 依頼文 |
| `target` | `device`、`revision`、`board`。不明なら `null`（空文字も不明として扱う） |
| `generated` | `by`、`at` |
| `documents[]` | `id`、`title`、`version`、`path`、`sha256` |
| `files` | コードのパスとSHA-256 |
| `requirements[]` | `id`、`text`、`origin`（`user` / `doc` / `inferred`）。推測した要求は必ず `inferred` |
| `facts[]` | `id`、`text`、`cites`（DOCの配列）、`kind`（`text` / `table` / `figure`）、`image_checked` |
| `settings[]` | `id`、`category`、`item`、`value`、`why`、`facts`、`status`、`code`（CODE または `null`）、`change` |
| `changes[]` | `id`、`file`、`summary`、`diff`（unified diff）、`requirements`、`facts` |
| `verification[]` | `id`、`what`、`how`、`pass`、`where`（`build` / `simulation` / `hardware`）、`covers`、`result`（`未実施` / `合格` / `不合格`）、`evidence` |
| `risks[]` | `text`、`if_wrong` |
| `unknowns[]` | 文字列。`unknown` の設定は、そのIDをここか `human_gate` に書く |
| `human_gate[]` | `question`、`why`、`look_at`（factのID）、`ai_view`（任意。開くまで隠される） |
