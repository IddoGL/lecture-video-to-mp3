# Lecture / series video → MP3

Convert lecture or series videos to dated MP3s, trim silence, resolve duplicates, and optionally merge same-date recordings by content (Whisper + GPU). Works for any series: use `--prefix` to set the output name (e.g. `eskatologi`, `physics_101`). Default prefix is `eskatologi` so existing workflows stay the same.

---

## Folder structure

```
project/
├── Source/          ← Put all video/audio files here (.mp4, .mkv, .m4a, etc.)
├── Audio/           ← Converted MP3s (+ log files)
│   └── Merged/      ← Content-merged same-date files (merge script; originals stay in Audio/)
│       └── Transcripts/  ← Transcript .txt files (merged + per-source)
├── lecture_audio_utils.py   ← Shared naming & date logic
├── convert_to_audio.py
├── postprocess_audio.py
├── merge_duplicates_by_content.py
├── requirements.txt
└── README.md
```

- **Source/** – All source recordings. Scripts read from here.
- **Audio/** – All MP3 output and log files (postprocess_*.log, merge_*.log).

---

## Requirements

- Python 3.8+
- `pip install -r requirements.txt` (imageio-ffmpeg, faster-whisper for merge)
- For content-aware merge: NVIDIA GPU + CUDA

---

## Script 1: Convert videos → MP3

Reads from **Source/**, writes to **Audio/**.

- Combines **partitioned files** (parts, episodes, etc.) into one file per date — see below for recognized names.
- Names: `{prefix}_{day:02d}_{month:02d}_{year}.mp3`. Default prefix is `eskatologi`; default year is **current year** when not in the filename.
- Originals in Source/ are not modified.

### Partitioned filenames (merged into one MP3 per group)

Files that look like “part 1”, “part 2” of the same recording are merged in order into a single MP3. The script recognizes the following **at the end of the filename** (before the extension):

| Pattern | Examples (filename stem) |
|--------|---------------------------|
| **Part N** | `Lecture Part 1`, `Zoom Meeting 2026-02-13 Part 2`, `Recording part 3`, `Talk PART 4` |
| **Episode N / Ep N / Ep. N** | `Course Episode 1`, `Session Ep 2`, `Class Ep. 3` |
| **(N)** | `Recording (1)`, `Meeting (2)` |
| **- N** (dash then number at end) | `Lecture - 1`, `Session - 2` (dates like `2026-02-13` are not treated as part numbers) |

All patterns are case-insensitive. Files in the same group (same base name after removing the part suffix) are sorted by part number and concatenated. The date for the output file is taken from the first part’s filename (or from file metadata if you use `--use-file-date` and the name has no date).

```bash
python convert_to_audio.py --what-if   # preview (default prefix: eskatologi)
python convert_to_audio.py             # run
python convert_to_audio.py --prefix physics_101 --year 2025   # different series
```

| Option | Default | Description |
|--------|---------|-------------|
| `--prefix` | `eskatologi` | Output filename prefix (use same value in postprocess and merge). |
| `--year` | current year | Default year when the filename has no date. |
| `--use-file-date` | off | If the filename has no date, use file modification time or media creation time (ffprobe) for the output date. When off, the script may **ask** you once whether to use file date for files without a date (unless `--no-prompt`). |
| `--no-prompt` | off | Do not ask to use file date when date is missing; use default `01_01_<year>` for those files. Use this in scripts or when stdin is not a TTY. |
| `--what-if` | off | Preview only; no conversion. |
| `--output-dir` | `Audio` | Output folder for MP3s. |
| `--source-dir` | `Source` | Folder containing source videos. |
| `--folder` | script dir | Project root (parent of Source and Audio). |

---

## Handling same-date duplicates (choose one)

After conversion you may have **two files per date** (e.g. Zoom + standalone): `eskatologi_21_02_2026.mp3` and `eskatologi_21_02_2026_2.mp3`. You have two options — **use one, not both**:

| Option | Script | What it does |
|--------|--------|--------------|
| **A. Pick the better file** | `postprocess_audio.py` | Keeps the longer/clearer file, **deletes** the other. Fast, no GPU. After this there are no pairs left. |
| **B. Merge by content** | `merge_duplicates_by_content.py` | Transcribes both with Whisper, aligns by text, **merges** into one MP3 in Audio/Merged/ (best coverage). Originals in Audio/ are kept. Needs GPU (or --cpu). |

- If you run **postprocess first** (with dedup), it removes the shorter duplicate. **Merge then has nothing to do** (no same-date pairs left).
- If you want **content-aware merge**, run **merge first**. After merge you can run postprocess with `--no-dedup` to only trim silence.

---

## Script 2: Post-process

Trims prolonged silence (start/end) and optionally resolves duplicates. **Order of operations:**

1. **Step 1 — Trim:** Silence is trimmed from each file (in place). **No files are deleted.**
2. **Step 2 — Dedup:** For same-date pairs, the shorter/lower-volume file is **deleted.**

**If you interrupt during step 1, no files are removed.** To keep duplicate pairs for the merge script, run with `--no-dedup` (trim only) or run merge first.

Writes a **log file** to `Audio/postprocess_YYYYMMDD_HHMMSS.log` (or `--log path`): for each file, duration before/after trim, and for dedup the kept/removed files with duration and mean volume and the reason (e.g. "REMOVED: file.mp3 (duration=45.2s, mean_volume=-28.0 dB) — duplicate of same date; kept other (longer and/or clearer).").

```bash
python postprocess_audio.py
```

| Option | Default | Description |
|--------|---------|-------------|
| `--prefix` | `eskatologi` | Must match the prefix used by `convert_to_audio.py` for duplicate detection. |
| `--no-trim` | off | Skip silence trimming. |
| `--no-dedup` | off | Skip duplicate resolution; **no files deleted.** Use this if you plan to run merge later or only want trimming. |
| `--dry-run` | off | Print what would be done; no changes to files. |
| `--log` | `Audio/postprocess_YYYYMMDD_HHMMSS.log` | Log file path. |
| `--audio-dir` | (script dir) | Path to the Audio folder. If not set, uses `script_dir/Audio`. |

---

## Script 3: Content-aware merge

For **same-date pairs only** (e.g. `eskatologi_21_02_2026.mp3` and `_2`): transcribes both with Whisper (GPU), aligns by text, exports **one** merged MP3 per date. **Originals are never deleted**; merged files are written to **Audio/Merged/** (or `--output-dir`). Run this **before** postprocess if you want merging; after postprocess dedup there are no pairs left.

**Transcriptions** are saved by default in a **Transcripts** subfolder under the merge output (e.g. `Audio/Merged/Transcripts/`) for a cleaner layout: `{prefix}_{date}_transcript.txt` (merged, timestamped), plus `_source_A.txt` and `_source_B.txt`. Use `--transcript-dir` to change the subfolder name or path; use `--no-save-transcript` to skip.

Writes a **detailed log file** to `Audio/merge_YYYYMMDD_HHMMSS.log` (or `--log path`): for each merge, segment counts and duration from A/B, block count, output paths (MP3 + transcript files).

```bash
python merge_duplicates_by_content.py --dry-run   # preview
python merge_duplicates_by_content.py             # run
```

| Option | Default | Description |
|--------|---------|-------------|
| `--prefix` | `eskatologi` | Must match the prefix used by `convert_to_audio.py` (merged output: `{prefix}_DD_MM_YYYY.mp3`). |
| `--model` | `small` | Whisper model: `tiny`, `base`, `small`, `medium`, `large-v2`, `large-v3`. |
| `--language` | auto | Language code; default auto-detects (mixed Indonesian/English). |
| `--transcript-dir` | `Transcripts` | Subfolder for transcript .txt files (under merge output; e.g. `Audio/Merged/Transcripts/`). Use a different name or absolute path to change. |
| `--no-save-transcript` | off | Do not write transcript .txt files (merged + per-source). |
| `--dry-run` | off | Print what would be done; no changes. |
| `--cpu` | off | Use CPU only (no CUDA). Use this if you get "cublas64_12.dll not found" or CUDA errors; script will be slower but needs no GPU drivers/toolkit. |
| `--output-dir` | `Merged` | Subfolder under Audio/ for merged files (e.g. `Audio/Merged/`). Originals in Audio/ are never deleted. |
| `--log` | `Audio/merge_YYYYMMDD_HHMMSS.log` | Log file path. |
| `--audio-dir` | (script dir) | Path to the Audio folder. If not set, uses `script_dir/Audio`. |

**Output:** Merged files go to **Audio/Merged/** by default; original pairs in Audio/ are kept so you don't need to re-run convert.

**CUDA / GPU:** The script tries GPU first. If CUDA libraries are missing (e.g. `cublas64_12.dll`), it falls back to CPU automatically. You can force CPU with `--cpu` to avoid the error.

---

## Suggested workflows

| Goal | Steps |
|------|--------|
| **Quick (no GPU)** | 1) `convert_to_audio.py` → 2) `postprocess_audio.py` (trim + dedup). One file per date; shorter duplicate removed. |
| **Trim only, keep pairs for merge** | 1) `convert_to_audio.py` → 2) `postprocess_audio.py --no-dedup` (trim only; no files deleted). Then run merge when ready. |
| **Best coverage (GPU)** | 1) `convert_to_audio.py` → 2) `merge_duplicates_by_content.py` → 3) `postprocess_audio.py --no-dedup` (trim only). Merge combines both recordings by content; then trim silence. |
| **Interrupted postprocess** | If you stopped during **step 1 (trim)**, no files were deleted; you still have both files per date. Run `merge_duplicates_by_content.py` if you want content merge, or run `postprocess_audio.py --no-dedup` to only trim from here. |
| **Different series** | Use the same `--prefix` in all three scripts (e.g. `--prefix my_course`). Convert produces `my_course_DD_MM_YYYY.mp3`; postprocess and merge use that prefix to find same-date groups. |

Log files are written into **Audio/** (or the path you set with `--log`) so you can see exactly what was trimmed, kept, removed, or merged.
