#!/usr/bin/env python3
"""
Content-aware merge of same-date duplicate recordings.
Uses faster-whisper (GPU) to transcribe, aligns segments by text, then exports
one merged MP3 per date (best coverage, no duplicate content). Writes a log file
of what was merged and which files were removed.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from lecture_audio_utils import get_ffmpeg, same_date_group


def get_duration_seconds(ffmpeg_exe: str, path: Path) -> float:
    ffprobe = Path(ffmpeg_exe).parent / ("ffprobe.exe" if sys.platform == "win32" else "ffprobe")
    if ffprobe.exists():
        out = subprocess.run(
            [str(ffprobe), "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if out.returncode == 0 and out.stdout.strip():
            try:
                return float(out.stdout.strip())
            except ValueError:
                pass
    out = subprocess.run([ffmpeg_exe, "-i", str(path)], capture_output=True, text=True, timeout=30)
    for line in (out.stderr or "").splitlines():
        if "Duration:" in line:
            m = re.search(r"Duration:\s*(\d+):(\d+):(\d+)[.,](\d+)", line)
            if m:
                h, m_, s, cs = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
                return h * 3600 + m_ * 60 + s + cs / 100.0
    return 0.0


# --- Transcription (faster-whisper) ---
def _norm_text(s: str) -> str:
    return " ".join(re.findall(r"\w+", s.lower())) if s else ""


def _word_overlap_sim(a: str, b: str) -> float:
    wa, wb = set(_norm_text(a).split()), set(_norm_text(b).split())
    if not wa and not wb:
        return 1.0
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / max(len(wa), len(wb))


def transcribe_file(model, path: Path, language: str | None) -> list[tuple[float, float, str]]:
    """Return list of (start_sec, end_sec, text). language=None for auto-detect (mixed ID/en)."""
    segments, _ = model.transcribe(str(path), language=language, word_timestamps=False)
    return [(s.start, s.end, (s.text or "").strip()) for s in segments if (s.text or "").strip()]


def align_segments(
    segs_a: list[tuple[float, float, str]],
    segs_b: list[tuple[float, float, str]],
    sim_threshold: float = 0.5,
) -> list[tuple[str, int, int, int, int]]:
    """
    Find monotonic pairs (i, j) where segs_a[i] and segs_b[j] are the same.
    Returns list of (source, i_start, i_end, j_start, j_end) where source is "a", "b", or "overlap".
    Each entry is a block: we take either A[i_start:i_end+1], B[j_start:j_end+1], or one of them for overlap.
    Actually we need blocks as: (source_file, seg_indices, start_time, end_time) per file.
    Simpler: return list of blocks, each block = ("a"|"b", start_sec, end_sec, path_index).
    path_index 0 = file A, 1 = file B.
    """
    if not segs_a and not segs_b:
        return []
    if not segs_a:
        return [("b", segs_b[i][0], segs_b[i][1], 1) for i in range(len(segs_b))]
    if not segs_b:
        return [("a", segs_a[i][0], segs_a[i][1], 0) for i in range(len(segs_a))]

    # Greedy monotonic pairing
    pairs: list[tuple[int, int]] = []
    j_min = 0
    for i in range(len(segs_a)):
        best_j, best_sim = -1, sim_threshold
        for j in range(j_min, len(segs_b)):
            sim = _word_overlap_sim(segs_a[i][2], segs_b[j][2])
            if sim > best_sim:
                best_sim = sim
                best_j = j
        if best_j >= 0:
            pairs.append((i, best_j))
            j_min = best_j + 1

    # Build blocks. For each "gap" (before first pair, between pairs, after last pair) we have
    # content from A only, B only, or both (same content not matched). Pick one source per gap to avoid duplication.
    def _duration(segs: list, lo: int, hi: int) -> float:
        if hi <= lo:
            return 0.0
        return sum(segs[k][1] - segs[k][0] for k in range(lo, hi))

    blocks: list[tuple[str, float, float, int]] = []
    prev_i, prev_j = -1, -1

    for i, j in pairs:
        # Gap before this pair: unique A [prev_i+1:i] vs unique B [prev_j+1:j]. Pick longer.
        dur_a = _duration(segs_a, prev_i + 1, i)
        dur_b = _duration(segs_b, prev_j + 1, j)
        if dur_a >= dur_b and dur_a > 0:
            for k in range(prev_i + 1, i):
                blocks.append(("a", segs_a[k][0], segs_a[k][1], 0))
        elif dur_b > 0:
            for k in range(prev_j + 1, j):
                blocks.append(("b", segs_b[k][0], segs_b[k][1], 1))
        # Overlap: pick longer segment
        da = segs_a[i][1] - segs_a[i][0]
        db = segs_b[j][1] - segs_b[j][0]
        if da >= db:
            blocks.append(("a", segs_a[i][0], segs_a[i][1], 0))
        else:
            blocks.append(("b", segs_b[j][0], segs_b[j][1], 1))
        prev_i, prev_j = i, j

    # After last pair: pick longer tail
    dur_a = _duration(segs_a, prev_i + 1, len(segs_a))
    dur_b = _duration(segs_b, prev_j + 1, len(segs_b))
    if dur_a >= dur_b and dur_a > 0:
        for k in range(prev_i + 1, len(segs_a)):
            blocks.append(("a", segs_a[k][0], segs_a[k][1], 0))
    elif dur_b > 0:
        for k in range(prev_j + 1, len(segs_b)):
            blocks.append(("b", segs_b[k][0], segs_b[k][1], 1))

    return blocks


def extract_segment_ffmpeg(ffmpeg_exe: str, path: Path, start_sec: float, end_sec: float, out_path: Path) -> bool:
    duration = end_sec - start_sec
    if duration <= 0:
        return False
    cmd = [
        ffmpeg_exe, "-y", "-ss", str(start_sec), "-i", str(path), "-t", str(duration),
        "-acodec", "copy", str(out_path),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    return r.returncode == 0 and out_path.exists()


def _segment_text_for(segs: list[tuple[float, float, str]], start: float, end: float) -> str:
    """Return text of segment matching (start, end), or empty string."""
    for s_start, s_end, text in segs:
        if abs(s_start - start) < 0.01 and abs(s_end - end) < 0.01:
            return text or ""
    return ""


def _format_ts(sec: float) -> str:
    """Format seconds as HH:MM:SS.mmm."""
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}"


def write_transcript_txt(
    path: Path,
    segments: list[tuple[float, float, str]],
    title: str = "",
) -> None:
    """Write timestamped segments to a .txt file (one line per segment)."""
    lines = []
    if title:
        lines.append(title)
        lines.append("")
    for start, end, text in segments:
        if not text.strip():
            continue
        lines.append(f"[{_format_ts(start)} - {_format_ts(end)}] {text}")
    path.write_text("\n".join(lines), encoding="utf-8")


def build_merged_transcript_segments(
    blocks: list[tuple[str, float, float, int]],
    segs_a: list[tuple[float, float, str]],
    segs_b: list[tuple[float, float, str]],
) -> list[tuple[float, float, str]]:
    """Build (start_sec, end_sec, text) in merged order with running timeline."""
    result: list[tuple[float, float, str]] = []
    t = 0.0
    for src, start, end, _ in blocks:
        dur = end - start
        if dur <= 0:
            continue
        segs = segs_a if src == "a" else segs_b
        text = _segment_text_for(segs, start, end)
        result.append((t, t + dur, text))
        t += dur
    return result


def concat_mp3_ffmpeg(ffmpeg_exe: str, segment_paths: list[Path], out_path: Path) -> bool:
    if not segment_paths:
        return False
    if len(segment_paths) == 1:
        shutil.copy2(segment_paths[0], out_path)
        return True
    list_file = out_path.parent / "concat_list.txt"
    lines = []
    for p in segment_paths:
        line = "file '" + str(p.resolve()).replace("'", "'\\''") + "'"
        lines.append(line)
    list_file.write_text("\n".join(lines), encoding="utf-8")
    cmd = [ffmpeg_exe, "-y", "-f", "concat", "-safe", "0", "-i", str(list_file), "-c", "copy", str(out_path)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    list_file.unlink(missing_ok=True)
    return r.returncode == 0 and out_path.exists()


def main() -> None:
    parser = argparse.ArgumentParser(description="Merge same-date duplicates by content alignment (Whisper + GPU).")
    parser.add_argument("--prefix", default="eskatologi", help="Filename prefix used by convert_to_audio (default: eskatologi)")
    parser.add_argument("--audio-dir", default=None, help="Audio folder (default: script_dir/Audio)")
    parser.add_argument("--model", default="small", choices=["tiny", "base", "small", "medium", "large-v2", "large-v3"], help="Whisper model size")
    parser.add_argument("--language", default=None, help="Language code (default: auto-detect for mixed Indonesian/English)")
    parser.add_argument("--dry-run", action="store_true", help="Only print what would be done; no changes")
    parser.add_argument("--cpu", action="store_true", help="Use CPU only (skip CUDA; use if cublas64_12.dll or CUDA is missing)")
    parser.add_argument("--output-dir", default="Merged", help="Folder for merged output (default: Audio/Merged); originals are never deleted")
    parser.add_argument("--transcript-dir", default="Transcripts", help="Subfolder for transcript .txt files (default: Transcripts under merge output; e.g. Audio/Merged/Transcripts)")
    parser.add_argument("--no-save-transcript", action="store_true", help="Do not save transcription .txt files (merged + per-source)")
    parser.add_argument("--log", default=None, help="Log file path (default: Audio/merge_YYYYMMDD_HHMMSS.log)")
    args = parser.parse_args()

    folder = Path(args.audio_dir or __file__).resolve().parent
    audio_dir = folder / "Audio"
    if not audio_dir.is_dir():
        print("Audio folder not found:", audio_dir)
        return
    prefix = (args.prefix or "eskatologi").strip() or "eskatologi"
    # Merged files go to a separate folder so originals are kept
    out_dir = audio_dir / args.output_dir if not Path(args.output_dir).is_absolute() else Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    # Transcripts go into a subfolder to keep merge output ordered
    transcript_dir = out_dir / args.transcript_dir if not Path(args.transcript_dir).is_absolute() else Path(args.transcript_dir)

    log_lines: list[str] = []
    log_path = Path(args.log) if args.log else audio_dir / f"merge_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"

    def log(msg: str) -> None:
        log_lines.append(msg)

    log(f"Merge (content-aware) started at {datetime.now().isoformat()}")
    log(f"Audio dir: {audio_dir}")
    log(f"Output dir (merged): {out_dir}")
    log(f"Options: model={args.model}, dry_run={args.dry_run}, cpu={args.cpu}, save_transcript={not args.no_save_transcript}, transcript_dir={transcript_dir}")

    mp3s = sorted(audio_dir.glob("*.mp3"))
    by_date: dict[str, list[Path]] = {}
    for path in mp3s:
        key = same_date_group(path.name, prefix)
        if key:
            by_date.setdefault(key, []).append(path)
    duplicates = {k: sorted(v) for k, v in by_date.items() if len(v) > 1}

    if not duplicates:
        print("No duplicate groups (same-date pairs) found in Audio folder.")
        log("No duplicate groups found. Nothing to merge.")
        try:
            log_path.write_text("\n".join(log_lines), encoding="utf-8")
            print(f"Log written to: {log_path}")
        except Exception:
            pass
        return

    try:
        from faster_whisper import WhisperModel
    except ImportError:
        print("Install faster-whisper: pip install faster-whisper", file=sys.stderr)
        sys.exit(1)

    ffmpeg_exe = get_ffmpeg()
    device = "cpu" if args.cpu else "cuda"
    compute_type = "int8" if device == "cpu" else "float16"
    print("=" * 60)
    print("Content-aware merge (faster-whisper)")
    print("=" * 60)
    print(f"Merged output: {out_dir} (originals in Audio/ are kept)")
    if not args.cpu:
        print("Loading Whisper model (trying GPU first)...")
        try:
            model = WhisperModel(args.model, device="cuda", compute_type="float16")
            log("Using device: CUDA (GPU)")
            print(f"Model '{args.model}' loaded on CUDA (GPU).")
        except Exception as e:
            err_msg = str(e).lower()
            if "cublas" in err_msg or "cuda" in err_msg or "dll" in err_msg or "load" in err_msg:
                print("GPU not available (e.g. cublas64_12.dll / CUDA missing). Falling back to CPU...")
                log(f"CUDA failed: {e}; falling back to CPU")
                device = "cpu"
                compute_type = "int8"
                model = WhisperModel(args.model, device="cpu", compute_type="int8")
                log("Using device: CPU (fallback)")
                print("Model loaded on CPU (slower but no CUDA required).")
            else:
                raise
    else:
        print(f"Loading Whisper model '{args.model}' on CPU (--cpu)...")
        model = WhisperModel(args.model, device="cpu", compute_type="int8")
        log("Using device: CPU (--cpu)")
        print("Model loaded on CPU.")

    for date_key, paths in duplicates.items():
        if len(paths) != 2:
            print(f"\n[Skip] Date {date_key}: only 2-file groups supported (found {len(paths)}).")
            log(f"SKIP [{date_key}]: only 2-file groups supported (found {len(paths)} files)")
            continue
        path_a, path_b = paths[0], paths[1]
        out_name = f"{prefix}_{date_key}.mp3"
        out_path = out_dir / out_name
        print(f"\n--- Date {date_key} ---")
        print(f"  File A: {path_a.name}")
        print(f"  File B: {path_b.name}")
        print(f"  Output: {out_dir.name}/{out_name} (originals kept)")

        if args.dry_run:
            print("  [Dry-run] Would transcribe both, align, and merge.")
            log(f"[DRY-RUN] Would merge [{date_key}]: {path_a.name} + {path_b.name} -> {out_name}")
            if not args.no_save_transcript:
                log(f"  [DRY-RUN] Would save transcripts to {transcript_dir.name}/: {prefix}_{date_key}_transcript.txt, _source_A.txt, _source_B.txt")
            continue

        save_transcript = not args.no_save_transcript
        log(f"MERGING [{date_key}]: A={path_a.name}, B={path_b.name} -> {out_name}")
        log(f"  Input A: {path_a.name}  Input B: {path_b.name}")
        print("  Transcribing A...")
        segs_a = transcribe_file(model, path_a, args.language)
        print(f"    -> {len(segs_a)} segments")
        dur_a = sum(e - s for s, e, _ in segs_a)
        log(f"  File A: {len(segs_a)} segments, total duration {dur_a:.1f}s")
        print("  Transcribing B...")
        segs_b = transcribe_file(model, path_b, args.language)
        print(f"    -> {len(segs_b)} segments")
        dur_b = sum(e - s for s, e, _ in segs_b)
        log(f"  File B: {len(segs_b)} segments, total duration {dur_b:.1f}s")

        blocks = align_segments(segs_a, segs_b, sim_threshold=0.45)
        # Duration used from each source in merged output
        used_a = sum(e - s for src, s, e, _ in blocks if src == "a")
        used_b = sum(e - s for src, s, e, _ in blocks if src == "b")
        n_from_a = sum(1 for b in blocks if b[0] == "a")
        n_from_b = sum(1 for b in blocks if b[0] == "b")
        log(f"  Aligned: {len(blocks)} blocks (from A: {n_from_a} blocks, {used_a:.1f}s; from B: {n_from_b} blocks, {used_b:.1f}s)")
        print(f"  Aligned -> {len(blocks)} blocks (A: {used_a:.1f}s, B: {used_b:.1f}s used in merge)")

        tmp_dir = Path(tempfile.mkdtemp(prefix="merge_"))
        try:
            segment_files = []
            for idx, (src, start, end, _) in enumerate(blocks):
                src_path = path_a if src == "a" else path_b
                seg_path = tmp_dir / f"seg_{idx:04d}.mp3"
                if extract_segment_ffmpeg(ffmpeg_exe, src_path, start, end, seg_path):
                    segment_files.append(seg_path)
            if not segment_files:
                print("  [Error] No segments extracted.")
                log(f"  ERROR: No segments extracted for {out_name}")
                continue
            print(f"  Exporting {len(segment_files)} segments -> {out_name} ...")
            merged_tmp = tmp_dir / "merged.mp3"
            if concat_mp3_ffmpeg(ffmpeg_exe, segment_files, merged_tmp):
                shutil.move(str(merged_tmp), str(out_path))
                merged_dur = sum(
                    end - start for _, start, end, _ in blocks
                )
                log(f"  CREATED: {out_dir.name}/{out_name} (merged duration {merged_dur:.1f}s); originals kept")
                log(f"  Output files: {out_name}")

                if save_transcript:
                    transcript_dir.mkdir(parents=True, exist_ok=True)
                    merged_segs = build_merged_transcript_segments(blocks, segs_a, segs_b)
                    transcript_path = transcript_dir / f"{prefix}_{date_key}_transcript.txt"
                    write_transcript_txt(
                        transcript_path,
                        merged_segs,
                        title=f"Merged transcript: {path_a.name} + {path_b.name}",
                    )
                    log(f"  Transcript (merged): {transcript_dir.name}/{transcript_path.name}")

                    path_a_txt = transcript_dir / f"{prefix}_{date_key}_source_A.txt"
                    write_transcript_txt(
                        path_a_txt,
                        segs_a,
                        title=f"Source A: {path_a.name}",
                    )
                    log(f"  Transcript (source A): {transcript_dir.name}/{path_a_txt.name}")

                    path_b_txt = transcript_dir / f"{prefix}_{date_key}_source_B.txt"
                    write_transcript_txt(
                        path_b_txt,
                        segs_b,
                        title=f"Source B: {path_b.name}",
                    )
                    log(f"  Transcript (source B): {transcript_dir.name}/{path_b_txt.name}")

                    print(f"  Transcripts saved to {transcript_dir.name}/: {prefix}_{date_key}_transcript.txt, _source_A.txt, _source_B.txt")
                else:
                    log(f"  Transcripts: not saved (--no-save-transcript)")

                print(f"  Done. Merged file saved to {out_dir.name}/; originals unchanged.")
            else:
                print("  [Error] Concat failed.")
                log(f"  ERROR: Concat failed for {out_name}")
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    log(f"Merge finished at {datetime.now().isoformat()}")
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text("\n".join(log_lines), encoding="utf-8")
        print(f"\nLog written to: {log_path}")
    except Exception as e:
        print(f"\n[Warning] Could not write log: {e}")

    print("\n" + "=" * 60)
    print("Content-aware merge finished.")
    print("=" * 60)
    print("\a", end="", flush=True)
    try:
        import winsound
        winsound.MessageBeep(winsound.MB_OK)
    except Exception:
        pass


if __name__ == "__main__":
    main()
