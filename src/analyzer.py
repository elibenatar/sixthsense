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
    "7": ((0, 1.0), (4, 0.80), (7, 0.85), (10, 0.70)),
}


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


def _build_template_matrix() -> tuple[list[tuple[str, int, str]], np.ndarray]:
    """Precompute normalized 12-bin chord template vectors for all 12 roots."""
    labels: list[tuple[str, int, str]] = []
    vectors: list[np.ndarray] = []

    for root in range(12):
        for quality, intervals in CHORD_TEMPLATES.items():
            vec = np.zeros(12, dtype=np.float32)
            for semitone, weight in intervals:
                vec[(root + semitone) % 12] = weight
            norm = float(np.linalg.norm(vec))
            if norm > 0:
                vec /= norm
            suffix = "" if quality == "maj" else ("m" if quality == "min" else quality)
            labels.append((f"{NOTE_NAMES[root]}{suffix}", root, quality))
            vectors.append(vec)

    return labels, np.vstack(vectors)


_LABELS, _TEMPLATE_MATRIX = _build_template_matrix()


class AudioAnalyzer:
    """Converts mono audio chunks into chord, strum, and BPM estimates."""

    def __init__(
        self,
        sample_rate: int = 44100,
        window_size: int = 8192,
        noise_floor: float = 0.008,
        min_confidence: float = 0.62,
        stability_frames: int = 2,
    ) -> None:
        self.sample_rate = sample_rate
        self.window_size = window_size
        self.noise_floor = noise_floor
        self.min_confidence = min_confidence
        self.stability_frames = stability_frames

        self._buffer = np.zeros(window_size, dtype=np.float32)
        self._hann = np.hanning(window_size).astype(np.float32)

        freqs = np.fft.rfftfreq(window_size, d=1.0 / sample_rate)
        valid = (freqs >= 75.0) & (freqs <= 1200.0)
        self._valid_mask = valid
        valid_freqs = freqs[valid]
        midi_bins = np.round(69.0 + 12.0 * np.log2(valid_freqs / 440.0)).astype(int)
        self._pitch_classes = midi_bins % 12

        self._chroma_smooth = np.zeros(12, dtype=np.float32)
        self._prev_rms = 0.0
        self._last_strum_time = -10.0
        self._strum_times: deque[float] = deque(maxlen=12)
        self._elapsed_time = 0.0

        self._candidate_label: str | None = None
        self._candidate_count = 0
        self._stable_chord: tuple[str, int, str] | None = None

    def reset(self) -> None:
        """Reset internal buffers and smoothing state."""
        self._buffer.fill(0.0)
        self._chroma_smooth.fill(0.0)
        self._prev_rms = 0.0
        self._last_strum_time = -10.0
        self._strum_times.clear()
        self._elapsed_time = 0.0
        self._candidate_label = None
        self._candidate_count = 0
        self._stable_chord = None

    def _estimate_bpm(self) -> float | None:
        """Estimate tempo in BPM from recent strum onset intervals."""
        if len(self._strum_times) < 3:
            return None
        intervals = np.diff(np.array(self._strum_times, dtype=np.float64))
        valid = intervals[(intervals >= 0.25) & (intervals <= 1.5)]
        if len(valid) < 2:
            return None
        median_dt = float(np.median(valid))
        bpm = 60.0 / median_dt
        while bpm < 60.0:
            bpm *= 2.0
        while bpm > 170.0:
            bpm /= 2.0
        return round(bpm, 1)

    def process_chunk(self, chunk: np.ndarray, timestamp: float | None = None) -> ChordDetection:
        """Analyze one mono float32 audio chunk and return the detected musical state."""
        n = len(chunk)
        if timestamp is None:
            self._elapsed_time += n / self.sample_rate
            now = self._elapsed_time
        else:
            now = timestamp

        if n >= self.window_size:
            self._buffer[:] = chunk[-self.window_size :]
        else:
            self._buffer = np.roll(self._buffer, -n)
            self._buffer[-n:] = chunk

        rms = float(np.sqrt(np.mean(np.square(chunk, dtype=np.float64))))
        strum_detected = False
        if (
            rms > self.noise_floor * 2.0
            and rms > self._prev_rms * 1.75
            and (now - self._last_strum_time) > 0.16
        ):
            strum_detected = True
            self._last_strum_time = now
            self._strum_times.append(now)
        self._prev_rms = 0.7 * self._prev_rms + 0.3 * rms

        if rms < self.noise_floor:
            self._chroma_smooth *= 0.75
            self._candidate_label = None
            self._candidate_count = 0
            return ChordDetection(
                chord_name=None,
                root=None,
                quality=None,
                confidence=0.0,
                rms=rms,
                strum_detected=False,
                bpm=self._estimate_bpm(),
            )

        spectrum = np.abs(np.fft.rfft(self._buffer * self._hann))
        valid_mag = spectrum[self._valid_mask]

        chroma = np.zeros(12, dtype=np.float32)
        np.add.at(chroma, self._pitch_classes, valid_mag)

        # Fast attack on strum, smooth decay while ringing.
        alpha = 0.65 if strum_detected else 0.35
        self._chroma_smooth = (1.0 - alpha) * self._chroma_smooth + alpha * chroma

        norm = float(np.linalg.norm(self._chroma_smooth))
        if norm <= 1e-8:
            return ChordDetection(
                chord_name=None,
                root=None,
                quality=None,
                confidence=0.0,
                rms=rms,
                strum_detected=strum_detected,
                bpm=self._estimate_bpm(),
            )

        chroma_unit = self._chroma_smooth / norm
        scores = _TEMPLATE_MATRIX @ chroma_unit
        best_idx = int(np.argmax(scores))
        confidence = float(scores[best_idx])
        best_label, best_root, best_quality = _LABELS[best_idx]

        if confidence < self.min_confidence:
            return ChordDetection(
                chord_name=self._stable_chord[0] if self._stable_chord else None,
                root=self._stable_chord[1] if self._stable_chord else None,
                quality=self._stable_chord[2] if self._stable_chord else None,
                confidence=confidence,
                rms=rms,
                strum_detected=strum_detected,
                bpm=self._estimate_bpm(),
            )

        if best_label == self._candidate_label:
            self._candidate_count += 1
        else:
            self._candidate_label = best_label
            self._candidate_count = 1

        if strum_detected or self._candidate_count >= self.stability_frames:
            self._stable_chord = (best_label, best_root, best_quality)

        chord_name, root, quality = self._stable_chord if self._stable_chord else (best_label, best_root, best_quality)
        return ChordDetection(
            chord_name=chord_name,
            root=root,
            quality=quality,
            confidence=confidence,
            rms=rms,
            strum_detected=strum_detected,
            bpm=self._estimate_bpm(),
        )
