# AI開発環境の層と改善ループを説明する根拠

[層の図](overview.svg) ／ [改善ループ](improvement.svg) ／ [補足05　層の根拠](basis-layers.svg) ／ [補足06　改善の根拠](basis-loop.svg)

2026-12-18 照合。ISO/IEC は公開概要で適用対象と趣旨を確認した。規格への適合性審査は行っていない。以下の「原典」は要約で、右欄は本取り組みでの解釈・設計。図の階層、矢印、4軸、原因別の戻り先は発表者が構成したもの。

## 本編で話す要点

**図01　約30秒**

> まず、誰がどんな場面で何を達成したいかを決めます。AIをどう管理するかと、今回の成果物に何を求めるかは、別の問いです。例えば、機密映像を外に出さないという条件は守ります。一方、どの編集ソフトを使うかは、指定がなければ選び直せます。そこで、管理原則と案件の要求の両方から実現手段を選ぶ構成にしました。

**図02　約30秒**

> 先ほどの層を、今度は結果からたどります。音声と映像がずれたら動画を直します。一方、用語テストに合格しても仕組みを説明できないなら、実現手段の層に戻り、理解度の測り方を変えます。目的と必須条件が両立しないときは、AIが条件を緩めず、決定者に影響と代案を示します。

## 図01　層を分ける理由

| 図の要素 | 原典と該当箇所 | この環境への適用 |
|---|---|---|
| 根源目的 | [NIST AI RMF 1.0 Core](https://airc.nist.gov/airmf-resources/airmf/5-sec-core/) の Map 1.1、1.3 は、想定用途、利用状況、組織の目標を把握し文書化する。 | 最初に成功を観察できる場面を書く。モデル名や使用中のツールは、採用が明示された場合にだけ固定する。 |
| 管理原則 | [ISO/IEC 42001:2023 公開概要](https://www.iso.org/standard/42001) は、組織がAIの開発・提供・利用を管理し、継続的に改善する仕組みを扱う。[Microsoftの実務ガイド](https://learn.microsoft.com/en-us/agents/adoption-maturity-model/maturity-model-security-governance) は、原則を具体的な期待や手順に展開する例を示す。 | 複数案件で繰り返し使う管理の観点をまとめる。個人用キットが組織向け規格を満たすという主張はしない。 |
| プロジェクト要求 | [ISO/IEC 25010:2023 公開概要](https://www.iso.org/standard/78176.html) はICT製品の品質要求と受入基準を扱う。[ISO/IEC 25019:2023 公開概要](https://www.iso.org/standard/78177.html) は特定の利用状況で生じる品質を扱う。 | 成功条件、必須条件、希望を区別する。3分類は独自。動画の視聴者による説明課題は利用場面を考えるための例で、両規格の動画向け試験項目ではない。 |
| 実現手段 | [OpenAIの開発事例](https://openai.com/index/harness-engineering/) の “Enforcing architecture and taste” では、守る境界を検査し、内部実装に裁量を残した。[Anthropicのスキル解説](https://www.anthropic.com/research/equipping-agents-for-the-real-world-with-agent-skills) の “The anatomy of a skill” は、指示、スクリプト、資料を必要に応じて読み込む構成を示す。 | セキュリティ上の境界を保ち、道具や手順を比較する。スキルには規則、試験、根拠の確認を組み合わせられる。スキルの有無だけで性能を判断しない。 |
| 実行と評価 | [Anthropicのエージェント評価](https://www.anthropic.com/research/demystifying-evals-for-ai-agents) の “The structure of an evaluation” は、実行過程の記録と実行後の環境の状態を区別する。 | AIの完了報告、実行ログ、利用者が達成できたことを分けて確認する。 |

### 4軸はどこから選んだか

[NISTの4機能](https://airc.nist.gov/airmf-resources/airmf/5-sec-core/) は Govern・Map・Measure・Manage。発表では、その各所に現れる管理課題を、AIに作業を任せる人が確認しやすい四つの問いにまとめた。複数の文書が同じ4項目を列挙しているという主張はしない。

| 観点と失敗例 | 原典の対応箇所 | この案件で確認する証拠 |
|---|---|---|
| **セキュリティ**　非公開素材を誤送信した | [AI事業者ガイドライン第1.2版 本編概要 p.23](https://www.meti.go.jp/shingikai/mono_info_service/ai_shakai_jisso/pdf/20260331_2.pdf#page=23) U-4、U-5 は個人情報や機密の不適切な入力を扱う。[OpenAIの実務ガイド](https://openai.com/business/guides-and-resources/a-practical-guide-to-building-ai-agents/) “Tool safeguards” は権限、読み書き、可逆性に応じた制御を紹介する。 | 利用可能な素材、送信先、実効権限、外部通信の有無。文章の禁止だけで防げたとは言わない。 |
| **追跡性**　説明の出所や変更理由が分からない | [OECD AI原則 1.5](https://oecd.ai/en/dashboards/ai-principles/P9) は説明責任のためのデータ、処理、判断の追跡性を挙げる。[NIST Measure 2.1](https://airc.nist.gov/airmf-resources/airmf/5-sec-core/) は試験集合、指標、ツールの文書化を扱う。 | 台詞の出典と版、差分、採用理由、試験条件。必要な参照に絞り、機密資料や会話全文の複製は避ける。 |
| **試験・検証**　再生はできても理解できない | [NIST Measure 2.3、2.5、4.1](https://airc.nist.gov/airmf-resources/airmf/5-sec-core/) は実利用に近い条件、妥当性と信頼性、現場や利用者からの情報を扱う。[NASA Handbook §5.4](https://www.nasa.gov/reference/5-4-product-validation/) は仕様への適合と意図した利用環境での有用性を区別する。 | 同期の測定結果と、初見の人が自分の言葉で説明した内容。視聴試験をしていなければ理解度は未確認。 |
| **人による監督**　AIの合格報告だけで公開した | [NIST Govern 3.2、Map 3.5、Manage 2.4](https://airc.nist.gov/airmf-resources/airmf/5-sec-core/) は役割、監督の手順、停止等の仕組みと責任を扱う。[Microsoftの実務ガイド](https://learn.microsoft.com/en-us/agents/adoption-maturity-model/maturity-model-security-governance) は監督や判断を上位者に移す経路の明確化を示す。 | 誰がAIに何を委任し、誰が止められ、誰が公開を承認したか。技術確認、満足、公開許可、独立した監査を区別する。 |

4軸の選定理由は、作業を任せる前に被害を防げるか、後で理由を追えるか、望んだ結果を得られたか、必要なとき人が介入できるかをそれぞれ問えるため。同じ問題に複数の観点が関係する。採用・人事などでは公平性やプライバシー、身体に影響する用途では安全性を独立した観点として追加する余地がある。[国内ガイドラインの概要 p.23](https://www.meti.go.jp/shingikai/mono_info_service/ai_shakai_jisso/pdf/20260331_2.pdf#page=23) にも U-3 のバイアスへの配慮がある。

## 図02　改善ループをどこまで戻すか

図01の「試験・検証」は管理上の観点、何をどう測るかは「実現手段」、実際に測って結果を記録するのが「実行と評価」。検証を続けながら、手段だけを変えられる。図02右上の判断は、上記の「人による監督」を要求の見直しに適用した例。図06では、特に実現手段の層で評価方法と規則を点検する根拠を扱う。

| 図の判断 | 原典と該当箇所 | 本取り組みでの判断 |
|---|---|---|
| 仕様と利用場面を分ける | NASA Systems Engineering Handbook [§5.3 Verification](https://www.nasa.gov/reference/5-3-product-verification/) と [§5.4 Validation](https://www.nasa.gov/reference/5-4-product-validation/) は、明示された仕様に対する証拠と、意図した使用環境で期待を満たす証拠を区別する。 | 同期の検査と視聴者の説明課題を使う。同じ試験が両方の証拠を提供する場合もある。順番は説明用で、必ず直列に行う決まりではない。 |
| 評価方法まで疑う | [NIST Measure 1.2、2.13](https://airc.nist.gov/airmf-resources/airmf/5-sec-core/) は指標の適切さ、対策の有効性、試験・評価・検証・妥当性確認で使う指標やプロセス自体の有効性を点検する。[Anthropicの評価手順 Step 5](https://www.anthropic.com/research/demystifying-evals-for-ai-agents) は、採点器の不具合や曖昧な課題も失敗原因に含める。 | 用語の暗記で合格できるなら説明課題を加える。基準を緩めて成績をよく見せることを避ける。 |
| 規則・スキルも見直す | [Anthropicの評価手順 Step 5](https://www.anthropic.com/research/demystifying-evals-for-ai-agents) は手順の一律採点で有効な別解を排除する問題を述べる。[OpenAIの開発事例](https://openai.com/index/harness-engineering/) は設計上の境界を機械的に守る例も示す。 | 文字数制限が理由の説明を削っているなら、その制限だけを変えた案を比較する。必須の承認やセキュリティ対策を勝手に外さない。 |
| 再評価・記録 | [OpenAI Evaluation best practices](https://developers.openai.com/api/docs/guides/evaluation-best-practices/) の “Design your eval process” は目的、データ、指標、比較、継続評価を扱う。[NIST Manage 4.2](https://airc.nist.gov/airmf-resources/airmf/5-sec-core/) は測定可能な継続的改善を扱う。 | 評価方法を変えた場合は両案を新しい基準で再評価する。これは今回の比較ルール。旧案を再現できない場合は比較不能と明示する。 |

## 質疑で使う短い回答

**上の層ほど不変なのか。**　上ほど維持を優先するという設計上の目安。目的を変えると成功条件や評価も変わるため、下の手段を試すより影響が広い。目的を決めた人が変更したときは更新する。下位の設定も、例えば外部送信の許可は手軽に変更できない。左の矢印は変更の頻度や権限を一律に決める法則ではない。

**右の矢印が勾配降下法なのか。**　右の矢印は失敗の原因から戻り先を選ぶ。戻った先で、評価結果を使って調整の方向と大きさを決めるところが勾配降下に近い。通常の [勾配降下法](https://developers.google.com/machine-learning/crash-course/linear-regression/gradient-descent) は損失の勾配から更新の方向を求め、[学習率](https://developers.google.com/machine-learning/crash-course/linear-regression/hyperparameters) などが更新量を左右する。例えば台詞の開始時刻を調整でき、映像との時刻差の二乗を損失とすれば、遅れた台詞をどれだけ前へ動かすかを計算できる。どの層に戻るかの判断や、何をもって成功とするかの変更は別の仕事。

**規則の文章にも使えるか。**　[ProTeGi（Pryzant ら、EMNLP 2023）](https://aclanthology.org/2023.emnlp-main.494/) は誤答例から文章で問題点を抽出し、指示文の修正候補を作って比較する。勾配降下の発想を借りた研究例。図02は一般の改善手順で、この手法を導入した実績や収束の保証はない。文字数制限を変えた案と元の案を同じ課題で試すだけなら、比較実験と呼ぶ。

**なぜ4軸で足りるのか。**　今回の対象はAIを使う制作・開発作業。重大な失敗を四つの問いで点検するために選んだ。あらゆるリスクの網羅性は主張しない。

**規則が増えるとAIは必ず弱くなるのか。**　その一般則を裏付ける資料は今回確認していない。不要な手順指定が別解を妨げる場合と、権限や構造の制約が品質を支える場合の両方がある。疑わしい手順を一つ変え、同じ課題で品質、手戻り、時間、費用を比べる。

**人が最後に見るなら、なぜAIに任せるのか。**　反復可能な照合や試験はAIに委任する。人には、許容する影響、価値判断、停止や公開の権限を明示する役割が残る。公開承認を得ても、独立監査を受けたことにはならない。

**効果を何で測るのか。**　旧案と新案で課題、モデル、権限、評価基準をそろえる。目的達成率と必須条件違反を別に数え、作業時間、修正回数、費用も記録する。視聴者の理解を測るなら、同じ人が先に見た動画から学ぶ影響を避けるため、比較可能な別の初見者群を使う。採点例を決め、未使用の例でも確認する。
