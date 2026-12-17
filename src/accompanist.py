"""Musical accompaniment engine for SixthSense."""

from __future__ import annotations

import time

from src.analyzer import ChordDetection
from src.midi_out import MidiOutput

STYLES = ("sustained", "ballad", "arpeggio", "bass")


def build_voicing(root: int, quality: str) -> tuple[int, list[int]]:
    """Build a piano bass note and right-hand chord voicing in MIDI note numbers."""
    bass_note = 48 + root  # C3..B3
    if bass_note > 55:
        bass_note -= 12  # Keep bass warm around G2..G3

    if quality == "min":
        intervals = (0, 3, 7)
    elif quality == "7":
        intervals = (0, 4, 7, 10)
    else:
        intervals = (0, 4, 7)

    chord_notes = [60 + root + interval for interval in intervals]  # C4+
    return bass_note, chord_notes


class Accompanist:
    """Translates detected chords and strums into real-time piano MIDI patterns."""

    def __init__(
        self,
        style: str = "ballad",
        default_bpm: float = 90.0,
        silence_timeout: float = 1.4,
    ) -> None:
        if style not in STYLES:
            raise ValueError(f"Unknown style '{style}'. Choose from: {', '.join(STYLES)}")
        self.style = style
        self.default_bpm = default_bpm
        self.silence_timeout = silence_timeout

        self._current_chord: str | None = None
        self._current_root: int | None = None
        self._current_quality: str | None = None
        self._last_sound_time: float = time.monotonic()
        self._last_step_time: float = 0.0
        self.last_trigger_time: float = -10.0
        self._step_index: int = 0

    def update(
        self,
        detection: ChordDetection,
        midi: MidiOutput,
        now: float | None = None,
    ) -> None:
        """Update MIDI accompaniment based on the latest audio analysis."""
        now = time.monotonic() if now is None else now

        if detection.chord_name is None or detection.root is None or detection.quality is None:
            if self._current_chord is not None and (now - self._last_sound_time) > self.silence_timeout:
                midi.all_notes_off()
                self._current_chord = None
                self._current_root = None
                self._current_quality = None
            return

        self._last_sound_time = now
        chord_changed = detection.chord_name != self._current_chord

        if chord_changed:
            self._current_chord = detection.chord_name
            self._current_root = detection.root
            self._current_quality = detection.quality
            self._step_index = 0
            self._trigger_step(midi, is_new_chord=True)
            self._last_step_time = now
            self.last_trigger_time = now
            return

        bpm = detection.bpm or self.default_bpm
        beat_sec = 60.0 / bpm
        subdivision = beat_sec / 2.0 if self.style == "arpeggio" else beat_sec

        if detection.strum_detected and self.style in ("sustained", "ballad"):
            self._trigger_step(midi, is_new_chord=False)
            self._last_step_time = now
            self.last_trigger_time = now
            self._step_index += 1
        elif self.style != "sustained" and (now - self._last_step_time) >= subdivision:
            self._trigger_step(midi, is_new_chord=False)
            self._last_step_time = now
            self.last_trigger_time = now
            self._step_index += 1

    def _trigger_step(self, midi: MidiOutput, is_new_chord: bool) -> None:
        """Play the next pattern step for the active chord and style."""
        if self._current_root is None or self._current_quality is None:
            return

        bass_note, chord_notes = build_voicing(self._current_root, self._current_quality)

        if self.style == "sustained":
            if is_new_chord:
                midi.all_notes_off()
                midi.note_on(bass_note, velocity=75)
                midi.play_notes(chord_notes, velocity=70)
            return

        if self.style == "ballad":
            midi.all_notes_off()
            if self._step_index % 2 == 0:
                midi.note_on(bass_note, velocity=82)
                midi.play_notes(chord_notes, velocity=72)
            else:
                midi.play_notes(chord_notes, velocity=58)
            return

        if self.style == "arpeggio":
            pattern = [bass_note] + chord_notes + [chord_notes[0] + 12]
            note = pattern[self._step_index % len(pattern)]
            midi.all_notes_off()
            midi.note_on(note, velocity=76)
            return

        if self.style == "bass":
            fifth = bass_note + 7
            note = bass_note if self._step_index % 2 == 0 else fifth
            midi.all_notes_off()
            midi.note_on(note, velocity=85)
