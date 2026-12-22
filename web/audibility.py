"""Versioned fixed-scale waveform and clip-level audibility analysis."""

import math
import subprocess as sp
from pathlib import Path

import numpy as np

WAVE_VERSION = 2
WAVE_SCALE = "fixed-sqrt-fs"
WAVE_BUCKETS = 160
DECODE_SR = 44100
FRAME_MS = 50

# Calibrated on 70 real Sound Library clips + synthetic cases:
# - True silence / <= 16-bit 1 LSB (-96 dBFS): silent (baseline only, no boost)
# - Faint LFE (-81..-59 dBFS) & music fade-out tail (-45 dBFS): low
# - Quiet natural ambience (-34..-31 dBFS), normal ambience (-16 dBFS),
#   and short transients with long silence: normal
SILENCE_PEAK_DB = -96.0
LOW_PEAK_DB = -36.0
LOW_ACTIVE_RMS_DB = -46.0
ACTIVE_GATE_REL_DB = 20.0
ACTIVE_GATE_FLOOR_DB = -110.0

# Boost audition targets and hard safety limits
TARGET_ACTIVE_RMS_DB = -20.0
TARGET_PEAK_DB = -3.0
MIN_BOOST_DB = 6.0
MAX_BOOST_DB = 60.0
OUTPUT_CEILING_DB = -1.0


def _lin_to_db(val: float) -> float:
    return float(20.0 * math.log10(max(float(val), 1e-12)))


def analyze_pcm(
    samples: np.ndarray, sr: int = DECODE_SR, buckets: int = WAVE_BUCKETS
) -> dict:
    """Analyze multi-channel float32 PCM samples (shape (N, C) or (N,)).

    Uses per-channel absolute peaks and per-channel frame RMS so phase-inverted
    stereo (R = -L) never cancels out.
    """
    arr = np.asarray(samples, dtype=np.float32)
    if arr.ndim == 1:
        arr = arr[:, None]
    if arr.size == 0 or arr.shape[0] == 0:
        return {
            "v": WAVE_VERSION,
            "scale": WAVE_SCALE,
            "peaks": [0.0] * buckets,
            "peak_db": None,
            "active_rms_db": None,
            "level": "silent",
            "boost_db": 0.0,
        }

    # Per-channel max amplitude at each sample instant (no mono downmix)
    ch_max = np.abs(arr).max(axis=1)
    peak_lin = float(ch_max.max())

    # Fixed digital level mapping: sqrt(min(1.0, bucket_peak)), never divided by clip max
    pad = (-len(ch_max)) % buckets
    if len(ch_max) < buckets:
        pad = buckets - len(ch_max)
    padded = np.pad(ch_max, (0, pad)) if pad else ch_max
    bucket_peaks = padded.reshape(buckets, -1).max(axis=1)
    mapped = np.sqrt(np.clip(bucket_peaks, 0.0, 1.0))
    peaks_list = [round(float(x), 4) for x in mapped]

    if peak_lin <= 10.0 ** (SILENCE_PEAK_DB / 20.0):
        return {
            "v": WAVE_VERSION,
            "scale": WAVE_SCALE,
            "peaks": [0.0] * buckets,
            "peak_db": None,
            "active_rms_db": None,
            "level": "silent",
            "boost_db": 0.0,
        }

    peak_db = _lin_to_db(peak_lin)

    # Active sustained level: 50 ms frames with 50% overlap (25 ms hop),
    # taking max channel RMS per frame to avoid phase-cancellation or pan bias.
    win = max(1, int(round(sr * FRAME_MS / 1000.0)))
    hop = max(1, win // 2)
    n_samples = arr.shape[0]
    if n_samples < win:
        frm_rms = np.array(
            [float(np.sqrt(np.mean(arr * arr, axis=0)).max())], dtype=np.float64
        )
    else:
        starts = range(0, n_samples - win + 1, hop)
        rms_vals = []
        for s in starts:
            seg = arr[s : s + win]
            rms_vals.append(float(np.sqrt(np.mean(seg * seg, axis=0)).max()))
        frm_rms = np.asarray(rms_vals, dtype=np.float64)

    max_frm_rms = float(frm_rms.max()) if frm_rms.size else 0.0
    gate_thr = max(
        max_frm_rms * (10.0 ** (-ACTIVE_GATE_REL_DB / 20.0)),
        10.0 ** (ACTIVE_GATE_FLOOR_DB / 20.0),
    )
    active = frm_rms[frm_rms >= gate_thr]
    if active.size == 0:
        active = frm_rms[frm_rms > 0.0]
    active_rms = float(np.sqrt(np.mean(active * active))) if active.size else 0.0
    active_rms_db = _lin_to_db(active_rms) if active_rms > 0.0 else SILENCE_PEAK_DB

    if peak_db <= LOW_PEAK_DB and active_rms_db <= LOW_ACTIVE_RMS_DB:
        level = "low"
        gain_for_rms = TARGET_ACTIVE_RMS_DB - active_rms_db
        gain_for_peak = TARGET_PEAK_DB - peak_db
        boost_db = min(
            MAX_BOOST_DB, max(MIN_BOOST_DB, min(gain_for_rms, gain_for_peak))
        )
        boost_db = round(float(boost_db), 1)
    else:
        level = "normal"
        boost_db = 0.0

    return {
        "v": WAVE_VERSION,
        "scale": WAVE_SCALE,
        "peaks": peaks_list,
        "peak_db": round(peak_db, 1),
        "active_rms_db": round(active_rms_db, 1),
        "level": level,
        "boost_db": boost_db,
    }


def analyze_media_file(
    ffmpeg_path: str, media_path: Path, *, max_seconds: int | None = None
) -> dict:
    """Decode stereo at the production analysis rate, optionally capped to a prefix."""
    limit = [] if max_seconds is None else ["-t", str(max_seconds)]
    raw = sp.check_output(
        [
            str(ffmpeg_path),
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(media_path),
            *limit,
            "-vn",
            "-ar",
            str(DECODE_SR),
            "-ac",
            "2",
            "-f",
            "f32le",
            "-",
        ],
        timeout=25 if max_seconds is None else 40,
    )
    arr = np.frombuffer(raw, "<f4")
    samples = arr[: (len(arr) // 2) * 2].reshape(-1, 2)
    payload = analyze_pcm(samples)
    if max_seconds is not None:
        duration = round(len(samples) / float(DECODE_SR), 1)
        payload["duration"] = duration
        if duration >= max_seconds - 0.2:
            payload["capped"] = True
    return payload
