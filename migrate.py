#!/usr/bin/env python3
"""
Android -> iPhone Photo Metadata Migrator & Smart Cleaner (`migrate.py`)
------------------------------------------------------------------------
Single-command CLI that:
  1. Pulls media from a connected Android phone via high-speed ADB tar stream
     (or reads an existing local backup folder via `--input-dir`).
  2. Reconstructs true capture dates (fixing WhatsApp, Screenshots, Downloads,
     and past Android Smart Switch migration timestamp spikes) and batch-stamps
     Apple Photos native EXIF & QuickTime UTC + Keys:CreationDate tags.
  3. Runs local Computer-Vision & 64-bit perceptual dHash triage to quarantine
     visual duplicates, receipts/UI screenshots, documents, and memes into a
     local review folder with an interactive HTML browser gallery.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path
from typing import Set

from migrator.pull import pull_all_android_media
from migrator.stamper import run_metadata_pipeline
from migrator.triage import restore_quarantined_items, run_junk_triage


def find_binary(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA", ""))
        candidates = (
            list(local.glob("Microsoft/WinGet/Packages/Google.PlatformTools*/platform-tools/adb.exe"))
            if name == "adb"
            else [local / "Programs" / "ExifTool" / "ExifTool.exe"]
        )
        for c in candidates:
            if c.exists():
                return str(c)
    raise RuntimeError(
        f"Required CLI tool '{name}' not found on PATH. Run './run.ps1' (Windows) or './run.sh' (macOS/Linux) to auto-install."
    )


import os  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Single-command Android -> iPhone Photo Metadata Fixer & Smart Cleaner"
    )
    p.add_argument(
        "--workspace",
        type=Path,
        default=Path("migration_workspace"),
        help="Output workspace directory (default: ./migration_workspace)",
    )
    p.add_argument(
        "--input-dir",
        type=Path,
        help="Use an existing local folder of Android photos/videos instead of pulling via ADB",
    )
    p.add_argument(
        "--skip-pull",
        action="store_true",
        help="Skip ADB pull and reuse media already extracted in <workspace>/staging/raw",
    )
    p.add_argument(
        "--include-camera",
        action="store_true",
        help="Also pull DCIM/Camera (omit if Camera photos already transferred cleanly via Move to iOS)",
    )
    p.add_argument(
        "--include-existing-exif",
        action="store_true",
        help="Include files that already had valid EXIF in ready_for_iphone (omit if those survived Move to iOS)",
    )
    p.add_argument(
        "--include-whatsapp-sent",
        action="store_true",
        help="Include WhatsApp Sent/Private .nomedia subfolders",
    )
    p.add_argument(
        "--no-clean",
        action="store_true",
        help="Skip Stage 1 Computer-Vision junk & perceptual duplicate quarantine",
    )
    p.add_argument(
        "--protect-albums",
        nargs="*",
        default=[],
        help="Additional album folder names to protect from automatic junk quarantine",
    )
    p.add_argument(
        "--tz-offset",
        help="Optional fixed UTC offset override such as '+01:00' or '-05:00' (defaults to OS local timezone + DST)",
    )
    p.add_argument("--workers", type=int, default=6, help="Parallel ExifTool / CPU workers (default: 6)")

    # Rescue / restore actions
    p.add_argument("--restore-from-folder", action="store_true", help="Restore files placed in review_quarantine/RESCUE_TO_IPHONE")
    p.add_argument("--restore-category", help="Restore an entire quarantine category back to ready_for_iphone")
    p.add_argument("--restore-list", type=Path, help="Restore items listed in a rescue_selected.txt file from cleanup_review.html")
    p.add_argument("--restore-all", action="store_true", help="Undo all quarantine moves")
    return p


def main() -> int:
    args = build_parser().parse_args()
    ws: Path = args.workspace.resolve()
    ready_dir = ws / "ready_for_iphone"
    skipped_dir = ws / "skipped_already_on_iphone"
    fake_exif_dir = ws / "bonus_fixed_fake_exif"
    corrupt_dir = ws / "corrupt_quarantine"
    smoke_dir = ws / "smoke_test_sample"
    quar_dir = ws / "review_quarantine"
    work_dir = ws / "staging" / "work"
    raw_dir = args.input_dir.resolve() if args.input_dir else (ws / "staging" / "raw")
    review_html = ws / "cleanup_review.html"

    # Handle quick restore modes
    if args.restore_from_folder or args.restore_category or args.restore_list or args.restore_all:
        restore_quarantined_items(
            ready_dir=ready_dir,
            quar_dir=quar_dir,
            out_html=review_html,
            from_rescue_folder=args.restore_from_folder,
            category=args.restore_category,
            list_file=args.restore_list,
            restore_all=args.restore_all,
        )
        return 0

    exiftool_bin = find_binary("exiftool")
    protected: Set[str] = set(args.protect_albums)

    # Step 1: Pull from Android via ADB (unless --input-dir or --skip-pull)
    if not args.input_dir and not args.skip_pull:
        adb_bin = find_binary("adb")
        auto_dcim_albums = pull_all_android_media(
            adb=adb_bin,
            dest_root=raw_dir,
            include_camera=args.include_camera,
            include_whatsapp_sent=args.include_whatsapp_sent,
        )
        protected.update(auto_dcim_albums)
    else:
        # Auto-protect any DCIM subfolders present in raw_dir
        dcim_local = raw_dir / "DCIM"
        if dcim_local.exists():
            for sub in dcim_local.iterdir():
                if sub.is_dir() and sub.name.lower() not in ("camera", "screenshots", "screen recordings"):
                    protected.add(sub.name)

    # Step 2: Reconstruct dates, stamp Apple Photos tags & verify 100% of files
    run_metadata_pipeline(
        raw_dir=raw_dir,
        out_ready=ready_dir,
        out_skipped=skipped_dir,
        out_fake_exif=fake_exif_dir,
        quarantine_corrupt=corrupt_dir,
        smoke_dir=smoke_dir,
        work_dir=work_dir,
        exiftool_bin=exiftool_bin,
        skip_existing_exif=not args.include_existing_exif,
        tz_offset_override=args.tz_offset,
        workers=args.workers,
    )

    # Step 3: Local Computer-Vision junk & perceptual duplicate quarantine
    if not args.no_clean:
        run_junk_triage(
            ready_dir=ready_dir,
            skipped_dir=skipped_dir,
            quar_dir=quar_dir,
            out_html=review_html,
            protected_albums=protected,
            workers=args.workers,
        )

    print("\n======================================================================")
    print(" MIGRATION WORKSPACE READY!")
    print("======================================================================")
    print(f"  Clean iOS-ready media : {ready_dir}")
    print(f"  20-file smoke test    : {smoke_dir}")
    if not args.no_clean:
        print(f"  Quarantined junk (PC) : {quar_dir}")
        print(f"  Visual review gallery : {review_html}")
    print("======================================================================")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
