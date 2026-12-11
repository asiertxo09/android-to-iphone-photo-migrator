# Android → iPhone Photo Metadata Migrator & Smart Cleaner

[![License: PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/License-Non--Commercial%20(PolyForm--NC)-orange.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](pyproject.toml)

A **single-command, 100% local toolkit** (free for personal & non-commercial use) for anyone migrating from Android to iPhone who hit the classic **Apple Photos "everything landed on today's transfer date" bug** — plus an optional local Computer-Vision cleaner that filters years of WhatsApp clutter before it touches your new iPhone.

---

## Why Standard Transfers (and Basic `FileModifyDate` Scripts) Fail

1. **Apple Photos ignores filesystem timestamps:** When you migrate via *Move to iOS*, USB drive, or cloud upload, iOS only reads **embedded binary metadata** (`EXIF:DateTimeOriginal` for images; UTC `QuickTime:CreateDate` + timezone-aware `Keys:CreationDate` for MP4/MOV videos). Photos from **WhatsApp, Telegram, Screenshots, Instagram, and Downloads** have no EXIF tags (or zeroed `0000:00:00` MP4 atoms), so iOS dumps thousands of old memories onto **today's date**.
2. **The Smart Switch `FileModifyDate` trap:** Most tutorials suggest running `exiftool "-DateTimeOriginal<FileModifyDate"`. **Don't!** If you ever switched Android phones in the past (e.g. via Samsung Smart Switch or a WhatsApp restore), Android reset the filesystem `mtime` of older files (like `IMG-20170724-WA0046.jpg`) to that past migration day (`2021` or `2024`). Copying `FileModifyDate` puts years of photos into the wrong year.
3. **Misnamed containers & duplicate legacy folders:** WhatsApp frequently saves `WEBP` or `PNG` data with a `.jpg` extension (causing ExifTool writes to fail unless normalized first), and Smart Switch often leaves a duplicate legacy `/sdcard/WhatsApp` folder alongside `/sdcard/Android/media/com.whatsapp`, doubling your apparent photo count.

---

## What This Tool Does (in One Command)

1. **High-Speed ADB Tar-Stream Extraction** — Streams non-camera folders over USB (`adb exec-out tar`) at full USB 3.x speed while preserving POSIX `mtime`, skipping `.thumbnails` & GoPro `.LRV` proxies, and automatically deduplicating legacy `/sdcard/WhatsApp` folders. *(Already deleted the broken-date photos from your iPhone after Move to iOS? By default, pre-tagged camera files are separated automatically so you get **zero duplicates**!)*
2. **Smart Timestamp Reconstruction & Historical Migration Repair** — Recovers true dates in strict priority order:
   * Full filename timestamps (`20180327_161630.jpg`, `Screenshot_20240512-143022.png`)
   * WhatsApp date + exact `WAxxxx` burst sequence ordering (`IMG-20170724-WA0046.jpg`, `VID-...`, `null-...-WAxxxx`) so same-day chat bursts stay in exact conversation order
   * 13-digit ms & 10-digit s Unix epochs (`img_1_1655662696890.jpg`)
   * Automatic **historical Android mass-migration spike detection** (rescues dateless album files whose `mtime` was wiped during a past phone switch using album year hints & sibling medians)
3. **Parallel Apple-Photos Metadata Stamping & 100% Verification** — Normalizes misnamed extensions, repairs corrupt legacy APP1/IFD0 EXIF headers, writes iOS-native `EXIF:DateTimeOriginal` + `OffsetTimeOriginal`, `PNG:CreationTime`, `XMP:DateCreated`, and UTC `QuickTime:CreateDate` + `Keys:CreationDate`, verifies 100% of output files, and builds a 20-file `smoke_test_sample/` folder.
4. **Local Computer-Vision & Perceptual `dHash` Junk Quarantine** *(100% offline, non-destructive)* — Protects your custom `DCIM` trip albums while moving visual duplicates, Bizum/receipt/chat screenshots (separating screenshots with human faces!), photographed documents/slides, memes/flyers, and reaction GIFs into `review_quarantine/` with an interactive **`cleanup_review.html`** browser gallery and 1-command rescue.

---

## Single-Command Quick Start

### Prerequisites on Your Android Phone
1. Enable **USB Debugging**: *Settings → About phone → Software information → tap **Build number** 7 times → back to Settings → Developer options → toggle ON **USB debugging***.
2. Plug your Android phone into your computer via USB, unlock the screen, check **"Always allow from this computer"**, and tap **Allow** when prompted.

### Run on Windows (PowerShell)
Auto-installs `adb`, `exiftool`, Python `.venv`, and runs the entire pipeline:
```powershell
git clone https://github.com/asiertxo09/android-to-iphone-photo-migrator.git
cd android-to-iphone-photo-migrator
.\run.ps1
```

### Run on macOS / Linux
Auto-installs `adb` & `exiftool` (via Homebrew or `apt`), sets up `.venv`, and runs the pipeline:
```bash
git clone https://github.com/asiertxo09/android-to-iphone-photo-migrator.git
cd android-to-iphone-photo-migrator
chmod +x run.sh
./run.sh
```

*(Already copied your Android folders or Google Takeout onto your computer? Point directly to that folder without ADB:)*
```powershell
.\run.ps1 --input-dir "D:\MyAndroidBackup"
```

---

## Output Workspace Layout

Everything is generated inside `./migration_workspace/`:

| Folder / File | Purpose |
| :--- | :--- |
| `ready_for_iphone/<Album>/` | **Clean, 100% verified, iOS-timestamped photos & videos** ready to import into your iPhone! |
| `smoke_test_sample/` | **20 diverse sample files** — import these first in 10 seconds to verify historical dates on your iPhone. |
| `cleanup_review.html` | **Interactive visual browser dashboard** to inspect quarantined screenshots, memes, documents & side-by-side duplicates. |
| `review_quarantine/<Category>/` | Flagged clutter saved safely on your computer (excluded from `ready_for_iphone/`). |
| `skipped_already_on_iphone/` | Files outside `DCIM/Camera` that *already* had valid capture metadata (separated to avoid duplicating photos that survived *Move to iOS*). Pass `--include-existing-exif` if doing a fresh migration from scratch. |
| `staging/audit_report.csv` | File-by-file audit log showing the exact timestamp rule applied to every item. |

### Rescuing Quarantined Items
* **From the browser gallery (`cleanup_review.html`)**: Check **Keep / Rescue** on any photos → click **Download Rescue List (`rescue_selected.txt`)** → run:
  ```powershell
  .\run.ps1 --restore-list rescue_selected.txt
  ```
* **Or via File Explorer / Finder**: Drag any keepers into `migration_workspace/review_quarantine/RESCUE_TO_IPHONE/` and run:
  ```powershell
  .\run.ps1 --restore-from-folder
  ```

---

## Best Way to Import `ready_for_iphone/` onto Your iPhone

> **Warning:** Avoid Apple Devices / iTunes *"Sync Photos from folder"*! Folder-sync creates locked `"From My PC / Mac"` albums that **cannot be deleted on the iPhone** and conflict with iCloud Photos. Always import directly into the **native iPhone Camera Roll**:

1. **PhotoSync** *(Recommended for 15,000+ files + automatic iOS Album creation)* — Drag the album folders inside `ready_for_iphone/` onto PhotoSync Companion (over 5/6 GHz Wi-Fi or iPhone USB-C Personal Hotspot) with *"Create Albums from Subfolders"* enabled.
2. **LocalSend** *(100% free & open-source)* — Send straight into the iOS Camera Roll over local Wi-Fi / USB Hotspot in batches of ~2,500 files.
3. **iCloud for Windows / macOS Photos.app** — Drop `ready_for_iphone/` into `iCloud Photos\Uploads` (Windows) or `Photos.app` (Mac) for unattended background cloud sync.

---

## CLI Options Reference

```text
python migrate.py --help

  --workspace PATH           Output workspace directory (default: ./migration_workspace)
  --input-dir PATH           Process an existing local folder instead of pulling via ADB
  --skip-pull                Reuse files already pulled in <workspace>/staging/raw
  --include-camera           Also pull DCIM/Camera (for fresh migrations without Move to iOS)
  --include-existing-exif    Keep pre-tagged EXIF files in ready_for_iphone instead of separating them
  --include-whatsapp-sent    Also pull WhatsApp Sent/Private subfolders
  --no-clean                 Skip Computer-Vision junk & perceptual duplicate quarantine
  --protect-albums NAME ...  Extra album folder names to protect from junk quarantine
  --tz-offset +HH:MM         Override UTC offset (defaults to OS local timezone + historical DST)
  --workers N                Parallel ExifTool / CPU workers (default: 6)
  --restore-from-folder      Restore files dragged into review_quarantine/RESCUE_TO_IPHONE
  --restore-category NAME    Restore an entire quarantine category folder
  --restore-list FILE        Restore files exported in rescue_selected.txt
  --restore-all              Undo all quarantine moves
```

---

## License (Non-Commercial Only)

Released under the [PolyForm Noncommercial License 1.0.0](LICENSE).
Free to use, modify, and share for personal and non-commercial community use. **Commercialization, resale, paid bundling, or using this software to make money is strictly prohibited.**
