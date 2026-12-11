"""
High-Speed ADB Tar-Stream Media Extractor for Any Android Phone
---------------------------------------------------------------
Streams media folders directly from Android's toybox `tar` over `adb exec-out`
to achieve full USB 3.x throughput while preserving exact POSIX `mtime` and
automatically deduplicating legacy `/sdcard/WhatsApp` folders left behind by
Smart Switch or older Android migrations.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tarfile
import time
from pathlib import Path
from typing import List, Optional, Set, Tuple

from .dates import ALL_MEDIA_EXTS


def adb_shell(adb: str, cmd: str) -> str:
    proc = subprocess.run(
        [adb, "shell", cmd],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise RuntimeError(f"adb shell failed ({proc.returncode}): {proc.stderr.strip()}")
    return proc.stdout


def ensure_adb_authorized(adb: str, retries: int = 10) -> str:
    """Start ADB server and verify an authorized Android device is connected."""
    subprocess.run([adb, "start-server"], check=True)
    for attempt in range(retries):
        time.sleep(2 if attempt == 0 else 3)
        proc = subprocess.run([adb, "devices"], capture_output=True, text=True, check=True)
        lines = [ln.strip() for ln in proc.stdout.splitlines()[1:] if ln.strip()]
        for ln in lines:
            parts = ln.split()
            if len(parts) >= 2:
                serial, state = parts[0], parts[1]
                if state == "device":
                    return serial
                if state in ("unauthorized", "authorizing"):
                    print(
                        f"  [ADB] Waiting for USB Debugging authorization on phone ({serial}: {state})...\n"
                        "        -> Unlock your Android phone, check 'Always allow from this computer', and tap 'Allow'.",
                        flush=True,
                    )
        if not lines:
            print(
                "  [ADB] No Android device detected yet. Ensure USB cable is connected and\n"
                "        Settings -> Developer Options -> USB Debugging is enabled.",
                flush=True,
            )
    raise RuntimeError("No authorized Android device found over ADB.")


def list_remote_entries(adb: str, remote_dir: str) -> List[Tuple[str, bool]]:
    script = (
        f'if [ -d "{remote_dir}" ]; then '
        f'for f in "{remote_dir}"/* "{remote_dir}"/.*; do '
        f'[ -e "$f" ] || continue; '
        f'b=$(basename "$f"); '
        f'[ "$b" = "." ] || [ "$b" = ".." ] && continue; '
        f'if [ -d "$f" ]; then echo "D|$b"; else echo "F|$b"; fi; '
        f'done; fi'
    )
    out = adb_shell(adb, script)
    items: List[Tuple[str, bool]] = []
    for line in out.splitlines():
        line = line.strip()
        if "|" in line:
            kind, name = line.split("|", 1)
            items.append((name, kind == "D"))
    return items


def is_media_filename(name: str) -> bool:
    low = name.lower()
    if low.startswith(".") or ".lrv." in low or low.endswith(".lrv"):
        return False
    return Path(name).suffix.lower() in ALL_MEDIA_EXTS


def stream_remote_dir(
    adb: str,
    remote_dir: str,
    local_dir: Path,
    max_depth_1: bool = False,
    include_sent_private: bool = False,
    skip_filenames: Optional[Set[str]] = None,
) -> Tuple[int, int]:
    """Stream files from `remote_dir` via `adb exec-out tar` into `local_dir`."""
    if max_depth_1:
        find_expr = "find . -maxdepth 1 -type f"
    elif include_sent_private:
        find_expr = "find . -not -path '*/.*' -type f"
    else:
        find_expr = (
            "find . "
            "-not -path '*/.*' "
            "-not -path './Sent/*' "
            "-not -path './Private/*' "
            "-type f"
        )

    remote_cmd = f'if [ -d "{remote_dir}" ]; then cd "{remote_dir}" && {find_expr} | tar -cf - -T - 2>/dev/null; fi'
    cmd = [adb, "exec-out", remote_cmd]

    count = 0
    total_bytes = 0
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            with tarfile.open(fileobj=proc.stdout, mode="r|*") as tf:
                for member in tf:
                    if not member.isfile():
                        continue
                    rel_parts = [p for p in Path(member.name).parts if p not in (".", "")]
                    if not rel_parts:
                        continue
                    if any(p.startswith(".") for p in rel_parts):
                        continue
                    if not include_sent_private and any(p in ("Sent", "Private") for p in rel_parts):
                        continue
                    fname = rel_parts[-1]
                    if not is_media_filename(fname):
                        continue
                    if skip_filenames and fname in skip_filenames:
                        continue
                    dest = local_dir / Path(*rel_parts)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    src_f = tf.extractfile(member)
                    if src_f is not None:
                        with dest.open("wb") as out_f:
                            while True:
                                buf = src_f.read(1024 * 1024)
                                if not buf:
                                    break
                                out_f.write(buf)
                                total_bytes += len(buf)
                        try:
                            os.utime(dest, (member.mtime, member.mtime))
                        except OSError:
                            pass
                        count += 1
                        if count % 2500 == 0:
                            print(
                                f"    ... {count} files ({total_bytes / (1024**3):.2f} GB) from {Path(remote_dir).name}",
                                flush=True,
                            )
        except tarfile.ReadError:
            pass
        proc.wait()
    return count, total_bytes


def pull_all_android_media(
    adb: str,
    dest_root: Path,
    include_camera: bool = False,
    include_whatsapp_sent: bool = False,
) -> Set[str]:
    """
    Pulls media folders from the connected Android device into `dest_root`.
    Returns a set of auto-discovered custom DCIM album names (protected from junk quarantine).
    """
    t0 = time.time()
    serial = ensure_adb_authorized(adb)
    print(f"[Pull] Connected to Android device: {serial}", flush=True)
    dest_root.mkdir(parents=True, exist_ok=True)

    grand_files = 0
    grand_bytes = 0
    custom_dcim_albums: Set[str] = set()

    # 1. DCIM
    print("[Pull 1/5] Streaming /sdcard/DCIM...", flush=True)
    c, b = stream_remote_dir(adb, "/sdcard/DCIM", dest_root / "DCIM" / "DCIM_Root", max_depth_1=True)
    grand_files += c
    grand_bytes += b
    for name, is_dir in list_remote_entries(adb, "/sdcard/DCIM"):
        if not is_dir or name.startswith("."):
            continue
        if name.lower() == "camera" and not include_camera:
            print("  -> Skipping DCIM/Camera (already preserved on iPhone; pass --include-camera to include)")
            continue
        c, b = stream_remote_dir(adb, f"/sdcard/DCIM/{name}", dest_root / "DCIM" / name)
        if c:
            print(f"  -> DCIM/{name}: {c} files ({b / (1024**2):.1f} MB)", flush=True)
            grand_files += c
            grand_bytes += b
            if name.lower() not in ("screenshots", "camera", "screen recordings"):
                custom_dcim_albums.add(name)

    # 2. Pictures & Movies
    for root_folder in ("Pictures", "Movies"):
        print(f"[Pull 2/5] Streaming /sdcard/{root_folder}...", flush=True)
        c, b = stream_remote_dir(adb, f"/sdcard/{root_folder}", dest_root / root_folder / root_folder, max_depth_1=True)
        grand_files += c
        grand_bytes += b
        for name, is_dir in list_remote_entries(adb, f"/sdcard/{root_folder}"):
            if not is_dir or name.startswith("."):
                continue
            c, b = stream_remote_dir(adb, f"/sdcard/{root_folder}/{name}", dest_root / root_folder / name)
            if c:
                print(f"  -> {root_folder}/{name}: {c} files ({b / (1024**2):.1f} MB)", flush=True)
                grand_files += c
                grand_bytes += b

    # 3. Modern & Legacy WhatsApp (+ WhatsApp Business)
    print("[Pull 3/5] Streaming WhatsApp Media (with automatic legacy Smart Switch deduplication)...", flush=True)
    seen_wa_files: Set[str] = set()
    wa_roots = [
        "/sdcard/Android/media/com.whatsapp/WhatsApp/Media",
        "/sdcard/Android/media/com.whatsapp.w4b/WhatsApp Business/Media",
        "/sdcard/WhatsApp/Media",
        "/sdcard/WhatsApp Business/Media",
    ]
    wa_Targets = ("WhatsApp Images", "WhatsApp Video", "WhatsApp Animated Gifs", "WhatsApp Video Notes")
    for wa_base in wa_roots:
        is_legacy = not wa_base.startswith("/sdcard/Android/")
        for sub in wa_Targets:
            target_local = dest_root / "WhatsApp" / sub
            c, b = stream_remote_dir(
                adb,
                f"{wa_base}/{sub}",
                target_local,
                max_depth_1=(sub != "WhatsApp Video Notes" and not include_whatsapp_sent),
                include_sent_private=include_whatsapp_sent,
                skip_filenames=seen_wa_files if is_legacy else None,
            )
            if c:
                lbl = f"{sub} (legacy unique)" if is_legacy else sub
                print(f"  -> {lbl}: {c} files ({b / (1024**2):.1f} MB)", flush=True)
                grand_files += c
                grand_bytes += b
                for p in target_local.rglob("*"):
                    if p.is_file():
                        seen_wa_files.add(p.name)

    # 4. Telegram, Snapchat & common root creative folders
    print("[Pull 4/5] Checking Telegram, Snapchat & extra app media folders...", flush=True)
    extra_candidates = [
        ("/sdcard/Android/media/org.telegram.messenger/Telegram/Telegram Images", "Telegram Images"),
        ("/sdcard/Android/media/org.telegram.messenger/Telegram/Telegram Video", "Telegram Video"),
        ("/sdcard/Android/data/org.telegram.messenger/files/Telegram/Telegram Images", "Telegram Images"),
        ("/sdcard/Android/data/org.telegram.messenger/files/Telegram/Telegram Video", "Telegram Video"),
        ("/sdcard/Telegram/Telegram Images", "Telegram Images"),
        ("/sdcard/Telegram/Telegram Video", "Telegram Video"),
        ("/sdcard/Snapchat", "Snapchat"),
        ("/sdcard/Instagram", "Instagram"),
        ("/sdcard/collage_maker", "collage_maker"),
        ("/sdcard/picsPlay", "picsPlay"),
    ]
    for remote_p, album_lbl in extra_candidates:
        c, b = stream_remote_dir(adb, remote_p, dest_root / "Apps" / album_lbl)
        if c:
            print(f"  -> {album_lbl}: {c} files ({b / (1024**2):.1f} MB)", flush=True)
            grand_files += c
            grand_bytes += b

    # 5. Download (top-level media + any unzipped photo subfolders)
    print("[Pull 5/5] Streaming image & video files from /sdcard/Download...", flush=True)
    c, b = stream_remote_dir(adb, "/sdcard/Download", dest_root / "Download" / "Download", max_depth_1=True)
    if c:
        print(f"  -> Download (root): {c} media files ({b / (1024**2):.1f} MB)", flush=True)
        grand_files += c
        grand_bytes += b
    for name, is_dir in list_remote_entries(adb, "/sdcard/Download"):
        if not is_dir or name.startswith("."):
            continue
        c, b = stream_remote_dir(adb, f"/sdcard/Download/{name}", dest_root / "Download" / name)
        if c:
            print(f"  -> Download/{name}: {c} media files ({b / (1024**2):.1f} MB)", flush=True)
            grand_files += c
            grand_bytes += b

    print(
        f"[Pull Done] Extracted {grand_files} media files ({grand_bytes / (1024**3):.2f} GB) in {time.time() - t0:.1f}s.",
        flush=True,
    )
    return custom_dcim_albums
