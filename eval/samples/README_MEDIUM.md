# 中規模ブックでの依存関係検証

米国・カナダ・ドイツの2027年1月から2028年12月までの事業計画です。6シートに空でないセル1,676個と数式1,448本があります。設計・解析・Relate の参照線は4,538本すべて一致しました。[ブック](medium_plan.xlsx) · [照合結果](verification_medium.json)

## ブックの構成

| シート | 内容 | 空でないセル | 数式 |
| --- | --- | ---: | ---: |
| Assumptions | 為替、開始時販売数、品目別単価、需要係数、費用率などの入力28個と、名前付き範囲7個 | 58 | 0 |
| UnitedStates | 米国の12品目の月次売上、為替換算、運営費、貢献利益 | 475 | 431 |
| Canada | カナダの月次計画 | 475 | 431 |
| Germany | ドイツの月次計画 | 475 | 432 |
| Consolidation | 月ごとの共通需要係数・共通費、3地域の売上・運営費、引当額、営業利益 | 175 | 144 |
| Summary | 2年分の売上、運営費、引当額、営業利益、営業利益率 | 18 | 10 |
| **合計** | | **1,676** | **1,448** |

大きい版のユーロ為替を使う問いを維持するためにドイツを含めました。為替入力は3地域で使う USD・CAD・EUR を収録しています。2028年の最終年次営業利益は `Summary!C5` です。[生成コード](make_large.py)

### 仕込んだ誤り

| 種類 | セルと内容 |
| --- | --- |
| 左右と異なる参照 | `Germany!H16`、`UnitedStates!P16` で為替換算係数の代わりに同月の運営費率を参照 |
| 数式内の数値リテラル | `Canada!J19` に `1.08`、`Germany!X19` に `1.04` を貢献利益の倍率として記入 |
| 未使用の入力 | `Assumptions!B28` の旧代理店リベート、`Assumptions!B29` の旧広告予算 |
| 前提値の貼り付け | `Canada!X17`、`UnitedStates!L17` に `Assumptions!B25` と同じ `0.61` を記入 |

## 参照線とスナップショット

参照線は「式セル → 直接参照先セル」の組を一意に数えました。範囲は構成セルに展開し、名前付き範囲はその参照先セルに解決しています。[設計参照](design_refs_medium.json) · [解析出力](parsed_medium.json) · [Relate グラフ](medium_plan.rl)

| 計測項目 | 結果 |
| --- | ---: |
| 設計／解析／Relate の参照線 | 各4,538本 |
| 設計に対する解析の余分／欠落 | 0本／0本 |
| 同じ参照数で参照先が異なる式 | 0本 |
| 解析の未解決式 | 0本 |
| Relate を閉じて再び開いた後 | 1,689ノード、7,275関係 |
| 値だけの写し | 46,941字 |
| 式と値の写し | 185,967字 |

Relate の関係総数にはシートへの所属と名前付き範囲の関係も含まれます。字数は UTF-8 の JSON を読み込んだ文字列の長さで、インデントと末尾の改行を含みます。両方の写しに1,676セルを収録し、XLSX のセル・数式・保存値と照合しました。数式1,448本すべてにキャッシュ値があります。Excel アプリでの再計算は未確認です。[構築結果](build_results_medium.json) · [値だけ](values_medium.json) · [式と値](formulas_medium.json) · [照合コード](verify_medium.py)

## 20問の gold と Relate 採点

大きい版の E01〜E20 に対応し、各問に英語の `prompt`、`id`、`type`、`gold` を収録しています。gold は設計の参照線を Python でたどり、監査と見出しには生成時の設計と入力の利用状況を使って計算しました。E01・E09・E10・E20 は12件を超える一覧を件数に変更しました。E09 の起点は大きい版と同じ最終年8月の `Canada!U7` です。[問題と gold](questions_medium.json)

| ID | 数える対象 | gold |
| --- | --- | ---: |
| E01 | `Germany!H19` の上流セル | 115 |
| E09 | `Canada!U7` の下流セル | 49 |
| E10 | 引当率 `Assumptions!B26` を直接参照するセル | 24 |
| E20 | `Summary!C5` の上流にある Assumptions のセル | 26 |

PyPI の `relate-db` 1.2.0 で20問中19問が gold と完全一致し、最短経路の別解を含めて20問中20問が正答でした。E02 は gold が2028年1月、Relate が2028年12月のセルを経由しました。どちらも `Summary!C5` から `Assumptions!B4` へ設計上の5辺で到達します。監査の4種は各2件とも検出されました。[Relate の全回答と採点](relate_results_medium.json) · [評価コード](evaluate_medium.py)

Linux x86-64、Python 3.14.4 で、前回と同じトレースクエリを各方向1回ウォームアップしてから5回ずつ測りました。読み取り専用のDB接続上で起点検索、最短経路を含む全結果の取得、Python への変換を計測しました。[試行ごとの実測値](relate_results_medium.json)

| トレース | 到達セル数 | 中央値 | 最小–最大 |
| --- | ---: | ---: | ---: |
| `Summary!C5` から上流すべて | 1,176 | 69.10 ms | 68.44–69.35 ms |
| `Assumptions!B4` から下流すべて | 514 | 37.02 ms | 36.65–37.08 ms |

## 再生成

同梱の解析・グラフ構築・クエリは大きい版と同じファイルです。生成コードは乱数シード `2331124` を使います。指定した3地域・2年で再生成すると、XLSX と生成時の4つの JSON が今回の成果物とバイト単位で一致しました。サイズ指定を省略すると大きい版の11地域・3年を生成し、その5ファイルも前回の成果物とバイト単位で一致しました。[依存パッケージ](requirements.txt) · [解析コード](parse_workbook.py) · [構築コード](build_graph.py) · [クエリ](queries.py)

このフォルダで実行します。

```bash
python3 -m pip install --target .deps/python -r requirements.txt
export PYTHONPATH="$PWD/.deps/python"
python3 make_large.py --regions 3 --years 2
python3 parse_workbook.py medium_plan.xlsx --output parsed_medium.json
python3 build_graph.py medium_plan.xlsx --db medium_plan.rl --replace --report build_results_medium.json
python3 verify_medium.py
python3 evaluate_medium.py
```
