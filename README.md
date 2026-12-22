# Fusion ミルツールホルダー自動生成

STEP のホルダーモデルから、Fusion のツールライブラリへ読み込めるホルダー JSON を作ります。

This tool builds Fusion holder libraries from STEP models. It reads the spun outer profile, detects the shank and gauge line, and writes version 37 holder JSON.

## 特徴

- 入力は `.step` / `.stp` です。モデルの座標と向きは変えません。
- 対応規格は 7/24、HSK、CAPTO、KM です。
- 垂直段差は高さ 0 のセグメントにせず、前後の径差で表します。
- 1 件の失敗やタイムアウトで、残りの処理は止まりません。
- 低信頼、またはシャンクを検出できないモデルは、既定で JSON に入れずレポートへ分けます。

## 前提環境

- Windows
- プロジェクト内の仮想環境 `.venv`
- 依存は `requirements.txt` です。`cadquery-ocp`、`numpy`、`matplotlib` を使います。

```bat
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## 単一フォルダ

`--input` の中の STEP を再帰的に探し、`--output` に `<入力フォルダ名>.json` を書きます。`--vendor` を省略すると、入力フォルダ名を vendor にします。

```bat
.\.venv\Scripts\python.exe generate_holders.py --input C:\path\to\holders\NIKKEN --output C:\path\to\output\nikken
```

## メーカー別一括

`--per-subdir` では、親フォルダ直下の各サブフォルダを 1 メーカーとして処理し、`<サブフォルダ名>.json` を書きます。

```bat
.\.venv\Scripts\python.exe generate_holders.py --input C:\path\to\holders --per-subdir --output C:\path\to\output\all
```

## 主なオプション

| オプション | 既定 | 内容 |
|---|---|---|
| `--workers` | 最大 16 | 並列数 |
| `--timeout` | 60 | 1 件あたりの制限秒 |
| `--tol` | 0.02 | セグメント簡略化の基準公差 mm |
| `--max-segments` | 60 | セグメント上限。超えるときだけ公差を緩めます |
| `--exclude-low-confidence` | 既定でも有効 | 低信頼とシャンク未検出を JSON から外します |
| `--plots` | OFF | 指定したときだけレビュー PNG を書きます |
| `--gauge-db` | なし | ゲージライン CSV。複数指定できます。未指定ならカットしません |
| `--cut-categories` | なし | カットする `category_id`。カンマ区切り、または複数指定。`--gauge-db` 指定時に省略するとカットしません |

完了時に、成功、警告、失敗、タイムアウトの件数と処理時間を表示します。出力フォルダには `summary.csv` を書き、失敗、警告、対象外があれば `issues.csv` にもまとめます。ゲージ長、最大径、薄い円盤、セグメント数、非物理値の外れ値も warning として `issues.csv` に残します。この場合も JSON への出力は続けます。

## ゲージライン CSV

カタログから作ったゲージライン CSV を渡すと、ファイル名（拡張子なし）を大文字化し、英数字以外を除いて照合します。`__` 付きのファイル名は、全体のあと先頭トークンから順に見ます。完全一致しないときだけ、DB の `model_raw` 先頭にあるシャンク表記を外した補助キーで照合します。CSV は UTF-8 と UTF-8 BOM の両方を読めます。メーカー名や category の一覧は CSV から読み、コードには固定しません。

```bat
.\.venv\Scripts\python.exe generate_holders.py --input C:\path\to\holders\NIKKEN --output C:\path\to\output\nikken --gauge-db C:\path\to\NIKKEN_gauge_db.csv --cut-categories milling_chuck,collet_chuck
```

- CSV を渡さない場合は、これまでどおりフルレングスで出力します。レビューログも書きません。
- DB にヒットし、その `category_id` がカット対象のときだけ、スピンドル基準面側から `gauge_length_mm` の位置で先端側を切ります。セグメントの途中で切るときは、上下径を線形補間します。元の全長がゲージ長以下なら切りません。
- 同一型番でゲージ長が一致し、要確認が立っていない行の `category_id` だけが違う場合は、すべてカット対象なら切り、すべて対象外なら切りません。対象と対象外が混在するときだけ要確認にします。
- DB にヒットしても category が対象外なら、フルレングスのまま出します。
- 型番が見つからない場合と、DB 側が要確認または同一型番でゲージ長が矛盾する場合は、カットせずフルレングスで出し、`gauge_db_review_log.csv` に `NOT_FOUND` または `DB_NEEDS_REVIEW` を残します。
- CSV を渡した実行では、処理総数、カット件数、対象外カテゴリ件数、要レビュー件数も表示します。

## JSON マージ

複数のホルダー JSON を、Fusion ライブラリ 1 つに結合します。同じ `guid` は、`last_modified` が新しい方を残し、同じなら後から読んだ方を残します。出力は `description` 順です。

```bat
.\.venv\Scripts\python.exe merge_holder_json.py --input C:\path\to\output\nikken\NIKKEN.json C:\path\to\output\haimer\HAIMER.json --output C:\path\to\output\library.json
```

フォルダを渡すと、その直下の `*.json` を結合します。

## GUI

`launch_gui.bat` をダブルクリックすると、黒いコンソールを出さずに GUI が開きます。次のコマンドでも起動できます。

```bat
.\.venv\Scripts\python.exe holder_gui.py
```

「STEP → JSON 変換」では、入力フォルダ、出力フォルダ、単一フォルダかサブフォルダごとかを選び、「実行」を押します。進捗とログはその場で更新されます。「中止」で処理を止め、「出力フォルダを開く」で結果を確認できます。

ゲージライン CSV は任意です。「参照」で 1 つ以上選び、「クリア」で外します。読み込むと、CSV にある `category_id` が件数付きのチェックボックスで出ます。「全選択」「全解除」で切り替え、チェックした category だけ先端をカットします。CSV を選ばなければ、フルレングスのまま変換します。

「JSON マージ」では、JSON ファイルまたはフォルダ内の JSON を追加し、出力先を選んで「マージ実行」を押します。

## .bat

`generate_holders.bat` に STEP フォルダをドロップすると、`.venv` の Python で `generate_holders.py` を実行します。出力先を省略すると `output\<フォルダ名>` です。

```bat
generate_holders.bat "C:\path\to\holders\NIKKEN"
generate_holders.bat "C:\path\to\holders\NIKKEN" "C:\path\to\output\nikken"
generate_holders.bat --help
```

## 出力 JSON

- 形式は `{"data": [...], "version": 37}` です。
- 文字コードは UTF-8、改行は CRLF、インデントは 4 スペースです。
- 各ホルダーは `type: holder`、`unit: millimeters` です。
- 全セグメントの `height` は 0 より大きく、合計は `gaugeLength` と一致します。

## 対象外

シャンク規格を判定できないモデル、信頼度が high でないモデル、破損した STEP、制限時間を超えたモデルは JSON に入れません。理由は `issues.csv` に残します。入力フォルダの STEP は変更しません。

## English summary

Generate Fusion holder JSON from STEP folders, merge libraries, and review CSV reports. Defaults are tolerance 0.02 mm, 60 segments, 60 second timeout, and plots off. Low-confidence models stay out of the JSON.
