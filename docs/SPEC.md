# 仕様 v0.2

## 目的（外れるものは作らない）
1. **環境キット**: AIを信じすぎず、性能は引き出す個人・汎用の作業環境を、他PCのエージェントが md を読むだけで再現・変換できる。各規則は信用できる出典までたどれる。
2. **コード理解スキル**: 複雑なコードを人が直観的に理解できる。成果物の正しさをAIが自己監査でき、監査できない範囲も明示する。

3. **資料連携スキル**: 巨大な技術資料と参照コードから、実装案・論拠・落としてはならない設定項目をまとめる。すべて人が該当ページと行まで追跡でき、AIが自己監査できる。

1が本丸で、2と3は付随する。全体を通じ、**効率化と引き換えに人の判断力を失わせない**ことを要件とする。人が分野を決めていなくても、故障原因の切り分けと影響の大きい設計判断では、最低限の対策が働くこと。

## 配置
```
AGENTS.md                 このリポジトリで働くエージェントへの規則
README.md                 人向けの入口
kit/INSTALL.md            再現・変換の手順（エージェントが実行）
kit/AGENTS.template.md    導入先に置く規則（常に読まれるので短く保つ）
kit/PLACEMENT.md          置き場所の細則（物を作る前に読む）
kit/principles/           管理の観点
kit/guide/                層と改善ループの図、原典との対応、説明用の仮想例
kit/rules/                試験と目的がずれたときの改善手順
kit/templates/            案件の要求、比較評価、索引の書式
kit/prompts/              引き継ぎと再開の依頼例
kit/skills/<name>/        Agent Skills 形式のスキル
evidence/claims/C-NNN.md  主張（1ファイル1件）
evidence/reviews/*.json   判定
tools/check_evidence.py   台帳の検査（通信しない）
tools/resume.py           顧客を指定して再開の入口をたどる（読み取り専用）
tools/fetch_sources.py    出典の取得。通信する唯一のファイル。既定では導入しない
docs/                     仕様、試行結果、見本（examples/）
```
導入先のフォルダ構成は `kit/AGENTS.template.md` の「置き場所」の表、中の作り方は `kit/PLACEMENT.md`。`.ai-env/` はキット本体を置く場所で、更新時は配布物と追加物を区別する。利用者の記録は次に置き、更新時に触らない。
```
records/human/            人の決定、分野区分
records/<顧客>/           確かめた結論（evidence/）、資料リンク表、案件の要求・評価・決定と索引
records/_common/          特定の顧客の情報を含まない結論と資料リンク表
```
**前提はプレーンなPython（3.10以上）とターミナルだけ。** サーバーを起動しない。外部通信は `tools/fetch_sources.py` だけに置き、既定では導入しない。追加の道具は「あれば使う」に留め、ないときの手段を必ず用意する。Windows / macOS / Linux。入出力は常に UTF-8。

## 目的に対する評価

[管理の4観点](../kit/principles/management.md) は複数の要求に共通する。案件の必須条件と希望は個別に確認する。手段には規則、試験、スキルが含まれ、一つの手段で複数の観点を支えてよい。[改善手順](../kit/rules/improvement.md) は失敗や目的とのずれがあるときに参照する。既存の根拠台帳と人の判定は書き換えない。[変更点](CHANGES.md) も参照。

## A. 主張ファイル（OKF v0.3 準拠）
frontmatter は `key: value` を1行ずつ書き、値は「JSON」または「引用符なしの文字列」に限る。JSONはYAMLとしても有効なので、OKFとして読め、標準ライブラリでも解析できる。
```
---
type: Claim
title: 外部の手がかりなしの自己修正は当てにならない
status: draft
generated: {"by": "claude-code/claude-fable-5-2", "at": "2026-12-16T12:00:00Z"}
stale_after: 2027-06-30T00:00:00Z
sources: [{"id": "huang2023", "resource": "https://arxiv.org/abs/2310.01798", "title": "...", "x-audit-kind": "research", "x-audit-locator": "Abstract", "x-audit-anchors": ["原文にある短い語句"]}]
x-audit-impact: high
---
## 主張
## 論拠
## 反証・限界
```
`x-audit-kind`: standard / vendor / research / experiment。

判定 `evidence/reviews/C-001--<任意>.json`:
`{"claim":"C-001","claim_sha256":"...","by":"human:<id>" または "agent:<model>","at":"...","verdict":"accept|reject|revise","checked":["原典を読んだ 等"],"note":"..."}`
`claim_sha256` は、主張ファイルを UTF-8 で読み、BOM除去・改行をLFに統一した全文の SHA-256。

### tools/check_evidence.py
- 既定（オフライン）: frontmatter と必須項目、3見出しの存在と非空、sources が1件以上、日時の形式、期限切れ、判定の形式、判定ハッシュの一致。`kit/**/*.md` と `AGENTS.md` の `[C-NNN]` 参照先が存在するか（`[C-001, C-002]` や桁の足りない番号も確かめる）、判定ファイル名の番号と中身が一致するか、どこからも参照されない主張（警告）。
- `--online`（`tools/fetch_sources.py` がある場合だけ）: 各 resource を取得し、HTMLタグ除去・エンティティ復号・空白正規化・大文字小文字無視で anchors の存在を確認。取得失敗は「不明」で、合格に数えない。PDFは「不明」。
- `--hash C-001`: ハッシュを表示。
- 主張ごとの状態を表示: rejected / human-reviewed / agent-reviewed / unreviewed。ハッシュが一致しない判定は `outdated` とし、状態に数えない。agent の判定を human と表示しない。同じ主張に有効な判定が複数あれば reject と revise を優先する。
- 終了コード: 0 合格 / 1 誤りあり / 2 使い方の誤り。`--online` で不明が残れば 3。`--json` で機械可読出力。

## B. コード地図 `codemap.json`
```
{"schema":1,"project":"名前","question":"この地図が答える問い",
 "generated":{"by":"...","at":"..."},
 "files":{"src/a.py":"sha256"},
 "excluded":[{"pattern":"tests/**","why":"..."}],
 "nodes":[{"id":"parser","name":"...","role":"平易な一文","files":["src/a.py"],"evidence":[CITE]}],
 "edges":[{"from":"cli","to":"parser","symbol":"parse","why":"...","use":CITE,"def":CITE}],
 "flows":[{"id":"main","title":"...","steps":[{"node":"cli","what":"...","evidence":[CITE]}]}],
 "predictions":[{"question":"入力がXなら?","answer":"...","check":{"cmd":["python","..."],"expect":"標準出力に含まれる文字列"},"evidence":[CITE]}],
 "unknowns":["確かめられなかったこと"]}
CITE = {"path":"src/a.py","line":12,"text":"その行の内容（前後の空白は無視）"}
```
### scripts/verify_map.py <codemap.json> --root <project>
判定する事実だけを扱い、「説明が意味的に正しい」とは決して表示しない。
- パスは root の外に出てはならない。files のハッシュ（改行をLFに統一）が一致。CITE の行と text が一致。空行や記号だけの行は根拠として不可。
- ID の重複なし、参照先あり。node の evidence は自分の files 内。edge は use が from の files、def が to の files にあり、symbol が両方の行に単語として現れる。記号だけの語と予約語は不可。use と def は別の行。
- flow の連続する段は、同じ node か、どちらか向きの edge がある。なければ誤り。
- unknowns は必須。空なら警告。
- 網羅率: root のソースファイルのうち、nodes にも excluded にもないものを一覧表示（警告）。`--min-coverage` 指定時は未達なら誤り。
- `--run-checks` のときだけ predictions の cmd を、shell を使わず root を作業フォルダにして時間制限付きで実行。未指定なら「未実行」と表示。
- 終了コード 0/1/2、`--json`。

### scripts/mutate_map.py <codemap.json> --root <project> [--seed N]
正しい地図に誤りを1つずつ入れ、verify_map が見つけるかを種類別に測る。機械で見つかるはずの種類: 行ずれ、text改変、存在しないファイル、ハッシュ改変、edge先の入れ替え、symbol改変、flow段の入れ替え、node削除。**見つけられないはずの種類**（role や why を別の説明に入れ替える）も必ず試し、「検出不可：独立レビューが必要」と示す。元の地図が不合格なら実行しない。

### scripts/render_map.py <codemap.json> --root <project> -o map.html
外部通信なしの単一HTML。verify を内部で実行し、不合格なら赤い帯で明示する。画面の流れ: 問いと全体図 → 代表的な処理を1段ずつ進める → 該当コードをその場で表示 → 先に予想してから答えを見る → 分かっていないこと。説明文には「AIの説明・意味は未検証」、コード引用には「照合済み」と区別して表示。キーボード操作、明暗両対応、狭い画面対応。地図の文字列はすべてエスケープし、`</script>` を含むコードでも壊れないこと。

## C. 資料連携 `kit/skills/doc-grounded-change/`
依頼（例:「ここにADCの連続取得を実装したい」）に対し、資料と参照コードを読んで `proposal.json` を作り、人が読む `proposal.html` に変換する。コードは**提案**までで、適用は人の承認後。

### scripts/index_docs.py
- `build <pdf|md|txt>... -o <索引フォルダ>`: ページ単位の本文、見出し（PDFのしおりがあれば使う）、元ファイルのSHA-256を保存。PDFは `pdftotext -layout`（しおりは標準ライブラリの範囲で無理なら省略）。`pdftotext` がなければ `pypdf`、`pdfminer.six` の順に使い、どれもなければ明確に失敗。md/txt は60行を1ページとみなし、そう明記する。文字がほとんど取れないページは `low_text` として報告し、黙って落とさない。
- `search <索引> "語句" [--doc ID] [--limit N]`: 複数語のAND、レジスタ名の `_` や大文字小文字の揺れに対応。文書ID、ページ、前後の文を返す。0件なら「見つからない＝存在しない、ではない」と表示。
- `page <索引> <文書ID> <ページ>`: 全文表示。`--image out.png` は `pdftoppm` があるときだけ。表・ビット配置・図は文字抽出で崩れるので、画像での確認を促す。
- 索引には資料の本文が入るため、既定で公開対象のフォルダに作らない。`-o` は必須で、作った場所に `.gitignore`（内容 `*`）を置く。

### proposal.json
```
{"schema":1,"request":"依頼文","target":{"device":"型番","revision":"シリコン版 または null","board":"... または null"},
 "generated":{"by":"...","at":"..."},
 "documents":[{"id":"ds","title":"...","version":"資料の版","path":"元ファイルの場所","sha256":"..."}],
 "files":{"src/adc.c":"sha256"},
 "requirements":[{"id":"R1","text":"...","origin":"user|doc|inferred"}],
 "facts":[{"id":"F1","text":"資料から分かること","cites":[DOC],"kind":"text|table|figure","image_checked":true}],
 "settings":[{"id":"S1","category":"clock","item":"ADCクロックの供給","value":"48 MHz","why":"...",
     "facts":["F1"],"status":"add|exists|not_applicable|unknown","code":CITE または null,"change":"C1 または null"}],
 "changes":[{"id":"C1","file":"src/adc.c","summary":"...","diff":"unified diff","requirements":["R1"],"facts":["F1"]}],
 "verification":[{"id":"V1","what":"...","how":"...","pass":"合格条件","where":"build|simulation|hardware","covers":["R1","S1"],"result":"未実施|合格|不合格","evidence":"出力やログ または null"}],
 "risks":[{"text":"...","if_wrong":"何が起きるか"}],
 "unknowns":["..."],
 "human_gate":[{"question":"人が自分で判断すべき点","why":"...","look_at":["F1"]}]}
DOC = {"doc":"ds","page":571,"text":"そのページにある短い語句"}
```
settings の category は次の全てについて1件以上必要。当てはまらないなら `not_applicable` と理由を書く（黙って抜かない）:
`clock` `reset` `pin` `register_protection` `init_order` `timing` `interrupt` `dma` `memory_cache` `power_mode` `electrical` `safety_watchdog` `concurrency` `errata` `device_variant`

### scripts/verify_proposal.py <proposal.json> --index <索引> --root <コード>
- 資料: 元ファイルと索引のハッシュが記録と一致、DOC の語句が**そのページ**にある（空白・引用符・大文字小文字・行末ハイフンの違いは無視）。1〜2語の短すぎる語句は誤り。語や数の途中では一致としない。索引の本文は元ファイルから作り直して比べ、できなければ「未照合」とする。
- kind が table/figure で image_checked が真でない事実は「文字抽出だけで確認」と警告。
- settings: category の網羅、`add` は change と facts が必須、`exists` は実在する CITE が必須、`not_applicable` は why が必須、`unknown` は unknowns か human_gate に項目IDが現れること。値に数値があるのに、引用した事実の文・語句のどこにもその数値がなければ警告（計算で求めた値なら why に式を書く）。
- changes: diff が実際に適用できるか（`git apply --check` 相当。作業コピーは変更せず一時フォルダで行う）。根拠のない変更（facts も requirements もない）は誤り。diff 内の追加行に現れる16進数・大きな数値が、facts、settings、元コードのどこにも現れなければ「出所不明の数値」として警告。
- target.revision が null なら errata は確定できないので、errata を `not_applicable` にできない。
- 全ての requirement と `add` の setting が verification で覆われているか。「合格」なのに evidence がなければ誤り。
- 出力は「照合済み」「未照合」「人の判断が必要」を分ける。提案が正しい・安全だとは表示しない。終了コード 0/1/2、`--json`。

### scripts/mutate_proposal.py
code-map と同じ考え方で誤りを1件ずつ入れて検出率を種類別に測る: ページずれ、語句改変、category 削除、設定項目の根拠削除、存在しないコード行、diff 破損、出所不明の数値、合格の証拠削除、資料ハッシュ改変。機械で検出できない種類（why を逆の意味にする、資料にある別の正しい数値へ差し替える）も必ず試し、「検出不可」と表示。

### scripts/render_proposal.py -o proposal.html
外部通信なしの単一HTML。順序: ①依頼と対象（型番・版・資料の版） ②**人が判断すること**（答える前に、自分の予想を書ける欄。AIの見解は開くまで隠す） ③落としてはならない設定の一覧（状態で絞り込み、根拠ページとコード行へ飛べる） ④コード差分と論拠 ⑤検証の計画と結果 ⑥リスクと不明点。各事実に「文書名・版・ページ・語句」を示す。予想の記入内容はページ内だけで保持し、「Markdownで書き出す」で保存できる。見た目の原則は code-map の render と同じ。
human_gate には、AIの見解を入れる任意項目 `ai_view` を持てる。
