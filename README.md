# Eschatology – Audio conversion & post-processing

Convert lecture videos to MP3, trim silence, resolve duplicates, and optionally merge same-date recordings by content (Whisper + GPU).

---

## Folder structure

```
Eschatology/
├── Source/          ← Put all video/audio files here (.mp4, .mkv, .m4a, etc.)
├── Audio/           ← Converted MP3s (+ log files)
│   └── Merged/      ← Content-merged same-date files (merge script; originals stay in Audio/)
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

- Combines "Part 1", "Part 2", … into one file per date.
- Names: `eskatologi_{day:02d}_{month:02d}_{year}.mp3` (year 2026 if not in filename).
- Originals in Source/ are not modified.

```bash
python convert_to_audio.py --what-if   # preview
python convert_to_audio.py            # run
```

| Option | Default | Description |
|--------|---------|-------------|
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

Writes a **log file** to `Audio/postprocess_YYYYMMDD_HHMMSS.log` (or `--log path`): each trim and each removal with reason (e.g. "REMOVED: file.mp3 — duplicate of same date; kept longer/clearer file").

```bash
python postprocess_audio.py
```

| Option | Default | Description |
|--------|---------|-------------|
| `--no-trim` | off | Skip silence trimming. |
| `--no-dedup` | off | Skip duplicate resolution; **no files deleted.** Use this if you plan to run merge later or only want trimming. |
| `--dry-run` | off | Print what would be done; no changes to files. |
| `--log` | `Audio/postprocess_YYYYMMDD_HHMMSS.log` | Log file path. |
| `--audio-dir` | (script dir) | Path to the Audio folder. If not set, uses `script_dir/Audio`. |

---

## Script 3: Content-aware merge

For **same-date pairs only** (e.g. `eskatologi_21_02_2026.mp3` and `_2`): transcribes both with Whisper (GPU), aligns by text, exports **one** merged MP3 per date. **Originals are never deleted**; merged files are written to **Audio/Merged/** (or `--output-dir`). Run this **before** postprocess if you want merging; after postprocess dedup there are no pairs left.

Writes a **log file** to `Audio/merge_YYYYMMDD_HHMMSS.log` (or `--log path`): each merge (files A + B → output path).

```bash
python merge_duplicates_by_content.py --dry-run   # preview
python merge_duplicates_by_content.py             # run
```

| Option | Default | Description |
|--------|---------|-------------|
| `--model` | `small` | Whisper model: `tiny`, `base`, `small`, `medium`, `large-v2`, `large-v3`. |
| `--language` | auto | Language code; default auto-detects (mixed Indonesian/English). |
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

Log files are written into **Audio/** (or the path you set with `--log`) so you can see exactly what was trimmed, kept, removed, or merged.
