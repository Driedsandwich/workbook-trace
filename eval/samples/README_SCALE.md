# 大規模ブックでの依存関係検証

[large_plan.xlsx](large_plan.xlsx) は、架空の業務ソフト事業の36か月計画です。14シート、空でないセル8,094個、数式7,357本を収録しています。設計、前回の解析器、Relate で、参照線24,088本がすべて一致しました。[照合結果](verification_large.json)

前回のクエリは20問中19問で gold と完全一致しました。E02 は5辺の最短経路が複数ある問いで、Relate が返した経路も設計上の全辺・両端・長さを満たしたため、正答は **20問中20問** です。[問題と gold](questions_large.json) · [Relate の回答と採点](relate_results_large.json)

## ブックの構成

| シート | 内容 | 数式 |
| --- | --- | ---: |
| Assumptions | 数値入力38個。USD・CAD・GBP・EUR・JPYの換算、開始時の販売数、品目別単価、成長・四半期要因、費用率・引当率など。ブック全体で使う名前付き範囲9個。 | 0 |
| 地域11シート | 2027年1月から2029年12月までの36か月。12品目の売上を現地通貨で予測し、前月の売上と成長・需要係数を翌月へ引き継ぐ。現地通貨からUSDへ換算し、運営費と貢献利益を求める。 | 7,126 |
| Consolidation | 月次の共通需要係数・共通費、地域の売上・運営費の集約、引当額と営業利益。地域シートもこのシートから共通需要係数・共通費を参照する。 | 216 |
| Summary | 3年分の売上、運営費、引当額、営業利益、営業利益率。最後の年次営業利益は `Summary!D5`。 | 15 |

[make_large.py](make_large.py) は乱数シード `2331124` で地域の開始時販売数を決めます。生成先を変えてもう一度実行し、XLSXと生成した4つのJSONがバイト単位で一致することを確認しました。

### 仕込んだ誤り

| 種類 | セルと内容 |
| --- | --- |
| 左右と異なる参照 | `Germany!H16`、`Japan!P16` が為替換算係数の代わりに運営費率を参照する。 |
| 数式内の数値リテラル | `Canada!J19` の `1.08`、`Netherlands!AC19` の `1.04` で貢献利益に倍率を掛ける。 |
| 未使用の入力 | `Assumptions!B38` の旧代理店リベートと `Assumptions!B39` の旧広告予算。 |
| 前提値の貼り付け | `UnitedKingdom!X17`、`UnitedStates!L17` に `Assumptions!B35` と同じ `0.61` を置く。 |

E08 の答えは `true` です。ドイツの誤った換算式は同月の為替セルへの直参照を失っていますが、現地通貨の品目売上を初月から引き継ぐ経路をたどると、EURの前提に届きます。E20 の最終KPIの上流にある前提値は36個です。[問題と gold](questions_large.json)

## 参照線とスナップショット

`design_refs.json` は「式のセル → 直接参照するセルの配列」です。生成時に式ごとの参照先を明示し、範囲を構成する個々のセルと名前付き範囲の参照先まで記録しました。上流・下流・最短経路・循環の gold はそのJSONからPythonで求め、監査と見出しの gold には生成時の設計と入力の利用状況を用いました。[設計参照](design_refs.json) · [生成コード](make_large.py)

| 計測項目 | 結果 |
| --- | ---: |
| 設計／解析／Relate の参照線 | 各24,088本 |
| 設計に対して解析の余分／欠落の参照線 | 0本／0本 |
| 参照先が多い式／少ない式／同数で参照先が異なる式 | 0本／0本／0本 |
| 同一の式内で入れ替わった参照先の組 | 0組 |
| 解析上の未解決式 | 0本 |
| Relate を閉じて再度開いた後 | 8,117ノード、37,805関係 |
| 値だけの写し | 230,443字 |
| 値と式の写し | 918,139字 |

参照線は `式セル → 参照先セル` の組を一意に数えました。Relate の関係総数にはシートへの所属と名前付き範囲の関係も含まれます。字数はインデントと末尾の改行を含めたUTF-8のJSONを読み込み、文字列の長さを数えた値です。[解析出力](parsed_large.json) · [グラフ](large_plan.rl) · [構築結果](build_results_large.json) · [照合結果](verification_large.json)

両方の写しに8,094個のセルを収録しています。値だけの写しは「シート → セル → 値」、値と式の写しは `cell`・`value`・`formula` を持つ配列で、数式のないセルの `formula` は `null` です。Pythonで計算した値はXLSXの数式キャッシュにも格納し、全7,357式について、保存した式をPythonで評価した値とキャッシュが一致することを確認しました。Excelアプリ自体での再計算は未確認です。[値の写し](values_large.json) · [値と式の写し](formulas_large.json)

## Relate での採点と計測

E02 の gold はオーストリアの2029年2月を経由し、今回の Relate の回答はスペインの2029年1月を経由しました。どちらも `Summary!D5` から `Assumptions!B5` へ5辺で届きます。残り19問の回答は gold と完全一致し、4種の誤りは各2件とも検出されました。[全回答](relate_results_large.json)

| 前回のクエリを使った計測 | 到達セル数 | 中央値 | 最小～最大 |
| --- | ---: | ---: | ---: |
| `Summary!D5` から上流すべて | 5,663 | 582.5 ms | 581.5～587.8 ms |
| `Assumptions!B5` から下流すべて | 4,443 | 585.4 ms | 579.2～593.6 ms |

検証環境は Linux x86-64、Python 3.14.4、PyPI の `relate-db` 1.2.0 です。1つの読み取り専用接続を開いた状態で、各方向を1回ウォームアップしてから5回ずつ順に測定しました。起点検索、最短経路付きの全結果の取得、Pythonオブジェクトへの変換を含みます。DBを開く時間とJSONへの書き出しは計測区間の外です。[計測コード](evaluate_large.py) · [試行ごとの値](relate_results_large.json)

## 再生成

このフォルダで実行します。前回の [parse_workbook.py](parse_workbook.py)、[build_graph.py](build_graph.py)、[queries.py](queries.py) をそのまま同梱しています。

```bash
python3 -m pip install --target .deps/python -r requirements.txt
export PYTHONPATH="$PWD/.deps/python"
python3 make_large.py
python3 parse_workbook.py large_plan.xlsx --output parsed_large.json
python3 build_graph.py large_plan.xlsx --db large_plan.rl --replace --report build_results_large.json
python3 verify_large.py
python3 evaluate_large.py
```

[依存パッケージ](requirements.txt) · [照合コード](verify_large.py)
