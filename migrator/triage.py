"""
Local Computer-Vision & 64-Bit Perceptual Hash (`dHash`) Junk & Duplicate Triage
--------------------------------------------------------------------------------
Non-destructively separates duplicates, phone UI/receipt/chat screenshots,
documents/slides, memes/flyers, reaction GIFs, and tiny low-res thumbnails into
`review_quarantine/<Category>/`, keeping curated personal trip albums intact.
"""

from __future__ import annotations

import collections
import concurrent.futures
import json
import os
import shutil
import time
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import cv2
import numpy as np
from PIL import Image, ImageOps

from .gallery import generate_review_html


IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".3gp"}
DEFAULT_PROTECTED_FOLDERS = {
    "quik",
    "photo editor",
    "picsart",
    "collage_maker",
    "picsplay",
    "snapchat",
    "whatsapp video notes",
}

_FACE_CASCADE = None


def _get_face_cascade():
    global _FACE_CASCADE
    if _FACE_CASCADE is None:
        xml = os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_alt2.xml")
        if not os.path.exists(xml):
            xml = os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml")
        _FACE_CASCADE = cv2.CascadeClassifier(xml)
    return _FACE_CASCADE


def compute_dhash_64(gray_small_9x8: np.ndarray) -> int:
    bits = (gray_small_9x8[:, 1:] > gray_small_9x8[:, :-1]).flatten()
    val = 0
    for b in bits:
        val = (val << 1) | int(b)
    return val


def _analyze_worker(task: Tuple[str, str, int]) -> dict:
    path_str, album, prio = task
    p = Path(path_str)
    ext = p.suffix.lower()
    try:
        file_size = p.stat().st_size
    except OSError:
        return {"path": path_str, "album": album, "prio": prio, "error": True}

    res = {
        "path": path_str,
        "album": album,
        "prio": prio,
        "ext": ext,
        "size": file_size,
        "w": 0,
        "h": 0,
        "dhash": None,
        "faces": 0,
        "flat_ratio": 0.0,
        "paper_ratio": 0.0,
        "edge_density": 0.0,
        "meme_bars": False,
        "error": False,
    }

    if ext == ".gif" or album == "WhatsApp Animated Gifs":
        return res

    if ext in VIDEO_EXTS:
        if prio == 2:
            cap = cv2.VideoCapture(path_str)
            if cap.isOpened():
                res["w"] = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
                res["h"] = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
                fc = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0
                if fc > 4:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, min(int(fc // 2), 60))
                ok, frame = cap.read()
                if ok and frame is not None:
                    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                    res["dhash"] = compute_dhash_64(cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA))
                cap.release()
        return res

    if ext not in IMAGE_EXTS:
        return res

    try:
        with Image.open(p) as im:
            orig_w, orig_h = im.size
            orient = 1
            try:
                ex = im.getexif()
                if ex:
                    orient = ex.get(274, 1)
            except Exception:
                pass
            res["w"], res["h"] = (orig_h, orig_w) if orient in (5, 6, 7, 8) else (orig_w, orig_h)

            im.draft("RGB", (512, 512))
            if orient != 1:
                im = ImageOps.exif_transpose(im)
            im_rgb = im.convert("RGB")

            im_gray_9x8 = im_rgb.convert("L").resize((9, 8), Image.Resampling.BILINEAR)
            res["dhash"] = compute_dhash_64(np.asarray(im_gray_9x8, dtype=np.uint8))

            if prio < 2:
                return res

            cur_w, cur_h = im_rgb.size
            scale = min(1.0, 480.0 / max(1, max(cur_w, cur_h)))
            nw, nh = max(16, int(cur_w * scale)), max(16, int(cur_h * scale))
            arr_rgb = np.asarray(im_rgb.resize((nw, nh), Image.Resampling.BILINEAR), dtype=np.uint8)
            gray = cv2.cvtColor(arr_rgb, cv2.COLOR_RGB2GRAY)

            faces = _get_face_cascade().detectMultiScale(gray, scaleFactor=1.15, minNeighbors=5, minSize=(28, 28))
            res["faces"] = len(faces)

            gx = np.abs(gray[:, 1:].astype(np.int16) - gray[:, :-1].astype(np.int16))
            gy = np.abs(gray[1:, :].astype(np.int16) - gray[:-1, :].astype(np.int16))
            res["flat_ratio"] = 0.5 * (float(np.mean(gx <= 1)) + float(np.mean(gy <= 1)))

            hsv = cv2.cvtColor(arr_rgb, cv2.COLOR_RGB2HSV)
            res["paper_ratio"] = float(np.mean((hsv[:, :, 1] < 26) & (hsv[:, :, 2] > 180)))
            res["edge_density"] = float(np.mean(cv2.Canny(gray, 90, 200) > 0))

            band_h = max(8, int(nh * 0.12))
            top_b, bot_b = gray[:band_h, :], gray[-band_h:, :]
            top_w = float(np.mean(top_b > 242)) > 0.78 and float(np.mean(top_b < 80)) > 0.015
            bot_w = float(np.mean(bot_b > 242)) > 0.78 and float(np.mean(bot_b < 80)) > 0.015
            top_k = float(np.mean(top_b < 14)) > 0.78 and float(np.mean(top_b > 180)) > 0.015
            bot_k = float(np.mean(bot_b < 14)) > 0.78 and float(np.mean(bot_b > 180)) > 0.015
            res["meme_bars"] = bool(top_w or bot_w or (top_k and bot_k))
    except Exception:
        res["error"] = True

    return res


def classify_bulk_item(info: dict) -> Optional[Tuple[str, str]]:
    album, ext, sz = info["album"], info["ext"], info["size"]
    w, h = info["w"], info["h"]
    faces, flat_r, paper_r, edge_d, meme_bars = (
        info["faces"],
        info["flat_ratio"],
        info["paper_ratio"],
        info["edge_density"],
        info["meme_bars"],
    )

    if ext == ".gif" or album == "WhatsApp Animated Gifs":
        return "06_Reaction_GIFs", "Animated GIF / WhatsApp reaction GIF"

    if ext in VIDEO_EXTS:
        mx = max(w, h)
        if (w > 0 and mx <= 420) or (w > 0 and w == h and sz < 1_500_000) or sz < 180 * 1024:
            return "07_Tiny_LowRes_and_MemeClips", f"Low-res / square meme video clip ({w}x{h}, {sz // 1024} KB)"
        return None

    if w == 0 or h == 0:
        return None

    mx, mn = max(w, h), max(1, min(w, h))
    aspect = mx / mn

    is_phone_screenshot = (album.lower() in ("screenshots", "screen recordings")) or (aspect >= 1.92)
    if is_phone_screenshot:
        if faces > 0:
            return "03_Screenshots_With_People", f"Phone screenshot ({w}x{h}) with {faces} detected face(s)"
        return "02_Screenshots_UI_Receipts_Chats", f"Phone UI / chat / receipt screenshot ({w}x{h}, zero faces)"

    if faces == 0 and (sz < 30 * 1024 or mx <= 450):
        return "07_Tiny_LowRes_and_MemeClips", f"Tiny / low-res thumbnail ({w}x{h}, {sz // 1024} KB)"

    if faces == 0:
        if (paper_r >= 0.65 and edge_d >= 0.035) or (flat_r >= 0.68 and paper_r >= 0.38):
            return "04_Documents_Slides_and_Receipts", f"Document / slide / receipt page (paper={paper_r:.2f})"
        if meme_bars and (flat_r >= 0.38 or edge_d >= 0.04):
            return "05_Memes_and_Graphic_Forwards", "Meme caption banner detected (zero faces)"
        if flat_r >= 0.62 and edge_d >= 0.05:
            return "05_Memes_and_Graphic_Forwards", f"Flat-color digital graphic / flyer / meme (flat={flat_r:.2f})"
        if w == h and w <= 1080 and sz < 80 * 1024 and flat_r >= 0.42:
            return "05_Memes_and_Graphic_Forwards", f"Compressed square graphic / meme ({w}x{h}, {sz // 1024} KB)"

    return None


def _unique_q_dest(dest: Path) -> Path:
    if not dest.exists():
        return dest
    i = 1
    while True:
        c = dest.with_name(f"{dest.stem}__q{i}{dest.suffix}")
        if not c.exists():
            return c
        i += 1


def run_junk_triage(
    ready_dir: Path,
    skipped_dir: Path,
    quar_dir: Path,
    out_html: Path,
    protected_albums: Optional[Set[str]] = None,
    workers: Optional[int] = None,
) -> dict:
    t0 = time.time()
    quar_dir.mkdir(parents=True, exist_ok=True)
    (quar_dir / "RESCUE_TO_IPHONE").mkdir(parents=True, exist_ok=True)

    prot_lower = set(DEFAULT_PROTECTED_FOLDERS)
    if protected_albums:
        prot_lower.update(a.lower() for a in protected_albums)

    tasks: List[Tuple[str, str, int]] = []
    if skipped_dir.exists():
        for p in sorted(skipped_dir.rglob("*")):
            if p.is_file():
                tasks.append((str(p), p.relative_to(skipped_dir).parts[0], 0))

    for p in sorted(ready_dir.rglob("*")):
        if p.is_file():
            alb = p.relative_to(ready_dir).parts[0]
            prio = 1 if alb.lower() in prot_lower else 2
            tasks.append((str(p), alb, prio))

    num_workers = workers or min(8, max(2, os.cpu_count() or 4))
    print(f"[Clean 1/3] Analyzing {len(tasks)} media files across {num_workers} CPU cores...", flush=True)
    results: List[dict] = []
    with concurrent.futures.ProcessPoolExecutor(max_workers=num_workers) as pool:
        for idx, r in enumerate(pool.map(_analyze_worker, tasks, chunksize=64), 1):
            results.append(r)
            if idx % 4000 == 0 or idx == len(tasks):
                print(f"            Processed {idx}/{len(tasks)} files ({time.time() - t0:.1f}s)", flush=True)

    results.sort(key=lambda x: (x.get("prio", 9), -(x.get("w", 0) * x.get("h", 0)), -x.get("size", 0), x["path"]))

    print("[Clean 2/3] Running 64-bit perceptual dHash deduplication...", flush=True)
    buckets: Dict[Tuple[int, int], List[dict]] = collections.defaultdict(list)
    duplicates_map: Dict[str, Tuple[str, int]] = {}

    for info in results:
        if info.get("error") or info.get("dhash") is None:
            continue
        dh = info["dhash"]
        bits_set = dh.bit_count()
        if bits_set < 6 or bits_set > 58:
            continue

        is_vid = info["ext"] in VIDEO_EXTS
        w, h = info["w"], info["h"]
        aspect = (w / h) if (w > 0 and h > 0) else 0.0
        chunks = [(0, (dh >> 48) & 0xFFFF), (1, (dh >> 32) & 0xFFFF), (2, (dh >> 16) & 0xFFFF), (3, dh & 0xFFFF)]

        matched_master = None
        matched_dist = 99
        seen: Set[str] = set()
        for ck in chunks:
            for cand in buckets.get(ck, ()):
                cp = cand["path"]
                if cp in seen:
                    continue
                seen.add(cp)
                if (cand["ext"] in VIDEO_EXTS) != is_vid:
                    continue
                dist = (dh ^ cand["dhash"]).bit_count()
                if dist <= 2:
                    cw, ch = cand["w"], cand["h"]
                    c_asp = (cw / ch) if (cw > 0 and ch > 0) else 0.0
                    if aspect > 0 and c_asp > 0 and abs(aspect - c_asp) > 0.04:
                        continue
                    matched_master, matched_dist = cand, dist
                    break
            if matched_master is not None:
                break

        if matched_master is not None and info["prio"] >= 1:
            if info["prio"] == 1 and matched_master["album"] != info["album"]:
                for ck in chunks:
                    buckets[ck].append(info)
            else:
                duplicates_map[info["path"]] = (matched_master["path"], matched_dist)
        else:
            for ck in chunks:
                buckets[ck].append(info)

    manifest: List[dict] = []
    cat_counts: collections.Counter[str] = collections.Counter()
    cat_bytes: collections.Counter[str] = collections.Counter()
    kept_count = 0
    kept_bytes = 0

    for info in results:
        if info.get("prio") == 0:
            continue
        p = Path(info["path"])
        if not p.exists():
            continue
        rel_ready = p.relative_to(ready_dir)
        decision: Optional[Tuple[str, str]] = None
        dup_of = ""

        if info["path"] in duplicates_map:
            mp, dist = duplicates_map[info["path"]]
            decision = ("01_Visual_Duplicates", f"Visual duplicate (dHash dist={dist}) of {Path(mp).parent.name}/{Path(mp).name}")
            dup_of = mp
        elif info["prio"] == 2:
            decision = classify_bulk_item(info)

        if decision is None:
            kept_count += 1
            kept_bytes += info.get("size", 0)
            continue

        cat_folder, reason = decision
        dest_dir = quar_dir / cat_folder / info["album"]
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_path = _unique_q_dest(dest_dir / p.name)
        shutil.move(str(p), str(dest_path))

        sz = info.get("size", 0)
        cat_counts[cat_folder] += 1
        cat_bytes[cat_folder] += sz
        manifest.append({
            "category": cat_folder,
            "album": info["album"],
            "filename": p.name,
            "quarantine_path": str(dest_path),
            "quarantine_rel": str(dest_path.relative_to(quar_dir)),
            "original_ready_rel": str(rel_ready),
            "size_bytes": sz,
            "width": info.get("w", 0),
            "height": info.get("h", 0),
            "reason": reason,
            "duplicate_of": dup_of,
        })

    for alb_dir in list(ready_dir.iterdir()):
        if alb_dir.is_dir() and not any(alb_dir.rglob("*")):
            alb_dir.rmdir()

    (quar_dir / "restore_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    summary = {
        "kept_in_ready_for_iphone_count": kept_count,
        "kept_in_ready_for_iphone_gb": round(kept_bytes / (1024**3), 2),
        "quarantined_total_count": sum(cat_counts.values()),
        "quarantined_total_gb": round(sum(cat_bytes.values()) / (1024**3), 2),
        "categories": {
            k: {"count": cat_counts[k], "size_mb": round(cat_bytes[k] / (1024**2), 1)}
            for k in sorted(cat_counts)
        },
    }
    (quar_dir / "triage_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print("[Clean 3/3] Generating interactive visual browser gallery...", flush=True)
    generate_review_html(quar_dir, out_html)

    print(f"[Clean Done] Clean kept: {kept_count} files ({summary['kept_in_ready_for_iphone_gb']} GB) | "
          f"Quarantined: {summary['quarantined_total_count']} files ({summary['quarantined_total_gb']} GB)", flush=True)
    return summary


def restore_quarantined_items(
    ready_dir: Path,
    quar_dir: Path,
    out_html: Path,
    from_rescue_folder: bool = False,
    category: Optional[str] = None,
    list_file: Optional[Path] = None,
    restore_all: bool = False,
) -> int:
    manifest_path = quar_dir / "restore_manifest.json"
    if not manifest_path.exists():
        print("No restore_manifest.json found in quarantine folder.")
        return 0

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    by_filename = {entry["filename"]: entry for entry in manifest}
    restored = 0

    if from_rescue_folder:
        rescue_box = quar_dir / "RESCUE_TO_IPHONE"
        rescued_paths: Set[str] = set()
        for p in list(rescue_box.rglob("*")):
            if not p.is_file():
                continue
            clean_name = p.name.split("__q")[0] + p.suffix if "__q" in p.stem else p.name
            entry = by_filename.get(p.name) or by_filename.get(clean_name)
            dest = (ready_dir / entry["original_ready_rel"]) if entry else (ready_dir / "Rescued" / clean_name)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(p), str(dest))
            if entry:
                rescued_paths.add(entry["quarantine_path"])
            restored += 1
        manifest = [e for e in manifest if e["quarantine_path"] not in rescued_paths]
    else:
        selected_rels: Set[str] = set()
        if list_file and list_file.exists():
            selected_rels = {ln.strip().replace("/", os.sep).replace("\\", os.sep) for ln in list_file.read_text(encoding="utf-8").splitlines() if ln.strip()}

        remaining = []
        for entry in manifest:
            q_path = Path(entry["quarantine_path"])
            q_rel_norm = entry["quarantine_rel"].replace("/", os.sep).replace("\\", os.sep)
            match = restore_all or (category and entry["category"] == category) or (q_rel_norm in selected_rels)
            if match and q_path.exists():
                dest = ready_dir / entry["original_ready_rel"]
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(q_path), str(dest))
                restored += 1
            else:
                remaining.append(entry)
        manifest = remaining

    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    generate_review_html(quar_dir, out_html)
    print(f"[Restore] Moved {restored} files back into {ready_dir}.")
    return restored
