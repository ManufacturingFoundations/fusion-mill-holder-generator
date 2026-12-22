# ゲージライン DB の照合、カット、レビューログを確認する。

from __future__ import annotations

import csv
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from gauge_db import (  # noqa: E402
    apply_holder_cut,
    decide_row,
    load_gauge_dbs,
    lookup_model,
    normalize_model,
    trim_segments_to_gauge,
    write_review_log,
)
from fusion_json import build_holder  # noqa: E402
from generate_holders import main as generate_main  # noqa: E402
from holder_gui import build_generate_command  # noqa: E402


CSV_HEADER = (
    "vendor,model_raw,model_norm,shank_family,shank_size,category_id,category_raw,"
    "gauge_length_mm,gauge_symbol_raw,unit_raw,confidence,needs_review,review_reason,source_pdf,source_page\n"
)


def write_csv(path, rows, bom=True):
    text = CSV_HEADER + "".join(rows)
    data = text.encode("utf-8-sig" if bom else "utf-8")
    Path(path).write_bytes(data)


def sample_segments():
    return [
        {"height": 20.0, "lower-diameter": 10.0, "upper-diameter": 20.0},
        {"height": 30.0, "lower-diameter": 20.0, "upper-diameter": 40.0},
        {"height": 50.0, "lower-diameter": 40.0, "upper-diameter": 50.0},
    ]


class GaugeDbTest(unittest.TestCase):
    def test_normalize_matches_filename(self):
        self.assertEqual(normalize_model("BT40-C20-105"), "BT40C20105")
        self.assertEqual(normalize_model("40.490.DL10"), "40490DL10")
        self.assertEqual(normalize_model(Path("A63.1H10.12.stp").stem), "A631H1012")

    def test_lookup_prefers_clean_rows_and_flags_conflicts(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "db.csv"
            write_csv(path, [
                "V,BT40-C20-105,BT40C20105,BT,40,milling_chuck,chuck,105,L,mm,1,False,,a.pdf,1\n",
                "V,BT40-C20-105,BT40C20105,BT,40,milling_chuck,chuck,105.0,L,mm,1,True,check,a.pdf,2\n",
                "V,BAD,BADMODEL,BT,40,collet_chuck,c,80,L,mm,1,True,check,a.pdf,3\n",
                "V,CONFLICT,CONFLICT,BT,40,milling_chuck,c,70,L,mm,1,False,,a.pdf,4\n",
                "V,CONFLICT,CONFLICT,BT,40,milling_chuck,c,90,L,mm,1,False,,a.pdf,5\n",
            ])
            database = load_gauge_dbs([path])
            ok = lookup_model(database, "BT40-C20-105")
            self.assertEqual(ok["status"], "OK")
            self.assertEqual(ok["gauge_length_mm"], 105.0)
            self.assertEqual(lookup_model(database, "BADMODEL")["status"], "DB_NEEDS_REVIEW")
            self.assertEqual(lookup_model(database, "CONFLICT")["status"], "DB_NEEDS_REVIEW")
            self.assertEqual(lookup_model(database, "MISSING")["status"], "NOT_FOUND")

    def test_category_toggle_and_interpolation(self):
        segments = sample_segments()
        trimmed, cut = trim_segments_to_gauge(segments, 65.0)
        self.assertTrue(cut)
        self.assertAlmostEqual(sum(item["height"] for item in trimmed), 65.0, places=3)
        # 先端側 35 mm を捨てる。2 番目のセグメントは 20 mm 地点から始まるので、残りは 15 mm。
        self.assertEqual(len(trimmed), 2)
        self.assertAlmostEqual(trimmed[0]["height"], 15.0, places=3)
        self.assertAlmostEqual(trimmed[0]["lower-diameter"], 30.0, places=3)
        self.assertAlmostEqual(trimmed[0]["upper-diameter"], 40.0, places=3)
        unchanged, cut_short = trim_segments_to_gauge(segments, 120.0)
        self.assertFalse(cut_short)
        self.assertEqual(unchanged, segments)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "db.csv"
            write_csv(path, [
                "V,HOLDERA,HOLDERA,BT,40,milling_chuck,c,65,L,mm,1,False,,a.pdf,1\n",
            ], bom=False)
            database = load_gauge_dbs([path])
            on = decide_row(database, "HOLDERA.stp", segments, ["milling_chuck"])
            off = decide_row(database, "HOLDERA.stp", segments, ["collet_chuck"])
            self.assertTrue(on["cut"])
            self.assertAlmostEqual(sum(item["height"] for item in on["segments"]), 65.0, places=3)
            self.assertFalse(off["cut"])
            self.assertTrue(off["category_skipped"])
            self.assertEqual(off["segments"], segments)

    def test_review_fallback_and_log(self):
        holder = {
            "gaugeLength": 100.0,
            "segments": sample_segments(),
            "expressions": {
                "tool_holderGaugeLength": "segment_0_height + segment_1_height + segment_2_height",
                "segment_0_height": "20",
                "segment_3_height": "50",
            },
        }
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db = root / "db.csv"
            write_csv(db, [
                "V,REVIEWME,REVIEWME,BT,40,milling_chuck,c,40,L,mm,1,True,check,a.pdf,1\n",
            ])
            database = load_gauge_dbs([db])
            missing = decide_row(database, "UNKNOWN.stp", holder["segments"], ["milling_chuck"])
            review = decide_row(database, "REVIEWME.stp", holder["segments"], ["milling_chuck"])
            self.assertEqual(missing["status"], "NOT_FOUND")
            self.assertEqual(review["status"], "DB_NEEDS_REVIEW")
            self.assertFalse(missing["cut"])
            self.assertFalse(review["cut"])
            updated, cut = apply_holder_cut(holder, 40.0)
            self.assertTrue(cut)
            self.assertEqual(holder["gaugeLength"], 100.0)
            self.assertAlmostEqual(updated["gaugeLength"], 40.0, places=3)
            names = ["segment_{}_height".format(index) for index in range(1, len(updated["segments"]) + 1)]
            self.assertEqual(updated["expressions"]["tool_holderGaugeLength"], " + ".join(names))
            self.assertNotIn("segment_0_height", updated["expressions"]["tool_holderGaugeLength"])
            leftover = [
                key for key in updated["expressions"]
                if str(key).startswith("segment_") and str(key).endswith("_height")
            ]
            self.assertEqual(leftover, [])

            log_path = root / "gauge_db_review_log.csv"
            write_review_log(log_path, [
                {"file": "UNKNOWN.stp", "model_norm": missing["model_norm"], "status": missing["status"], "reason": missing["reason"]},
                {"file": "REVIEWME.stp", "model_norm": review["model_norm"], "status": review["status"], "reason": review["reason"]},
            ])
            raw = log_path.read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
            with log_path.open(encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual([row["status"] for row in rows], ["NOT_FOUND", "DB_NEEDS_REVIEW"])

    def test_filename_tokens_and_shank_fallback(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "db.csv"
            write_csv(path, [
                "V,A63.1H10.12,A631H1012,HSK,63,shrink_fit,s,80,A,mm,1,False,,a.pdf,1\n",
                "V,6476S.632017,6476S632017,HSK,63,milling_chuck,c,178,L1,mm,1,False,,a.pdf,2\n",
                "V,HSK-A63-81.163.02,HSKA638116302,HSK,63,collet_chuck,c,45,A,mm,1,False,,a.pdf,3\n",
                "V,A63-6476.632017,A636476632017,HSK,63,milling_chuck,c,178,L1,mm,1,False,,a.pdf,4\n",
                "V,HSK-A63-SHARED,HSKA63SHARED,HSK,63,collet_chuck,c,50,A,mm,1,False,,a.pdf,5\n",
                "V,HSK-A100-SHARED,HSKA100SHARED,HSK,100,collet_chuck,c,70,A,mm,1,False,,a.pdf,6\n",
            ])
            database = load_gauge_dbs([path])
            hashed = lookup_model(database, "A63.1H10.12__91c8bbfe087646b88cb241318c087352.stp")
            self.assertEqual(hashed["status"], "OK")
            self.assertEqual(hashed["gauge_length_mm"], 80.0)
            multi = lookup_model(database, "6476S.632017__000000000010712774__6476S_632017.stp")
            self.assertEqual(multi["status"], "OK")
            self.assertEqual(multi["model_norm"], "6476S632017")
            shank = lookup_model(database, "81.163.02.stp")
            self.assertEqual(shank["status"], "OK")
            self.assertEqual(shank["gauge_length_mm"], 45.0)
            prefixed = lookup_model(database, "6476.632017")
            self.assertEqual(prefixed["status"], "OK")
            self.assertEqual(prefixed["gauge_length_mm"], 178.0)
            conflict = lookup_model(database, "SHARED")
            self.assertEqual(conflict["status"], "DB_NEEDS_REVIEW")

    def test_same_gauge_mixed_categories(self):
        segments = sample_segments()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "db.csv"
            write_csv(path, [
                "V,CC6.050.16.KKB,CC605016KKB,PSC,63,tool_adapter,a,40,A,mm,1,False,,a.pdf,1\n",
                "V,CC6.050.16.KKB,CC605016KKB,PSC,63,face_mill_arbor,b,40,A,mm,1,False,,b.pdf,2\n",
                "V,CC6.050.40.KKB,CC605040KKB,PSC,63,tool_adapter,a,25,A,mm,1,True,conflict,a.pdf,3\n",
                "V,CC6.050.40.KKB,CC605040KKB,PSC,63,face_mill_arbor,b,40,A,mm,1,True,conflict,b.pdf,4\n",
                "V,GAUGEBAD,GAUGEBAD,PSC,63,tool_adapter,a,25,A,mm,1,False,,a.pdf,5\n",
                "V,GAUGEBAD,GAUGEBAD,PSC,63,face_mill_arbor,b,40,A,mm,1,False,,b.pdf,6\n",
            ])
            database = load_gauge_dbs([path])
            both_on = decide_row(
                database,
                "CC6.050.16.KKB.stp",
                segments,
                ["tool_adapter", "face_mill_arbor"],
            )
            self.assertEqual(both_on["status"], "OK")
            self.assertTrue(both_on["cut"])
            self.assertAlmostEqual(sum(item["height"] for item in both_on["segments"]), 40.0, places=3)
            both_off = decide_row(database, "CC6.050.16.KKB.stp", segments, ["milling_chuck"])
            self.assertEqual(both_off["status"], "OK")
            self.assertFalse(both_off["cut"])
            self.assertTrue(both_off["category_skipped"])
            mixed = decide_row(database, "CC6.050.16.KKB.stp", segments, ["tool_adapter"])
            self.assertEqual(mixed["status"], "DB_NEEDS_REVIEW")
            self.assertFalse(mixed["cut"])
            conflict = decide_row(
                database,
                "CC6.050.40.KKB.stp",
                segments,
                ["tool_adapter", "face_mill_arbor"],
            )
            self.assertEqual(conflict["status"], "DB_NEEDS_REVIEW")
            self.assertFalse(conflict["cut"])
            gauge_conflict = lookup_model(database, "GAUGEBAD")
            self.assertEqual(gauge_conflict["status"], "DB_NEEDS_REVIEW")

    def test_vendor_filename_strips_and_missing_yaml(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            walter = root / "walter.csv"
            seco = root / "seco.csv"
            write_csv(walter, [
                "Walter,C5-390B.555-40 050,C5390B55540050,CAPTO,5,tool_adapter,a,50,l4,mm,1,False,,a.pdf,1\n",
            ])
            write_csv(seco, [
                "Seco,BD01258220660,BD01258220660,,,tool_adapter,Combimaster,60,LPR,mm,1,False,,a.pdf,1\n",
            ])
            walter_db = load_gauge_dbs([walter])
            seco_db = load_gauge_dbs([seco])
            walter_hit = lookup_model(walter_db, "6425675_C5-390B.555-40_050", vendor="Walter")
            self.assertEqual(walter_hit["status"], "OK")
            self.assertEqual(walter_hit["gauge_length_mm"], 50.0)
            seco_hit = lookup_model(seco_db, "BD01258220660_Detailed", vendor="seco")
            self.assertEqual(seco_hit["status"], "OK")
            self.assertEqual(seco_hit["gauge_length_mm"], 60.0)
            missing = load_gauge_dbs([walter], rules_path=root / "missing.yaml")
            self.assertEqual(missing["matching_rules"], {"default": [], "vendors": {}})
            self.assertEqual(lookup_model(missing, "C5-390B.555-40 050")["status"], "OK")
            self.assertEqual(
                lookup_model(missing, "6425675_C5-390B.555-40_050", vendor="Walter")["status"],
                "NOT_FOUND",
            )

    def test_cli_without_db_keeps_previous_outputs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "in"
            output = root / "out"
            source.mkdir()
            code = generate_main(["--input", str(source), "--output", str(output)])
            self.assertEqual(code, 0)
            self.assertTrue((output / "summary.csv").is_file())
            self.assertFalse((output / "gauge_db_review_log.csv").exists())

            db = root / "db.csv"
            write_csv(db, [
                "V,HOLDERA,HOLDERA,BT,40,milling_chuck,c,65,L,mm,1,False,,a.pdf,1\n",
            ])
            output_db = root / "out_db"
            code = generate_main([
                "--input", str(source),
                "--output", str(output_db),
                "--gauge-db", str(db),
            ])
            self.assertEqual(code, 0)
            self.assertTrue((output_db / "gauge_db_review_log.csv").is_file())

        command = build_generate_command("in", "out")
        self.assertNotIn("--gauge-db", command)
        command = build_generate_command("in", "out", gauge_dbs=["db.csv"], cut_categories=["milling_chuck"])
        self.assertIn("--gauge-db", command)
        self.assertIn("milling_chuck", command)

    def test_build_holder_gauge_expression_is_one_indexed(self):
        holder = build_holder("sample", "V", sample_segments(), 100.0, "g", "r", last_modified=1)
        self.assertEqual(
            holder["expressions"]["tool_holderGaugeLength"],
            "segment_1_height + segment_2_height + segment_3_height",
        )
        self.assertNotIn("segment_0_height", holder["expressions"]["tool_holderGaugeLength"])
        updated, cut = apply_holder_cut(holder, 40.0)
        self.assertTrue(cut)
        names = ["segment_{}_height".format(index) for index in range(1, len(updated["segments"]) + 1)]
        self.assertEqual(updated["expressions"]["tool_holderGaugeLength"], " + ".join(names))
        self.assertAlmostEqual(updated["gaugeLength"], 40.0, places=3)


if __name__ == "__main__":
    unittest.main()
