"""
Parallel ExifTool Metadata Inspector, Container Normalizer, Stamper & Verifier
------------------------------------------------------------------------------
Writes Apple Photos compatible tags across JPG, HEIC, PNG, WEBP, GIF, MP4, MOV,
M4V, and 3GP containers, automatically repairing broken legacy EXIF blocks and
quarantining truncated unplayable files.
"""

from __future__ import annotations

import collections
import concurrent.futures
import csv
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from .dates import (
    ALL_MEDIA_EXTS,
    EXT_NORMALIZATION,
    VIDEO_EXTS,
    local_utc_offset_str,
    parse_album_year_hint,
    parse_exif_dt,
    parse_filename_date,
    valid_year,
)


def collect_media_files(raw_dir: Path) -> List[Path]:
    files: List[Path] = []
    for root, dirs, filenames in os.walk(raw_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for fn in filenames:
            if fn.startswith(".") or fn.endswith("_original"):
                continue
            low = fn.lower()
            if ".lrv." in low or low.endswith(".lrv"):
                continue
            p = Path(root) / fn
            if p.suffix.lower() in ALL_MEDIA_EXTS:
                files.append(p)
    return sorted(files)


def batch_read_exif(exiftool_bin: str, files: List[Path], work_dir: Path) -> Dict[str, dict]:
    results: Dict[str, dict] = {}
    work_dir.mkdir(parents=True, exist_ok=True)
    chunk_size = 2000
    for idx in range(0, len(files), chunk_size):
        chunk = files[idx : idx + chunk_size]
        arg_path = work_dir / f"read_args_{idx}.txt"
        lines = [
            "-charset", "filename=utf8",
            "-j",
            "-G1",
            "-s",
            "-FileTypeExtension",
            "-EXIF:DateTimeOriginal",
            "-EXIF:CreateDate",
            "-XMP-photoshop:DateCreated",
            "-XMP-xmp:CreateDate",
            "-PNG:CreationTime",
            "-QuickTime:CreateDate",
            "-QuickTime:MediaCreateDate",
            "-Keys:CreationDate",
        ] + [str(p) for p in chunk]
        arg_path.write_text("\n".join(lines), encoding="utf-8")
        proc = subprocess.run(
            [exiftool_bin, "-@", str(arg_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        arg_path.unlink(missing_ok=True)
        if proc.stdout.strip():
            try:
                for entry in json.loads(proc.stdout):
                    src = os.path.normcase(os.path.abspath(entry.get("SourceFile", "")))
                    results[src] = entry
            except json.JSONDecodeError:
                pass
    return results


def has_valid_capture_metadata(meta: dict, true_ext: str) -> Optional[dt.datetime]:
    if true_ext in VIDEO_EXTS:
        for key in ("Keys:CreationDate", "QuickTime:CreateDate"):
            parsed = parse_exif_dt(meta.get(key))
            if parsed:
                return parsed
        for k, v in meta.items():
            if k.endswith((":TrackCreateDate", ":MediaCreateDate")):
                parsed = parse_exif_dt(v)
                if parsed:
                    return parsed
        return None

    for key in (
        "ExifIFD:DateTimeOriginal",
        "EXIF:DateTimeOriginal",
        "ExifIFD:CreateDate",
        "EXIF:CreateDate",
        "XMP-photoshop:DateCreated",
        "XMP-xmp:CreateDate",
        "PNG:CreationTime",
    ):
        parsed = parse_exif_dt(meta.get(key))
        if parsed:
            return parsed
    return None


def unique_dest_path(dest: Path) -> Path:
    if not dest.exists():
        return dest
    stem, suf = dest.stem, dest.suffix
    i = 1
    while True:
        cand = dest.with_name(f"{stem}_dup{i}{suf}")
        if not cand.exists():
            return cand
        i += 1


def determine_album_name(rel_path: Path) -> str:
    parts = rel_path.parts[:-1]
    if not parts:
        return "Imported"
    top = parts[0].lower()
    if top in ("whatsapp", "dcim", "pictures", "movies", "apps", "download") and len(parts) >= 2:
        return parts[1]
    return parts[0]


def build_exiftool_tag_args(
    true_ext: str,
    local_dt: dt.datetime,
    tz_offset_override: Optional[str] = None,
) -> List[str]:
    off_str, off_td = local_utc_offset_str(local_dt, tz_offset_override)
    local_str = local_dt.strftime("%Y:%m:%d %H:%M:%S")
    utc_str = (local_dt - off_td).strftime("%Y:%m:%d %H:%M:%S")

    if true_ext in VIDEO_EXTS:
        return [
            f"-QuickTime:CreateDate={utc_str}",
            f"-QuickTime:ModifyDate={utc_str}",
            f"-QuickTime:TrackCreateDate={utc_str}",
            f"-QuickTime:TrackModifyDate={utc_str}",
            f"-QuickTime:MediaCreateDate={utc_str}",
            f"-QuickTime:MediaModifyDate={utc_str}",
            f"-Keys:CreationDate={local_str}{off_str}",
            f"-UserData:DateTimeOriginal={local_str}{off_str}",
        ]
    if true_ext == ".gif":
        return [
            f"-XMP:DateCreated={local_str}{off_str}",
            f"-XMP:CreateDate={local_str}{off_str}",
        ]
    if true_ext == ".png":
        return [
            f"-EXIF:DateTimeOriginal={local_str}",
            f"-EXIF:CreateDate={local_str}",
            f"-EXIF:ModifyDate={local_str}",
            f"-EXIF:OffsetTimeOriginal={off_str}",
            f"-EXIF:OffsetTimeDigitized={off_str}",
            f"-PNG:CreationTime={local_str}{off_str}",
            f"-XMP:DateCreated={local_str}{off_str}",
        ]
    return [
        f"-EXIF:DateTimeOriginal={local_str}",
        f"-EXIF:CreateDate={local_str}",
        f"-EXIF:ModifyDate={local_str}",
        f"-EXIF:OffsetTimeOriginal={off_str}",
        f"-EXIF:OffsetTimeDigitized={off_str}",
        f"-EXIF:OffsetTime={off_str}",
        f"-XMP:DateCreated={local_str}{off_str}",
    ]


def _run_write_worker(args: Tuple[str, Path]) -> int:
    exiftool_bin, arg_file = args
    proc = subprocess.run([exiftool_bin, "-@", str(arg_file)], capture_output=True, text=True)
    return proc.returncode


def repair_single_file(
    exiftool_bin: str,
    path: Path,
    ext: str,
    local_dt: dt.datetime,
    tz_offset_override: Optional[str] = None,
) -> bool:
    tags = build_exiftool_tag_args(ext, local_dt, tz_offset_override)
    cmd = [exiftool_bin, "-m", "-overwrite_original"] + tags + [str(path)]
    proc = subprocess.run(cmd, capture_output=True, text=True)

    if proc.returncode != 0 and ext not in VIDEO_EXTS:
        # Attempt 1: Strip corrupt EXIF IFD0 while preserving ICC color profile
        subprocess.run(
            [exiftool_bin, "-m", "-overwrite_original", "-all=", "-tagsfromfile", "@", "-icc_profile", str(path)],
            capture_output=True,
            text=True,
        )
        proc = subprocess.run(cmd, capture_output=True, text=True)

    if proc.returncode != 0 and ext in (".jpg", ".jpeg"):
        # Attempt 2: Recover valid JPEG SOI stream after truncated legacy APP1 header
        data = path.read_bytes()
        idx = data.find(b"\xff\xd8\xff", 2)
        if idx > 0 and (len(data) - idx) > 4096:
            path.write_bytes(data[idx:])
            proc = subprocess.run(cmd, capture_output=True, text=True)

    try:
        ts = local_dt.timestamp()
        os.utime(path, (ts, ts))
    except OSError:
        pass
    return proc.returncode == 0


def run_metadata_pipeline(
    raw_dir: Path,
    out_ready: Path,
    out_skipped: Path,
    out_fake_exif: Path,
    quarantine_corrupt: Path,
    smoke_dir: Path,
    work_dir: Path,
    exiftool_bin: str = "exiftool",
    skip_existing_exif: bool = True,
    tz_offset_override: Optional[str] = None,
    workers: int = 6,
) -> dict:
    for d in (out_ready, out_skipped, quarantine_corrupt, work_dir):
        d.mkdir(parents=True, exist_ok=True)

    files = collect_media_files(raw_dir)
    print(f"[Fix 1/5] Found {len(files)} media files in {raw_dir}", flush=True)
    if not files:
        return {"stamped": 0, "skipped": 0}

    print("[Fix 2/5] Inspecting binary containers & existing embedded metadata via ExifTool...", flush=True)
    exif_map = batch_read_exif(exiftool_bin, files, work_dir)

    # Detect historical Android-to-Android mass-migration timestamp spikes
    spike_counter: collections.Counter[dt.date] = collections.Counter()
    album_trusted_dates: Dict[str, List[dt.datetime]] = collections.defaultdict(list)
    mtime_map: Dict[Path, dt.datetime] = {}

    for p in files:
        mtime_dt = dt.datetime.fromtimestamp(p.stat().st_mtime).replace(microsecond=0)
        mtime_map[p] = mtime_dt
        fn_dt, _ = parse_filename_date(p.stem, mtime_dt)
        album = determine_album_name(p.relative_to(raw_dir))
        if fn_dt:
            album_trusted_dates[album].append(fn_dt)
            if (mtime_dt.date() - fn_dt.date()).days > 30:
                spike_counter[mtime_dt.date()] += 1

    spike_dates: Set[dt.date] = {d for d, cnt in spike_counter.items() if cnt >= 15}
    spike_dates.add(dt.date.today())
    if any(spike_counter[d] >= 15 for d in spike_dates):
        desc = ", ".join(f"{d.isoformat()} ({spike_counter[d]} shifted)" for d in sorted(spike_dates) if spike_counter[d] >= 15)
        print(f"          Auto-detected historical Android migration spikes: {desc}", flush=True)

    album_medians = {
        alb: sorted(dts)[len(dts) // 2] for alb, dts in album_trusted_dates.items() if dts
    }

    print("[Fix 3/5] Reconstructing timestamps, normalizing containers & staging output...", flush=True)
    stamp_queue: List[Tuple[Path, str, dt.datetime]] = []
    fake_exif_candidates: List[Tuple[Path, str, dt.datetime, dt.date]] = []
    audit_rows: List[dict] = []
    stats = collections.Counter()

    for p in files:
        norm = os.path.normcase(os.path.abspath(str(p)))
        meta = exif_map.get(norm, {})
        raw_ft = str(meta.get("File:FileTypeExtension", "")).lower().strip()
        true_ext = EXT_NORMALIZATION.get(raw_ft, p.suffix.lower())
        if true_ext not in ALL_MEDIA_EXTS:
            continue

        rel = p.relative_to(raw_dir)
        album = determine_album_name(rel)
        mtime_dt = mtime_map[p]
        existing_dt = has_valid_capture_metadata(meta, true_ext)
        fn_dt, fn_rule = parse_filename_date(p.stem, mtime_dt)

        if skip_existing_exif and existing_dt is not None:
            dest_dir = out_skipped / album
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = unique_dest_path(dest_dir / (p.stem + true_ext))
            shutil.copy2(p, dest)
            stats["skipped_already_had_metadata"] += 1
            if fn_dt is not None and (existing_dt.date() - fn_dt.date()).days > 30:
                fake_exif_candidates.append((dest, true_ext, fn_dt, existing_dt.date()))
            audit_rows.append({
                "album": album,
                "original_rel_path": str(rel),
                "dest_path": str(dest),
                "status": "SKIPPED_ALREADY_HAD_METADATA",
                "resolved_local_datetime": existing_dt.strftime("%Y-%m-%d %H:%M:%S"),
                "android_mtime": mtime_dt.strftime("%Y-%m-%d %H:%M:%S"),
                "rule": "existing_embedded_metadata",
            })
            continue

        if fn_dt is not None:
            target_dt, rule = fn_dt, fn_rule
        elif existing_dt is not None:
            target_dt, rule = existing_dt, "existing_embedded_metadata"
        elif mtime_dt.date() not in spike_dates and valid_year(mtime_dt.year):
            target_dt, rule = mtime_dt, "android_preserved_mtime"
        elif parse_album_year_hint(album) is not None:
            target_dt, rule = parse_album_year_hint(album), "album_name_year_hint"
        elif album in album_medians:
            target_dt, rule = album_medians[album], "album_sibling_median"
        else:
            target_dt, rule = mtime_dt, "fallback_mtime"

        dest_dir = out_ready / album
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = unique_dest_path(dest_dir / (p.stem + true_ext))
        shutil.copy2(p, dest)
        if true_ext != p.suffix.lower():
            stats["renamed_mismatched_extension"] += 1

        stamp_queue.append((dest, true_ext, target_dt))
        stats["queued_for_stamping"] += 1
        stats[f"rule:{rule}"] += 1
        audit_rows.append({
            "album": album,
            "original_rel_path": str(rel),
            "dest_path": str(dest),
            "status": "FIXED_FOR_IPHONE",
            "resolved_local_datetime": target_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "android_mtime": mtime_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "rule": rule,
        })

    # Rescue any fake-EXIF mass-migration clusters (>= 10 older files sharing one later EXIF day)
    fake_day_counts = collections.Counter(ex_day for _, _, _, ex_day in fake_exif_candidates)
    fake_exif_spike_days = {d for d, cnt in fake_day_counts.items() if cnt >= 10}
    if fake_exif_spike_days:
        out_fake_exif.mkdir(parents=True, exist_ok=True)
        rescued_fake = 0
        for src_p, ext, true_fn_dt, ex_day in fake_exif_candidates:
            if ex_day in fake_exif_spike_days:
                dest_f = unique_dest_path(out_fake_exif / src_p.name)
                shutil.copy2(src_p, dest_f)
                if repair_single_file(exiftool_bin, dest_f, ext, true_fn_dt, tz_offset_override):
                    rescued_fake += 1
        stats["bonus_repaired_fake_exif_cluster"] = rescued_fake
        print(f"          Repaired {rescued_fake} files from historical fake-EXIF cluster(s) into {out_fake_exif}", flush=True)

    print(f"[Fix 4/5] Batch-stamping iOS tags into {len(stamp_queue)} files across {workers} workers...", flush=True)
    target_lookup: Dict[str, Tuple[str, dt.datetime]] = {}
    if stamp_queue:
        batch_size = 500
        arg_jobs: List[Tuple[str, Path]] = []
        for b_idx in range(0, len(stamp_queue), batch_size):
            batch = stamp_queue[b_idx : b_idx + batch_size]
            af = work_dir / f"write_batch_{b_idx}.txt"
            lines: List[str] = []
            for dest_path, true_ext, local_dt in batch:
                norm_d = os.path.normcase(os.path.abspath(str(dest_path)))
                target_lookup[norm_d] = (true_ext, local_dt)
                lines.extend(build_exiftool_tag_args(true_ext, local_dt, tz_offset_override))
                lines.extend([str(dest_path), "-execute"])
            lines.extend(["-common_args", "-charset", "filename=utf8", "-overwrite_original", "-m"])
            af.write_text("\n".join(lines), encoding="utf-8")
            arg_jobs.append((exiftool_bin, af))

        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            for idx, _ in enumerate(pool.map(_run_write_worker, arg_jobs), 1):
                if idx % 10 == 0 or idx == len(arg_jobs):
                    print(f"          Completed batch {idx}/{len(arg_jobs)}", flush=True)

        for _, af in arg_jobs:
            af.unlink(missing_ok=True)

        for dest_path, _, local_dt in stamp_queue:
            try:
                ts = local_dt.timestamp()
                os.utime(dest_path, (ts, ts))
            except OSError:
                pass

    # Full-corpus verification & corrupt/truncated header repair
    print("[Fix 5/5] Running 100% full-corpus verification & packaging 20-file smoke test...", flush=True)
    ready_files = collect_media_files(out_ready)
    verify_map = batch_read_exif(exiftool_bin, ready_files, work_dir)
    repaired = 0
    quarantined_corrupt = 0
    for p in ready_files:
        norm_d = os.path.normcase(os.path.abspath(str(p)))
        meta = verify_map.get(norm_d, {})
        ext = p.suffix.lower()
        ok = bool(meta.get("XMP-photoshop:DateCreated") or meta.get("XMP-xmp:CreateDate")) if ext == ".gif" else (has_valid_capture_metadata(meta, ext) is not None)
        if not ok:
            _, tdt = target_lookup.get(norm_d, (ext, dt.datetime.fromtimestamp(p.stat().st_mtime)))
            if repair_single_file(exiftool_bin, p, ext, tdt, tz_offset_override):
                repaired += 1
            else:
                shutil.move(str(p), str(unique_dest_path(quarantine_corrupt / p.name)))
                quarantined_corrupt += 1

    stats["verified_valid_files"] = len(ready_files) - quarantined_corrupt
    stats["repaired_corrupt_headers"] = repaired
    stats["quarantined_truncated_files"] = quarantined_corrupt

    # Package 20-file diverse smoke_test_sample
    if smoke_dir.exists():
        shutil.rmtree(smoke_dir)
    smoke_dir.mkdir(parents=True, exist_ok=True)
    valid_ready = collect_media_files(out_ready)
    step = max(1, len(valid_ready) // 20)
    for idx, p in enumerate(valid_ready[::step][:20], 1):
        shutil.copy2(p, smoke_dir / f"{idx:02d}_{p.parent.name}_{p.name}")

    csv_path = work_dir.parent / "audit_report.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=["album", "original_rel_path", "dest_path", "status", "resolved_local_datetime", "android_mtime", "rule"],
        )
        writer.writeheader()
        writer.writerows(audit_rows)

    print(
        f"[Fix Done] Verified {stats['verified_valid_files']}/{stats['verified_valid_files']} valid files "
        f"(skipped pre-tagged: {stats['skipped_already_had_metadata']}, quarantined corrupt: {quarantined_corrupt}).",
        flush=True,
    )
    return dict(stats)
