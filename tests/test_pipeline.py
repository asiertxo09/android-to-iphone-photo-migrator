"""
End-to-End Automated Test Suite for Android -> iPhone Photo Metadata Migrator
"""

from __future__ import annotations

import datetime as dt
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from migrator.dates import parse_album_year_hint, parse_filename_date  # noqa: E402
from migrator.stamper import batch_read_exif, has_valid_capture_metadata  # noqa: E402


class TestDateParsingAndPipeline(unittest.TestCase):
    def test_whatsapp_sequence_overrides_smart_switch_mtime(self):
        fake_smart_switch_mtime = dt.datetime(2026, 1, 26, 0, 51, 0)
        resolved, rule = parse_filename_date("IMG-20170724-WA0046", fake_smart_switch_mtime)
        self.assertEqual(resolved, dt.datetime(2017, 7, 24, 9, 0, 46))
        self.assertEqual(rule, "whatsapp_date_plus_seq_order")

    def test_whatsapp_null_prefix_and_same_day_mtime(self):
        same_day_mtime = dt.datetime(2025, 4, 12, 18, 42, 19)
        resolved, rule = parse_filename_date("null-20250412-WA0004", same_day_mtime)
        self.assertEqual(resolved, same_day_mtime)
        self.assertEqual(rule, "whatsapp_date_plus_exact_mtime")

    def test_full_datetime_and_album_hints(self):
        mtime = dt.datetime(2024, 1, 1, 0, 0, 0)
        dt1, r1 = parse_filename_date("Screenshot_20190815-213456_Instagram", mtime)
        self.assertEqual(dt1, dt.datetime(2019, 8, 15, 21, 34, 56))
        self.assertEqual(r1, "filename_full_datetime")
        self.assertEqual(parse_album_year_hint("2k18").year, 2018)
        self.assertEqual(parse_album_year_hint("Summer 2023").year, 2023)

    def test_end_to_end_single_command_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            in_dir = tmp_path / "mock_android"
            ws_dir = tmp_path / "ws"
            wa_dir = in_dir / "WhatsApp" / "WhatsApp Images"
            trip_dir = in_dir / "DCIM" / "SummerTrip"
            wa_dir.mkdir(parents=True)
            trip_dir.mkdir(parents=True)

            # 1. Genuine colorful multi-feature scene in protected DCIM trip album (kept)
            img_trip = Image.new("RGB", (800, 600), (45, 110, 200))
            dt_draw = ImageDraw.Draw(img_trip)
            dt_draw.rectangle([0, 340, 800, 600], fill=(40, 140, 60))
            dt_draw.ellipse([520, 60, 680, 220], fill=(250, 220, 70))
            dt_draw.polygon([(80, 340), (260, 140), (440, 340)], fill=(110, 95, 85))
            dt_draw.rectangle([160, 380, 340, 520], fill=(190, 80, 55))
            trip_file = trip_dir / "IMG-20180815-WA0003.jpg"
            img_trip.save(trip_file, "JPEG", quality=90)
            # Simulate broken 2026 Smart Switch mtime
            fake_ts = dt.datetime(2026, 1, 26, 1, 0, 0).timestamp()
            os.utime(trip_file, (fake_ts, fake_ts))

            # 2. Exact visual duplicate sitting in WhatsApp Images (should be quarantined as duplicate!)
            dup_file = wa_dir / "IMG-20180815-WA0099.jpg"
            img_trip.save(dup_file, "JPEG", quality=82)
            os.utime(dup_file, (fake_ts, fake_ts))

            # 3. Distinct second scene saved as misnamed WebP with .jpg extension
            img_webp = img_trip.transpose(Image.Transpose.FLIP_LEFT_RIGHT).resize((640, 480))
            webp_disguised = trip_dir / "20200510_142233.jpg"
            img_webp.save(webp_disguised, "WEBP")

            # 4. Tall phone UI receipt screenshot in WhatsApp Images (should be quarantined as screenshot!)
            scr = Image.new("RGB", (720, 1600), (255, 255, 255))
            d = ImageDraw.Draw(scr)
            d.rectangle([40, 100, 680, 300], outline=(0, 0, 0), width=3)
            scr.save(wa_dir / "IMG-20231105-WA0002.jpg", "JPEG")

            proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "migrate.py"), "--input-dir", str(in_dir), "--workspace", str(ws_dir)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, msg=f"CLI failed:\n{proc.stdout}\n{proc.stderr}")

            ready = ws_dir / "ready_for_iphone"
            quar = ws_dir / "review_quarantine"
            self.assertTrue((ready / "SummerTrip" / "IMG-20180815-WA0003.jpg").exists())
            # Misnamed WebP should be normalized to .webp!
            self.assertTrue((ready / "SummerTrip" / "20200510_142233.webp").exists())
            # Visual duplicate and tall screenshot should be quarantined!
            self.assertTrue((quar / "01_Visual_Duplicates" / "WhatsApp Images" / "IMG-20180815-WA0099.jpg").exists())
            self.assertTrue((quar / "02_Screenshots_UI_Receipts_Chats" / "WhatsApp Images" / "IMG-20231105-WA0002.jpg").exists())
            self.assertTrue((ws_dir / "cleanup_review.html").exists())


if __name__ == "__main__":
    unittest.main()
