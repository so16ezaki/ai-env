# ai-env：信じすぎず、使い切るためのAI作業環境

AIの出力は、確かめるまで「主張」として扱う。確かめる手段を先に渡し、その範囲ではAIに最後まで任せる。
この方針を、別のPCのエージェントが読んで再現できるように書いたMarkdownと、少量の検査スクリプトです。

**v0.2**　[主な更新](docs/CHANGES.md) ｜ [目的と要求の書式](kit/templates/requirements.md) ｜ [作業の再開](kit/INSTALL.md#再開する)

[AI開発環境の層](kit/guide/overview.svg) ｜ [改善ループ](kit/guide/improvement.svg) ｜ [図の読み方](kit/guide/README.md) ｜ [原典と適用範囲](kit/guide/references.md)

成功を判断できる利用場面と必須条件を確認し、道具や手順は見直せるようにします。試験を通っても目的に届かないときは、[目的と結果の照合](kit/skills/outcome-review/SKILL.md) で見落とした場面を探します。

**先に知っておくこと**
- 従来のモデル試行はWindows上の架空の環境で行いました。v0.2 の自動検査と、実際の業務環境や複数製品での運用評価は別です。
- 規則の根拠の判定は、すべてAIによるものです。人が確かめたものは0件です。
- 使い続けて判断力が保たれるか、仕事が速くなるかは、測っていません。

## 使い方
AIエージェントに、次のように頼みます（`<このフォルダ>` は実際のパスに置き換える）。

- **新しく入れる・今の環境を変換する:** 「`<このフォルダ>/kit/INSTALL.md` に従って、このプロジェクトに導入して」
  既存のファイルは消さず、動かしません。計画を見せ、承認を得てから適用します（矛盾する規則は、あなたが選んだ場合だけ書き換えます）。
- **コードを理解する:** 導入後に「このプロジェクトのコード地図を作って」
- **巨大な資料をもとに実装・改良する:** 導入後に「この資料とコードを見て、ここに◯◯を実装する案を作って」
- **根拠を調べる:** 「規則6の根拠は？」、または下の検査を実行

## 人の判断力を失わないために
AIに任せるほど、AIの誤りを見抜く力は育ちにくくなります（自動化の皮肉）。このキットは4か所で対策します。
1. **導入時に1問だけ聞きます。** 「AIが誤ったとき、自分で見抜きたい分野はどれですか」
2. **その分野では、答えの前に予想を1問聞きます。** 決めるまでは、故障原因の切り分けと影響の大きい設計判断だけが対象です。「急ぎ」と言えばすぐ答えます。
3. **確認係にしません。** 機械で調べられることはAIが調べ、人には判断が要る1〜3点だけを渡します。実装案とコード地図の画面も、AIの見解を見る前に予想を書けます。
4. **AIなしの短い練習と振り返り**を、頼めば手伝います。

それ以外の分野は、最後まで自動で進めます。

## 中身
| 場所 | 内容 |
|---|---|
| [kit/INSTALL.md](kit/INSTALL.md) | 再現・変換の手順 |
| [kit/AGENTS.template.md](kit/AGENTS.template.md) | 導入先に置く作業規則 |
| [kit/PLACEMENT.md](kit/PLACEMENT.md) | フォルダの中の作り方と名前の付け方 |
| [kit/principles/management.md](kit/principles/management.md) | 管理の4観点と、人の決定・許可の区別 |
| [kit/rules/improvement.md](kit/rules/improvement.md) | 試験と目的がずれたときの比較と再試験 |
| [kit/prompts/handoff.md](kit/prompts/handoff.md) | 別の担当やモデルへの引き継ぎ |
| [tools/resume.py](tools/resume.py) | 指定した顧客の成果物と作業メモを表示する |
| [kit/skills/code-map](kit/skills/code-map/SKILL.md) | コードを操作できる地図にし、自己監査する |
| [kit/skills/doc-grounded-change](kit/skills/doc-grounded-change/SKILL.md) | 資料とコードから、根拠をページ（改ページの残らない資料では行）までたどれる実装案を作る |
| [kit/skills/keep-judgement](kit/skills/keep-judgement/SKILL.md) | 効率化しながら、人の判断力を保つ |
| [kit/skills/evidence-audit](kit/skills/evidence-audit/SKILL.md) | 結論を根拠・限界・判定とともに残す |
| [evidence/](evidence/) | 規則の根拠と、AIによる判定 |
| [docs/examples/](docs/examples/) | 見本。`map.html` と `proposal.html` をブラウザで開く |
| [docs/TRIAL.md](docs/TRIAL.md) | 試行の結果と、分かっていないこと |

## 検査
**プレーンなPython（3.10以上）とターミナルだけで動きます。** 既定の手順では、サーバーを起動せず、外部と通信するスクリプトも使いません。
ただし `verify_map.py --run-checks` は、`codemap.json` に書かれた確認コマンドを実行します。他人から受け取った地図では、中身を読むまで付けないでください。

PDFを直接扱うときだけ、`pdftotext`、`pypdf`、`pdfminer.six` のどれかが必要です。なければテキスト保存した資料を使えますが、改ページ記号が残っていないと、根拠を追えるのは**ページではなく行まで**になります。
```
python tools/check_evidence.py            # 台帳の整合
python tools/check_evidence.py --online   # 出典の原文との照合（外部と通信する唯一の機能）
```
通信する処理は `tools/fetch_sources.py` だけにあり、導入時には複製しません。
ただし、**AI製品そのもの（CopilotやClaude Codeなど）は、入力や読んだファイルを外部のサービスへ送ります。** このキットでは防げないので、会社の規則に従ってください。

`--online` の「不明」は、確認できなかったという意味で、合格ではありません。

## 保証しないこと
- 検査が示すのは「引用した語句が原典にある」「引用した行がコードにある」ことです。**説明の意味が正しいこと**までは証明しません。
- AIの判定は人の判定とは別に記録しますが、同じPC上での意図的な偽造は防げません。
- 規則は文章なので強制力はありません。守らせたいものは権限設定で守ってください。

## ライセンス
ライセンスは付けていません。著作権は作者にあり、複製・改変・再配布の許可は与えていません。
見本（`docs/examples/`）には、Python標準ライブラリ `unittest` のコードの一部と、Raspberry Pi Ltd の RP2040 Datasheet（CC BY-ND）からの短い引用が含まれます。それぞれの権利は元の権利者にあり、元のライセンスに従います。
