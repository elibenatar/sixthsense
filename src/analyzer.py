"""Real-time audio analyzer for guitar chord, strum, and tempo detection."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np

from src.midi_out import NOTE_NAMES

# Chord interval templates (semitones from root) and per-tone weights.
CHORD_TEMPLATES: dict[str, tuple[tuple[int, float], ...]] = {
    "maj": ((0, 1.0), (4, 0.85), (7, 0.90)),
    "min": ((0, 1.0), (3, 0.85), (7, 0.90)),
    "7": ((0, 1.0), (4, 0.80), (7, 0.85), (10, 0.75)),
}

_ZERO_CHROMA: tuple[float, ...] = (0.0,) * 12


@dataclass(frozen=True)
class ChordDetection:
    """Result of analyzing one audio frame."""

    chord_name: str | None
    root: int | None
    quality: str | None
    confidence: float
    rms: float
    strum_detected: bool
    bpm: float | None
    detected_midi: int | None = None
    chroma: tuple[float, ...] = _ZERO_CHROMA


def _build_templates() -> tuple[list[tuple[str, int, str, float]], np.ndarray, np.ndarray]:
    """Precompute normalized 12-bin chord template vectors and in-chord masks."""
    labels: list[tuple[str, int, str, float]] = []
    vectors: list[np.ndarray] = []
    masks: list[np.ndarray] = []

    for root in range(12):
        for quality, intervals in CHORD_TEMPLATES.items():
            vec = np.zeros(12, dtype=np.float32)
            mask = np.zeros(12, dtype=np.float32)
            for semitone, weight in intervals:
                pc = (root + semitone) % 12
                vec[pc] = weight
                mask[pc] = 1.0
            norm = float(np.linalg.norm(vec))
            if norm > 0:
                vec /= norm
            suffix = "" if quality == "maj" else ("m" if quality == "min" else quality)
            bias = -0.05 if quality == "7" else 0.0
            labels.append((f"{NOTE_NAMES[root]}{suffix}", root, quality, bias))
            vectors.append(vec)
            masks.append(mask)

    return labels, np.vstack(vectors), np.vstack(masks)


_LABELS, _TEMPLATE_MATRIX, _IN_CHORD_MASK = _build_templates()
_OUT_CHORD_MASK = 1.0 - _IN_CHORD_MASK
_ROOTS = np.array([item[1] for item in _LABELS], dtype=np.int32)
_BIASES = np.array([item[3] for item in _LABELS], dtype=np.float32)
_IS_SEVENTH = np.array([item[2] == "7" for item in _LABELS], dtype=bool)
_LABEL_TO_IDX = {item[0]: idx for idx, item in enumerate(_LABELS)}


TRACKING_MODES = ("strum_lock", "individual", "continuous")


class AudioAnalyzer:
    """Converts mono audio chunks into chord, strum, pitch, and BPM estimates."""

    def __init__(
        self,
        sample_rate: int = 44100,
        window_size: int = 4096,
        noise_floor: float = 0.004,
        min_confidence: float = 0.55,
        hold_sec: float = 0.13,
        strum_settle_sec: float = 0.065,
        strum_lock_commit_sec: float = 0.115,
        hysteresis: float = 0.08,
        silence_reset_sec: float = 1.2,
        feedback_guard: bool = False,
        include_sevenths: bool = False,
        tracking_mode: str = "strum_lock",
    ) -> None:
        if tracking_mode not in TRACKING_MODES:
            raise ValueError(f"Unknown tracking_mode '{tracking_mode}'. Choose from: {', '.join(TRACKING_MODES)}")
        self.sample_rate = sample_rate
        self.window_size = window_size
        self.noise_floor = noise_floor
        self.min_confidence = min_confidence
        self.hold_sec = hold_sec
        self.strum_settle_sec = strum_settle_sec
        self.strum_lock_commit_sec = strum_lock_commit_sec
        self.hysteresis = hysteresis
        self.silence_reset_sec = silence_reset_sec
        self.feedback_guard = feedback_guard
        self.include_sevenths = include_sevenths
        self.tracking_mode = tracking_mode

        self.rms_window_samples = max(256, min(window_size, int(round(sample_rate * 0.022))))

        self._buffer = np.zeros(window_size, dtype=np.float32)
        self._windowed = np.zeros(window_size, dtype=np.float32)
        self._hann = np.hanning(window_size).astype(np.float32)

        self._freq_step = sample_rate / window_size
        self._min_bin = max(2, int(np.floor(75.0 / self._freq_step)))
        self._max_bin = min(window_size // 2 - 2, int(np.ceil(1400.0 / self._freq_step)))
        self._bass_max_bin = min(self._max_bin, int(np.ceil(230.0 / self._freq_step)))

        self._chroma_smooth = np.zeros(12, dtype=np.float32)
        self._prev_rms = 0.0
        self._last_time: float | None = None
        self._last_strum_time = -10.0
        self._silence_since: float | None = None
        self._strum_times: deque[float] = deque(maxlen=12)
        self._smoothed_bpm: float | None = None
        self._elapsed_time = 0.0

        self._candidate_label: str | None = None
        self._candidate_since: float = 0.0
        self._stable_chord: tuple[str, int, str] | None = None
        self._strum_window_open: bool = False
        self._window_best: tuple[str, int, str] | None = None
        self._window_best_score: float = -1.0

    def reset(self) -> None:
        """Reset internal buffers and smoothing state."""
        self._buffer.fill(0.0)
        self._chroma_smooth.fill(0.0)
        self._prev_rms = 0.0
        self._last_time = None
        self._last_strum_time = -10.0
        self._silence_since = None
        self._strum_times.clear()
        self._smoothed_bpm = None
        self._elapsed_time = 0.0
        self._candidate_label = None
        self._candidate_since = 0.0
        self._stable_chord = None
        self._strum_window_open = False
        self._window_best = None
        self._window_best_score = -1.0

    def _estimate_bpm(self, update_smoothing: bool = False) -> float | None:
        """Estimate tempo in BPM from recent strum onset intervals with outlier rejection and smoothing."""
        if len(self._strum_times) < 3:
            return self._smoothed_bpm
        intervals = np.diff(np.array(self._strum_times, dtype=np.float64))
        valid = intervals[(intervals >= 0.25) & (intervals <= 1.5)]
        if len(valid) < 2:
            return self._smoothed_bpm

        # Reject stray double-scrapes or missed beats outside 0.65x..1.45x of median interval.
        med = float(np.median(valid))
        inliers = valid[(valid >= med * 0.65) & (valid <= med * 1.45)]
        use_intervals = inliers if len(inliers) >= 2 else valid
        raw_bpm = 60.0 / float(np.median(use_intervals))
        while raw_bpm < 60.0:
            raw_bpm *= 2.0
        while raw_bpm > 170.0:
            raw_bpm /= 2.0

        if not update_smoothing:
            return round(self._smoothed_bpm if self._smoothed_bpm is not None else raw_bpm, 1)

        if self._smoothed_bpm is None:
            self._smoothed_bpm = raw_bpm
        else:
            delta = raw_bpm - self._smoothed_bpm
            step = max(-12.0, min(12.0, delta * 0.30))
            self._smoothed_bpm = max(60.0, min(170.0, self._smoothed_bpm + step))
        return round(self._smoothed_bpm, 1)

    def process_chunk(
        self,
        chunk: np.ndarray,
        timestamp: float | None = None,
        active_midi_notes: set[int] | None = None,
        last_piano_trigger_time: float = -10.0,
    ) -> ChordDetection:
        """Analyze one mono float32 audio chunk and return the detected musical state."""
        n = len(chunk)
        if timestamp is None:
            self._elapsed_time += n / self.sample_rate
            now = self._elapsed_time
        else:
            now = timestamp

        dt = (n / self.sample_rate) if self._last_time is None else max(0.005, min(0.12, now - self._last_time))
        self._last_time = now

        # In-place ring shift (zero allocation).
        if n >= self.window_size:
            self._buffer[:] = chunk[-self.window_size :]
        else:
            self._buffer[:-n] = self._buffer[n:]
            self._buffer[-n:] = chunk

        # Sample-rate-derived ~22ms RMS window for consistent onset latency across 44.1k/48k/96k.
        recent = chunk[-min(self.rms_window_samples, n) :]
        rms = float(np.sqrt(np.mean(np.square(recent, dtype=np.float64))))
        in_blanking = self.feedback_guard and (now - last_piano_trigger_time) < 0.16
        strum_detected = False
        if (
            self.tracking_mode != "individual"
            and not in_blanking
            and rms > self.noise_floor * 1.8
            and rms > self._prev_rms * 1.45
            and (now - self._last_strum_time) > 0.14
        ):
            strum_detected = True
            if (now - self._last_strum_time) > 4.0:
                self._strum_times.clear()
                self._smoothed_bpm = None
            self._last_strum_time = now
            self._strum_times.append(now)
            self._estimate_bpm(update_smoothing=True)
            self._strum_window_open = True
            self._window_best = None
            self._window_best_score = -1.0
            self._chroma_smooth *= 0.20

        rms_alpha = float(1.0 - np.exp(-dt / 0.12))
        self._prev_rms = (1.0 - rms_alpha) * self._prev_rms + rms_alpha * rms

        if rms < self.noise_floor:
            if self._silence_since is None:
                self._silence_since = now
            elif (now - self._silence_since) >= self.silence_reset_sec:
                self._stable_chord = None
                self._strum_window_open = False
                self._window_best = None
                self._window_best_score = -1.0
                self._buffer.fill(0.0)
                self._chroma_smooth.fill(0.0)
            decay = float(np.exp(-dt / 0.08))
            self._chroma_smooth *= decay
            self._candidate_label = None
            return ChordDetection(
                chord_name=None,
                root=None,
                quality=None,
                confidence=0.0,
                rms=rms,
                strum_detected=False,
                bpm=self._estimate_bpm(),
                detected_midi=None,
                chroma=_ZERO_CHROMA,
            )

        self._silence_since = None

        np.multiply(self._buffer, self._hann, out=self._windowed)
        spectrum = np.abs(np.fft.rfft(self._windowed))
        mag_db = 20.0 * np.log10(np.maximum(spectrum, 1e-9))

        # Vectorized local spectral peak picking with parabolic frequency interpolation.
        band_db = mag_db[self._min_bin : self._max_bin + 1]
        avg_db = float(np.mean(band_db))
        max_db = float(np.max(band_db))
        peak_threshold_db = max(avg_db + 6.0, max_db - 28.0)

        left = mag_db[self._min_bin - 1 : self._max_bin]
        right = mag_db[self._min_bin + 1 : self._max_bin + 2]
        peak_mask = (band_db >= peak_threshold_db) & (band_db >= left) & (band_db >= right)
        peak_rel = np.flatnonzero(peak_mask)

        chroma = np.zeros(12, dtype=np.float32)
        bass_pc = -1
        detected_midi: int | None = None

        if peak_rel.size > 0:
            peak_idx = peak_rel + self._min_bin
            v = mag_db[peak_idx]
            l_val = np.maximum(-120.0, mag_db[peak_idx - 1])
            r_val = np.maximum(-120.0, mag_db[peak_idx + 1])
            denom = l_val - 2.0 * v + r_val
            delta = np.where(np.abs(denom) > 1e-6, 0.5 * (l_val - r_val) / denom, 0.0)
            delta = np.clip(delta, -0.5, 0.5)

            freqs = (peak_idx + delta) * self._freq_step
            midis = np.rint(69.0 + 12.0 * np.log2(freqs / 440.0)).astype(np.int32)
            pcs = midis % 12
            weights = np.power(10.0, (v - peak_threshold_db) / 20.0).astype(np.float32)
            np.add.at(chroma, pcs, weights)

            bass_sel = peak_idx <= self._bass_max_bin
            if np.any(bass_sel):
                bass_sub_idx = int(np.argmax(v[bass_sel]))
                bass_pc = int(pcs[bass_sel][bass_sub_idx])

            strongest_db = float(np.max(v))
            fund_sel = (v >= strongest_db - 10.0) & (freqs >= 80.0) & (freqs <= 1100.0)
            if np.any(fund_sel):
                fund_freqs = freqs[fund_sel]
                fund_midis = midis[fund_sel]
                detected_midi = int(fund_midis[int(np.argmin(fund_freqs))])

        since_strum = now - self._last_strum_time

        # Feedback Guard: soften attenuation to -20% right after a fresh guitar strum so shared
        # chord tones (G -> Em, G -> C) remain clear, then apply -45% during steady sustain.
        if self.feedback_guard and active_midi_notes:
            atten = 0.80 if since_strum <= 0.22 else 0.55
            sounding_pcs = {note % 12 for note in active_midi_notes}
            for pc in sounding_pcs:
                chroma[pc] *= atten

        tau = 0.16 if self.tracking_mode == "individual" else 0.065
        alpha = float(1.0 - np.exp(-dt / tau))
        self._chroma_smooth = (1.0 - alpha) * self._chroma_smooth + alpha * chroma

        max_c = float(np.max(self._chroma_smooth))
        display_chroma = tuple(float(x / max_c) for x in self._chroma_smooth) if max_c > 1e-6 else _ZERO_CHROMA

        norm = float(np.linalg.norm(self._chroma_smooth))
        if norm <= 1e-6:
            return ChordDetection(
                chord_name=self._stable_chord[0] if self._stable_chord else None,
                root=self._stable_chord[1] if self._stable_chord else None,
                quality=self._stable_chord[2] if self._stable_chord else None,
                confidence=0.0,
                rms=rms,
                strum_detected=strum_detected,
                bpm=self._estimate_bpm(),
                detected_midi=detected_midi,
                chroma=display_chroma,
            )

        chroma_unit = self._chroma_smooth / norm
        dots = _TEMPLATE_MATRIX @ chroma_unit
        out_penalties = (_OUT_CHORD_MASK @ chroma_unit) * 0.22
        bass_bonus = np.where(_ROOTS == bass_pc, 0.12, 0.0) if bass_pc >= 0 else 0.0
        scores = np.clip(dots - out_penalties + bass_bonus + _BIASES, 0.0, 1.0)

        if not self.include_sevenths:
            scores = np.where(_IS_SEVENTH, -1.0, scores)

        if self._stable_chord is not None:
            stable_idx = _LABEL_TO_IDX.get(self._stable_chord[0])
            if stable_idx is not None and scores[stable_idx] >= 0.0:
                margin = 0.025 if since_strum < 0.28 else self.hysteresis
                scores[stable_idx] = min(1.0, scores[stable_idx] + margin)

        best_idx = int(np.argmax(scores))
        confidence = float(scores[best_idx])
        best_label, best_root, best_quality, _ = _LABELS[best_idx]

        # Wait ~65ms after strum so fresh notes dominate the 4096-sample Hann window.
        if self.tracking_mode != "individual" and since_strum < self.strum_settle_sec:
            return ChordDetection(
                chord_name=self._stable_chord[0] if self._stable_chord else None,
                root=self._stable_chord[1] if self._stable_chord else None,
                quality=self._stable_chord[2] if self._stable_chord else None,
                confidence=confidence,
                rms=rms,
                strum_detected=strum_detected,
                bpm=self._estimate_bpm(),
                detected_midi=detected_midi,
                chroma=display_chroma,
            )

        # In strum_lock mode, pick the highest-confidence candidate across ~65-115ms before committing.
        if self.tracking_mode == "strum_lock":
            if self._stable_chord is not None and (not self._strum_window_open or since_strum > 0.28):
                self._strum_window_open = False
                return ChordDetection(
                    chord_name=self._stable_chord[0],
                    root=self._stable_chord[1],
                    quality=self._stable_chord[2],
                    confidence=confidence,
                    rms=rms,
                    strum_detected=strum_detected,
                    bpm=self._estimate_bpm(),
                    detected_midi=detected_midi,
                    chroma=display_chroma,
                )

            if confidence >= self.min_confidence and confidence >= self._window_best_score:
                self._window_best_score = confidence
                self._window_best = (best_label, best_root, best_quality)

            if self._window_best is not None and (
                since_strum >= self.strum_lock_commit_sec or self._stable_chord is None
            ):
                if since_strum >= self.strum_lock_commit_sec or self._window_best_score >= 0.72:
                    self._stable_chord = self._window_best
                    if since_strum >= self.strum_lock_commit_sec:
                        self._strum_window_open = False

            return ChordDetection(
                chord_name=self._stable_chord[0] if self._stable_chord else None,
                root=self._stable_chord[1] if self._stable_chord else None,
                quality=self._stable_chord[2] if self._stable_chord else None,
                confidence=confidence,
                rms=rms,
                strum_detected=strum_detected,
                bpm=self._estimate_bpm(),
                detected_midi=detected_midi,
                chroma=display_chroma,
            )

        if confidence < self.min_confidence:
            return ChordDetection(
                chord_name=self._stable_chord[0] if self._stable_chord else None,
                root=self._stable_chord[1] if self._stable_chord else None,
                quality=self._stable_chord[2] if self._stable_chord else None,
                confidence=confidence,
                rms=rms,
                strum_detected=strum_detected,
                bpm=self._estimate_bpm(),
                detected_midi=detected_midi,
                chroma=display_chroma,
            )

        if best_label != self._candidate_label:
            self._candidate_label = best_label
            self._candidate_since = now

        required_hold = (
            max(self.hold_sec, 0.20)
            if self.tracking_mode == "individual"
            else (0.065 if since_strum < 0.30 else self.hold_sec)
        )

        if (now - self._candidate_since) >= required_hold or self._stable_chord is None:
            self._stable_chord = (best_label, best_root, best_quality)

        chord_name, root, quality = self._stable_chord
        return ChordDetection(
            chord_name=chord_name,
            root=root,
            quality=quality,
            confidence=confidence,
            rms=rms,
            strum_detected=strum_detected,
            bpm=self._estimate_bpm(),
            detected_midi=detected_midi,
            chroma=display_chroma,
        )
