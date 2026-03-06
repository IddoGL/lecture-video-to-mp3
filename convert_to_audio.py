#!/usr/bin/env python3
"""
Convert lecture/series videos to MP3 (originals kept).
Groups "Part 1", "Part 2", ... into single combined audio per date.
Output names: {prefix}_{day:02d}_{month:02d}_{year}.mp3 (prefix and year configurable).
Use --prefix for any series (e.g. eskatologi, physics_101); default year is current year.
"""
from __future__ import annotations

import argparse
import datetime
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from lecture_audio_utils import (
    MEDIA_EXT,
    default_year,
    get_date_from_file_metadata,
    get_ffmpeg,
    output_basename,
    parse_date_from_filename,
)


# Patterns that identify a file as part N of a partitioned recording (must match at end of filename stem).
# Each is (regex_with_one_group_for_digit, regex_to_remove_for_base_name).
_PART_PATTERNS: list[tuple[str, str]] = [
    (r"\bpart\s*(\d+)\s*$", r"\s*part\s*\d+\s*$"),           # Part 1, Part 2, part 3, PART 4
    (r"\bep(?:isode)?\.?\s*(\d+)\s*$", r"\s*ep(?:isode)?\.?\s*\d+\s*$"),  # Episode 1, Ep 2, Ep. 3
    (r"\s*\((\d+)\)\s*$", r"\s*\(\d+\)\s*$"),                 # Something (1), Something (2)
    (r"(?<!\d)\s*-\s*(\d+)\s*$", r"\s*-\s*\d+\s*$"),          # Something - 1 (not 2026-02-13)
]


def part_info(name: str) -> tuple[bool, int | None, str]:
    """Returns (is_part, part_number or None, base_name_for_grouping)."""
    base = Path(name).stem
    for pattern, remove_pattern in _PART_PATTERNS:
        m = re.search(pattern, base, re.IGNORECASE)
        if m:
            part_num = int(m.group(1))
            base_trimmed = re.sub(remove_pattern, "", base, flags=re.IGNORECASE).strip()
            base_trimmed = re.sub(r"\s+\d{2}-\d{2}-\d{2}\s+", " ", base_trimmed).strip()
            return (True, part_num, base_trimmed)
    return (False, None, base)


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
    parser = argparse.ArgumentParser(
        description="Convert lecture/series videos to MP3. Output: {prefix}_DD_MM_YYYY.mp3"
    )
    parser.add_argument("--what-if", action="store_true", help="Only print planned conversions")
    parser.add_argument("--prefix", default="eskatologi", help="Output filename prefix (default: eskatologi)")
    parser.add_argument("--year", type=int, default=None, help="Default year when not in filename (default: current year)")
    parser.add_argument("--use-file-date", action="store_true", help="If filename has no date, use file/modification or media creation time from metadata (no prompt)")
    parser.add_argument("--no-prompt", action="store_true", help="Do not ask to use file date when date is missing; use default 01_01_<year> instead")
    parser.add_argument("--output-dir", default="Audio", help="Output subfolder for MP3s")
    parser.add_argument("--source-dir", default="Source", help="Folder containing source videos (default: Source)")
    parser.add_argument("--folder", default=None, help="Project root (default: script dir)")
    args = parser.parse_args()

    folder = Path(args.folder or __file__).resolve().parent
    source_dir = folder / args.source_dir
    out_dir = folder / args.output_dir
    what_if = args.what_if
    use_file_date = args.use_file_date
    no_prompt = args.no_prompt
    prefix = args.prefix.strip() or "eskatologi"
    default_yr = args.year if args.year is not None else default_year()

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

    # Count how many outputs would have no date (so we can optionally prompt)
    no_date_count = 0
    for key, group in part_groups.items():
        files_ordered = [group[n] for n in sorted(group.keys())]
        if not parse_date_from_filename(files_ordered[0].stem, default_yr):
            no_date_count += 1
    for f in standalone:
        if not parse_date_from_filename(f.stem, default_yr):
            no_date_count += 1

    if no_date_count > 0 and not use_file_date and not no_prompt and not what_if and sys.stdin.isatty():
        try:
            reply = input(
                f"{no_date_count} file(s)/group(s) have no date in filename. "
                "Use file/metadata date for them? [y/N]: "
            ).strip().lower()
            if reply in ("y", "yes"):
                use_file_date = True
                print("Using file/metadata date for files without date in filename.")
        except (EOFError, KeyboardInterrupt):
            print("\nUsing default date (01_01) for files without date.")

    print(f"Output folder: {out_dir} (prefix={prefix}, default_year={default_yr})")

    temp_dir = Path(tempfile.mkdtemp(prefix=f"{prefix}_audio_"))
    used_outputs: set[str] = set()
    try:
        for key, group in part_groups.items():
            part_nums = sorted(group.keys())
            files_ordered = [group[n] for n in part_nums]
            first_name = files_ordered[0].stem
            first_path = files_ordered[0]
            parsed = parse_date_from_filename(first_name, default_yr)
            if not parsed and use_file_date:
                parsed = get_date_from_file_metadata(first_path, ffmpeg_exe if not what_if else None)
            if not parsed:
                out_name = f"{prefix}_01_01_{default_yr}.mp3"
            else:
                day, month, year = parsed
                out_name = output_basename(prefix, day, month, year) + ".mp3"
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

        for f in standalone:
            parsed = parse_date_from_filename(f.stem, default_yr)
            if not parsed and use_file_date:
                parsed = get_date_from_file_metadata(f, ffmpeg_exe if not what_if else None)
            if parsed:
                day, month, year = parsed
                out_name = output_basename(prefix, day, month, year) + ".mp3"
            else:
                out_name = f"{prefix}_01_01_{default_yr}.mp3"
            if out_name in used_outputs:
                suffix = 2
                while out_name in used_outputs:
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

    done_msg = f"""
================================================================================
  DONE - Conversion finished at {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
  Original files were not modified. Check the Audio folder for MP3s.
================================================================================
"""
    print(done_msg)
    print("\a", end="", flush=True)
    try:
        import winsound
        winsound.MessageBeep(winsound.MB_OK)
    except Exception:
        pass


if __name__ == "__main__":
    main()
