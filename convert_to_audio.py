#!/usr/bin/env python3
"""
Convert all videos in this folder to MP3 (originals kept).
Groups "Part 1", "Part 2", ... into single combined audio.
Output names: eskatologi_{day:02d}_{month:02d}_{year}.mp3 (year=2026 if not specified).
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    from imageio_ffmpeg import get_ffmpeg_exe
except ImportError:
    get_ffmpeg_exe = None

MEDIA_EXT = {".mp4", ".mkv", ".avi", ".mov", ".m4a", ".webm", ".wmv", ".flv"}
DEFAULT_YEAR = 2026
MONTH_NAMES = {
    "jan": 1, "januari": 1, "feb": 2, "februari": 2, "mar": 3, "maret": 3,
    "apr": 4, "april": 4, "mei": 5, "may": 5, "jun": 6, "juni": 6, "jul": 7, "juli": 7,
    "aug": 8, "agus": 8, "sep": 9, "sept": 9, "okt": 10, "oct": 10, "nov": 11, "des": 12, "dec": 12,
}


def get_ffmpeg() -> str:
    if get_ffmpeg_exe is not None:
        try:
            return get_ffmpeg_exe()
        except RuntimeError:
            pass
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    print("FFmpeg not found. Install: pip install imageio-ffmpeg  (or install ffmpeg on PATH)", file=sys.stderr)
    sys.exit(1)


def parse_date_from_filename(name: str) -> tuple[int, int, int] | None:
    """
    Extract (day, month, year) from filename. Year defaults to DEFAULT_YEAR.
    Returns None if no date could be parsed.
    """
    name_lower = name.lower()
    year = DEFAULT_YEAR

    # YYYY-MM-DD (e.g. Zoom Meeting 2026-02-13 ...)
    m = re.search(r"20\d{2}-(\d{1,2})-(\d{1,2})", name, re.IGNORECASE)
    if m:
        year = int(m.group(0)[:4])
        month = int(m.group(1))
        day = int(m.group(2))
        return (day, month, year)

    # YYYY-MM only (e.g. Zoom Meeting 2026-02 Eskatologi)
    m = re.search(r"(20\d{2})-(\d{1,2})(?:\s|$|[^\d])", name)
    if m:
        year = int(m.group(1))
        month = int(m.group(2))
        return (1, month, year)  # no day → use 01

    # DD-MM-YYYY or D-M-YYYY (e.g. 20-02-2026)
    m = re.search(r"(\d{1,2})-(\d{1,2})-(20\d{2})", name)
    if m:
        day = int(m.group(1))
        month = int(m.group(2))
        year = int(m.group(3))
        return (day, month, year)

    # "21 Feb" or "28 Feb" or "6 Feb"
    m = re.search(r"(\d{1,2})\s+([a-z]+)\s*$", name_lower)
    if m:
        day = int(m.group(1))
        mon_str = m.group(2).strip()
        for key, val in MONTH_NAMES.items():
            if mon_str.startswith(key) or key.startswith(mon_str):
                return (day, val, year)
        return (day, 1, year)  # unknown month → 01

    # "6.2" as in Eskatologi 6.2 → treat as 6 Feb (day 6, month 2)
    m = re.search(r"(\d{1,2})\.(\d{1,2})\s*$", name)
    if m:
        day = int(m.group(1))
        month = int(m.group(2))
        if 1 <= month <= 12:
            return (day, month, year)
        return (day, 2, year)  # e.g. 6.2 → 6 Feb

    return None


def part_info(name: str) -> tuple[bool, int | None, str]:
    """Returns (is_part, part_number or None, base_name_for_grouping)."""
    base = Path(name).stem
    m = re.search(r"\bpart\s*(\d+)\s*$", base, re.IGNORECASE)
    if not m:
        return (False, None, base)
    part_num = int(m.group(1))
    base_trimmed = re.sub(r"\s*part\s*\d+\s*$", "", base, flags=re.IGNORECASE).strip()
    # Normalize: remove time like "19-01-26" so Part 1/2/3 of same date group together
    base_trimmed = re.sub(r"\s+\d{2}-\d{2}-\d{2}\s+", " ", base_trimmed).strip()
    return (True, part_num, base_trimmed)


def output_basename(day: int, month: int, year: int) -> str:
    return f"eskatologi_{day:02d}_{month:02d}_{year}"


def convert_to_mp3(ffmpeg_exe: str, src: Path, dst: Path) -> bool:
    """Convert to MP3. Returns True on success, False if no audio stream or other failure."""
    result = subprocess.run(
        [ffmpeg_exe, "-i", str(src), "-vn", "-acodec", "libmp3lame", "-q:a", "2", "-y", str(dst)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        err = (result.stderr or "") + (result.stdout or "")
        if "does not contain any stream" in err or "Output file does not contain" in err:
            return False
        raise RuntimeError(f"Conversion failed for {src}: {err[:500]}")
    if not dst.exists():
        return False
    return True


def merge_mp3(ffmpeg_exe: str, paths: list[Path], out: Path) -> None:
    with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False) as f:
        for p in paths:
            # Escape single quotes for ffmpeg concat
            line = "file '" + str(p).replace("'", "'\\''") + "'"
            f.write(line + "\n")
        list_path = f.name
    try:
        subprocess.run(
            [ffmpeg_exe, "-f", "concat", "-safe", "0", "-i", list_path, "-c", "copy", "-y", str(out)],
            check=True,
            capture_output=True,
        )
        if not out.exists():
            raise RuntimeError(f"Merge failed: {out}")
    finally:
        Path(list_path).unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Convert videos to MP3 (eskatologi_DD_MM_YYYY).")
    parser.add_argument("--what-if", action="store_true", help="Only print planned conversions")
    parser.add_argument("--output-dir", default="Audio", help="Output subfolder for MP3s")
    parser.add_argument("--source-dir", default="Source", help="Folder containing source videos (default: Source)")
    parser.add_argument("--folder", default=None, help="Project root (default: script dir)")
    args = parser.parse_args()

    folder = Path(args.folder or __file__).resolve().parent
    source_dir = folder / args.source_dir
    out_dir = folder / args.output_dir
    what_if = args.what_if

    if not what_if:
        ffmpeg_exe = get_ffmpeg()
    else:
        ffmpeg_exe = "ffmpeg"

    if not source_dir.is_dir():
        print("Source folder not found:", source_dir)
        return
    media = [f for f in source_dir.iterdir() if f.is_file() and f.suffix.lower() in MEDIA_EXT and not f.name.startswith(".")]
    if not media:
        print("No video/audio files found.")
        return

    # Group by "part" base name
    part_groups: dict[str, dict[int, Path]] = {}
    standalone: list[Path] = []

    for f in media:
        is_part, part_num, base = part_info(f.name)
        if is_part and part_num is not None:
            key = base.lower().replace(" ", "_")
            key = re.sub(r"[^\w\-.]", "", key).strip("_")
            if key not in part_groups:
                part_groups[key] = {}
            part_groups[key][part_num] = f
        else:
            standalone.append(f)

    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"Output folder: {out_dir}")

    temp_dir = Path(tempfile.mkdtemp(prefix="eskatology_audio_"))
    used_outputs: set[str] = set()
    try:
        # 1) Process part-groups: get date from first part's filename, then convert + merge
        for key, group in part_groups.items():
            part_nums = sorted(group.keys())
            files_ordered = [group[n] for n in part_nums]
            first_name = files_ordered[0].stem
            parsed = parse_date_from_filename(first_name)
            if not parsed:
                out_name = f"eskatologi_01_01_{DEFAULT_YEAR}.mp3"
            else:
                day, month, year = parsed
                out_name = output_basename(day, month, year) + ".mp3"
            out_path = out_dir / out_name
            print(f"Group [{key}]: Parts {part_nums} -> {out_name}")
            if what_if:
                continue
            temp_mp3s = []
            for i, pf in enumerate(files_ordered):
                t = temp_dir / f"part_{i}.mp3"
                if not convert_to_mp3(ffmpeg_exe, pf, t):
                    print(f"  [Skip] No audio stream: {pf.name}")
                    continue
                temp_mp3s.append(t)
            if not temp_mp3s:
                print(f"  [Skip] No parts with audio for this group.")
                continue
            if len(temp_mp3s) == 1:
                shutil.copy2(temp_mp3s[0], out_path)
            else:
                merge_mp3(ffmpeg_exe, temp_mp3s, out_path)
            print(f"  -> {out_path}")
            used_outputs.add(out_name)

        # 2) Standalone files
        for f in standalone:
            parsed = parse_date_from_filename(f.stem)
            if parsed:
                day, month, year = parsed
                out_name = output_basename(day, month, year) + ".mp3"
            else:
                out_name = f"eskatologi_01_01_{DEFAULT_YEAR}.mp3"
            # Avoid overwrite when same date as a group or another standalone
            if out_name in used_outputs:
                suffix = 2
                while out_name in used_outputs:
                    # Keep format eskatologi_D_M_Y; add _2, _3 for duplicates
                    base = out_name.removesuffix(".mp3")
                    out_name = f"{base}_{suffix}.mp3"
                    suffix += 1
            used_outputs.add(out_name)
            out_path = out_dir / out_name
            print(f"Standalone: {f.name} -> {out_name}")
            if what_if:
                continue
            if not convert_to_mp3(ffmpeg_exe, f, out_path):
                print(f"  [Skip] No audio stream: {f.name}")
                continue
            print(f"  -> {out_path}")
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

    # Clear "done" signal so you know the script finished (it runs a long time)
    import datetime
    done_msg = f"""
================================================================================
  DONE - Conversion finished at {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
  Original files were not modified. Check the Audio folder for MP3s.
================================================================================
"""
    print(done_msg)
    # System beep (terminal bell) + optional Windows beep
    print("\a", end="", flush=True)
    try:
        import winsound
        winsound.MessageBeep(winsound.MB_OK)
    except Exception:
        pass


if __name__ == "__main__":
    main()
