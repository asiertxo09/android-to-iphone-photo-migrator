"""
Smart Timestamp Reconstruction & Historical Android Migration Spike Detection
-----------------------------------------------------------------------------
Resolves true capture timestamps from filename patterns, Unix epochs, WhatsApp
sequence counters, album folder hints, and validated POSIX mtimes using the
host system's local timezone rules (including historical DST offsets).
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Optional, Tuple


IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".gif", ".dng", ".tif", ".tiff"}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".3gp"}
ALL_MEDIA_EXTS = IMAGE_EXTS | VIDEO_EXTS

EXT_NORMALIZATION = {
    "jpg": ".jpg",
    "jpeg": ".jpg",
    "png": ".png",
    "webp": ".webp",
    "heic": ".heic",
    "heif": ".heic",
    "gif": ".gif",
    "mp4": ".mp4",
    "mov": ".mov",
    "m4v": ".m4v",
    "3gp": ".3gp",
}


def valid_year(y: int, max_year: Optional[int] = None) -> bool:
    limit = max_year or (dt.date.today().year + 1)
    return 1995 <= y <= limit


def local_utc_offset_str(local_dt: dt.datetime, fixed_offset: Optional[str] = None) -> Tuple[str, dt.timedelta]:
    """
    Determine local UTC offset string (e.g. '+01:00', '-05:00') and timedelta
    for `local_dt` using the OS timezone database (with historical DST accuracy).
    """
    if fixed_offset:
        m = re.match(r"^([+-])(\d{2}):(\d{2})$", fixed_offset.strip())
        if m:
            sign = 1 if m.group(1) == "+" else -1
            td = sign * dt.timedelta(hours=int(m.group(2)), minutes=int(m.group(3)))
            return fixed_offset.strip(), td

    try:
        aware = local_dt.astimezone()
        td = aware.utcoffset() or dt.timedelta(0)
    except (OSError, ValueError, OverflowError):
        td = dt.datetime.now().astimezone().utcoffset() or dt.timedelta(0)

    total_min = int(td.total_seconds() // 60)
    sign_ch = "+" if total_min >= 0 else "-"
    abs_min = abs(total_min)
    return f"{sign_ch}{abs_min // 60:02d}:{abs_min % 60:02d}", dt.timedelta(minutes=total_min)


def parse_exif_dt(val: Optional[str]) -> Optional[dt.datetime]:
    """Parse an ExifTool date tag if it holds a genuine date (year >= 1995)."""
    if not val or not isinstance(val, str):
        return None
    val = val.strip()
    if val.startswith(("0000", "1904", "1970:01:01 00:00")):
        return None
    m = re.match(r"^(\d{4})[:\-](\d{2})[:\-](\d{2})[ T](\d{2}):(\d{2}):(\d{2})", val)
    if not m:
        return None
    try:
        y, mo, d, h, mi, s = map(int, m.groups())
        if not valid_year(y):
            return None
        return dt.datetime(y, mo, d, h, mi, s)
    except ValueError:
        return None


def parse_album_year_hint(album_name: str) -> Optional[dt.datetime]:
    """Extract a fallback year hint from folder names like '2018', 'Summer 2023', or '2k18'."""
    m_2k = re.search(r"(?<!\d)2k([0-2]\d)(?!\d)", album_name, re.IGNORECASE)
    if m_2k:
        y = 2000 + int(m_2k.group(1))
        if valid_year(y):
            return dt.datetime(y, 7, 15, 12, 0, 0)
    m_yr = re.search(r"(?<!\d)(20[0-2]\d|199\d)(?!\d)", album_name)
    if m_yr:
        y = int(m_yr.group(1))
        if valid_year(y):
            return dt.datetime(y, 7, 15, 12, 0, 0)
    return None


def parse_filename_date(
    stem: str, mtime_dt: dt.datetime
) -> Tuple[Optional[dt.datetime], str]:
    """
    Reconstruct original local datetime from common Android/WhatsApp/Social filenames.
    Returns (datetime_or_None, rule_name).
    """
    # 1. Full YYYYMMDD_HHMMSS / Screenshot_YYYYMMDD-HHMMSS / YYYYMMDDHHMMSS
    for pat in (
        r"(?<!\d)(20[0-2]\d|199\d)[-_]?(0[1-9]|1[0-2])[-_]?(0[1-9]|[12]\d|3[01])[-_ T]([01]\d|2[0-3])[-_.]?([0-5]\d)[-_.]?([0-5]\d)(?!\d)",
        r"(?<!\d)(20[0-2]\d|199\d)(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])([01]\d|2[0-3])([0-5]\d)([0-5]\d)(?!\d)",
    ):
        m = re.search(pat, stem)
        if m:
            try:
                y, mo, d, h, mi, s = map(int, m.groups())
                if valid_year(y):
                    return dt.datetime(y, mo, d, h, mi, s), "filename_full_datetime"
            except ValueError:
                pass

    # 2. WhatsApp pattern: IMG-20210613-WA0097 / VID-20170724-WA0012 / null-20250412-WA0004
    m_wa = re.search(
        r"(?:IMG|VID|AUD|STK|PTT|null)[-_](20[0-2]\d|199\d)(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])[-_]WA(\d{3,5})",
        stem,
        re.IGNORECASE,
    )
    if m_wa:
        try:
            y, mo, d, seq = map(int, m_wa.groups())
            if valid_year(y):
                f_date = dt.date(y, mo, d)
                if mtime_dt.date() == f_date:
                    return mtime_dt, "whatsapp_date_plus_exact_mtime"
                offset_sec = min(seq, 53999)
                base = dt.datetime(y, mo, d, 9, 0, 0) + dt.timedelta(seconds=offset_sec)
                return base, "whatsapp_date_plus_seq_order"
        except ValueError:
            pass

    now_ms = int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000) + 86_400_000

    # 3. 13-digit Unix millisecond epoch (2008-01-01 to now)
    for m_ep13 in re.finditer(r"(?<!\d)(1[2-8]\d{11})(?!\d)", stem):
        ms = int(m_ep13.group(1))
        if 1199145600000 <= ms <= now_ms:
            local_dt = dt.datetime.fromtimestamp(ms / 1000.0).replace(microsecond=0)
            return local_dt, "filename_unix_ms_epoch"

    # 4. 10-digit Unix second epoch (2008-01-01 to now)
    now_sec = now_ms // 1000
    for m_ep10 in re.finditer(r"(?<!\d)(1[2-8]\d{8})(?!\d)", stem):
        sec = int(m_ep10.group(1))
        if 1199145600 <= sec <= now_sec:
            local_dt = dt.datetime.fromtimestamp(sec).replace(microsecond=0)
            return local_dt, "filename_unix_s_epoch"

    # 5. YYYY-MM-DD date-only in filename
    m_ymd = re.search(
        r"(?<!\d)(20[0-2]\d|199\d)[-_](0[1-9]|1[0-2])[-_](0[1-9]|[12]\d|3[01])(?!\d)",
        stem,
    )
    if m_ymd:
        try:
            y, mo, d = map(int, m_ymd.groups())
            if valid_year(y):
                if mtime_dt.date() == dt.date(y, mo, d):
                    return mtime_dt, "filename_ymd_plus_mtime"
                return dt.datetime(y, mo, d, 12, 0, 0), "filename_ymd"
        except ValueError:
            pass

    # 6. European DD-MM-YYYY / DD.MM.YYYY in filename
    m_dmy = re.search(
        r"(?<!\d)(0[1-9]|[12]\d|3[01])[-_.](0[1-9]|1[0-2])[-_.](20[0-2]\d|199\d)(?!\d)",
        stem,
    )
    if m_dmy:
        try:
            d, mo, y = map(int, m_dmy.groups())
            if valid_year(y):
                return dt.datetime(y, mo, d, 12, 0, 0), "filename_dmy"
        except ValueError:
            pass

    return None, ""
