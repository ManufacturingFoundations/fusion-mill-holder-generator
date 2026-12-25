[English](README.md) | [日本語](README.ja.md)

# Fusion Mill Tool Holder Generator

Build Fusion tool-library holder JSON from STEP holder models.

## Features

- Input files are `.step` / `.stp`. Model coordinates and orientation are left unchanged.
- Supported standards are 7/24, HSK, CAPTO, and KM.
- Vertical steps are stored as diameter changes, not zero-height segments.
- One failed or timed-out model does not stop the rest of the batch.
- Low-confidence models, and models whose shank cannot be detected, stay out of the JSON by default and go to the report.

## Requirements

- Windows
- The project virtual environment `.venv`
- Dependencies are listed in `requirements.txt`: `cadquery-ocp`, `numpy`, and `matplotlib`.

```bat
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Single folder

The tool searches `--input` recursively for STEP files and writes `<input-folder-name>.json` into `--output`. If `--vendor` is omitted, the input folder name is used as the vendor.

```bat
.\.venv\Scripts\python.exe generate_holders.py --input .\step_models\NIKKEN --output .\output\nikken
```

## One JSON per vendor folder

With `--per-subdir`, each immediate subfolder of the parent folder is treated as one vendor and written as `<subfolder-name>.json`.

```bat
.\.venv\Scripts\python.exe generate_holders.py --input .\step_models --per-subdir --output .\output\all
```

## Main options

| Option | Default | Meaning |
|---|---|---|
| `--workers` | up to 16 | Worker count |
| `--timeout` | 60 | Seconds allowed per model |
| `--tol` | 0.02 | Base simplification tolerance in mm |
| `--max-segments` | 60 | Segment limit. The tolerance is relaxed only when this is exceeded |
| `--exclude-low-confidence` | on by default | Keep low-confidence and undetected shanks out of the JSON |
| `--plots` | off | Write review PNG files only when this is set |
| `--gauge-db` | none | Gauge-line CSV. May be repeated. Omit it to skip cutting |
| `--cut-categories` | none | `category_id` values to cut. Comma-separated or repeated. If `--gauge-db` is set and this is omitted, nothing is cut |

At the end, the tool prints success, warning, failure, and timeout counts plus elapsed time. The output folder gets `summary.csv`. Failures, warnings, and excluded models are also written to `issues.csv`. Gauge length, maximum diameter, thin disks, segment count, and non-physical values are recorded as warnings in `issues.csv`. JSON writing still continues in those warning cases.

## Gauge-line CSV

When a catalog gauge-line CSV is supplied, file names without the extension are uppercased and non-alphanumeric characters are removed before matching. Names that contain `__` are tried as the full name, then from the first token onward. Only when there is no exact match does the tool use a fallback key that strips a leading shank token from `model_raw`. CSV files may be UTF-8 or UTF-8 BOM. Vendor names and category lists are read from the CSV, not hard-coded.

```bat
.\.venv\Scripts\python.exe generate_holders.py --input .\step_models\NIKKEN --output .\output\nikken --gauge-db .\gauge_db\NIKKEN_gauge_db.csv --cut-categories milling_chuck,collet_chuck
```

- Without a CSV, holders are written at full length and no review log is created.
- A cut happens only when the model matches the DB and its `category_id` is in the cut list. The tip side is cut at `gauge_length_mm` from the spindle gauge face. If the cut falls inside a segment, the upper and lower diameters are interpolated. If the original length is already at or below the gauge length, nothing is cut.
- If the same model has matching gauge lengths, no review flag, and only `category_id` differs, the tool cuts when every row is a cut category and leaves full length when every row is excluded. Mixed cut and non-cut categories become a review case.
- A DB hit whose category is not selected stays at full length.
- Missing models, DB rows marked for review, and the same model with conflicting gauge lengths are left at full length. `gauge_db_review_log.csv` records `NOT_FOUND` or `DB_NEEDS_REVIEW`.
- A run that uses a CSV also prints the total count, cut count, excluded-category count, and review count.

## JSON merge

Merge several holder JSON files into one Fusion library. For the same `guid`, the newer `last_modified` wins; if the timestamps match, the later file wins. Output is sorted by `description`.

```bat
.\.venv\Scripts\python.exe merge_holder_json.py --input .\output\nikken\NIKKEN.json .\output\haimer\HAIMER.json --output .\output\library.json
```

If a folder is given, the tool merges the `*.json` files directly inside it.

## GUI

Double-click `launch_gui.bat` to open the GUI without a console window. You can also start it with:

```bat
.\.venv\Scripts\python.exe holder_gui.py
```

The GUI starts in Japanese when the OS UI language is Japanese, otherwise English. Use the language box at the top to switch between `日本語` and `English` immediately. Strings live in `locales/ja.json` and `locales/en.json`. Adding another file in the same format adds that language to the list.

On the STEP → JSON tab, choose the input folder, output folder, and either a single folder or one JSON per subfolder, then press Run. Progress and the log update in place. Stop cancels the job, and Open output folder shows the result.

A gauge-line CSV is optional. Browse to one or more files, or Clear to remove them. After a CSV loads, its `category_id` values appear as checkboxes with counts. Select all and Clear all change the selection. Only checked categories are cut. With no CSV, conversion stays at full length.

On the JSON Merge tab, add JSON files or every JSON file in a folder, choose the output path, and press Merge.

CLI logs and help text stay in the language of the command-line tools. Changing the GUI language does not translate them.

## .bat

Drop a STEP folder onto `generate_holders.bat` to run `generate_holders.py` with the `.venv` Python. If the output folder is omitted, the result goes to `output\<folder-name>`.

```bat
generate_holders.bat ".\step_models\NIKKEN"
generate_holders.bat ".\step_models\NIKKEN" ".\output\nikken"
generate_holders.bat --help
```

## Output JSON

- The format is `{"data": [...], "version": 37}`.
- Encoding is UTF-8, line endings are CRLF, and indentation is 4 spaces.
- Each holder has `type: holder` and `unit: millimeters`.
- Every segment `height` is greater than 0, and the heights sum to `gaugeLength`.

## Excluded models

Models whose shank standard cannot be judged, models whose confidence is not high, damaged STEP files, and models that exceed the timeout are left out of the JSON. The reason is written to `issues.csv`. STEP files in the input folder are not modified.

## Tests

Tests that need real STEP files run only when `HOLDER_TEST_ROOT` points at the parent folder of the holder STEP library. If the variable is unset, or a required file is missing, those tests are skipped.

```bat
.\.venv\Scripts\python.exe -m pytest
```
