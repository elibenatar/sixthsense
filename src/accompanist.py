"""Musical accompaniment engine with voice leading and 8 styles for SixthSense."""

from __future__ import annotations

import time

from src.analyzer import ChordDetection
from src.midi_out import MidiOutput

STYLES = (
    "sustained",
    "ballad",
    "arpeggio",
    "bass",
    "reggae_skank",
    "blues_shuffle",
    "alberti",
    "coldplay_pulse",
)


def _chord_intervals(quality: str) -> tuple[int, ...]:
    if quality == "min":
        return (0, 3, 7)
    if quality == "7":
        return (0, 4, 7, 10)
    return (0, 4, 7)


def _candidate_inversions(root: int, quality: str) -> list[list[int]]:
    """Generate close-position chord inversions comfortably centered around C4-E5."""
    intervals = _chord_intervals(quality)
    base = [60 + root + iv for iv in intervals]
    candidates: list[list[int]] = []

    for oct_shift in (-12, 0, 12):
        shifted = [n + oct_shift for n in base]
        for inv in range(len(shifted)):
            voicing = list(shifted)
            for k in range(inv):
                voicing[k] += 12
            voicing.sort()
            if voicing[0] >= 55 and voicing[-1] <= 79:
                candidates.append(voicing)

    if not candidates:
        candidates.append([n - 12 if n > 79 else n for n in base])
    return candidates


def build_voicing(
    root: int,
    quality: str,
    prev_chord: list[int] | None = None,
    voice_leading: bool = True,
) -> tuple[int, list[int]]:
    """Build a piano bass note and voice-led right-hand chord voicing."""
    bass_note = 48 + root  # C3..B3
    if bass_note > 55:
        bass_note -= 12  # Keep bass warm around G#2..G3

    if not voice_leading or not prev_chord:
        intervals = _chord_intervals(quality)
        chord_notes = [60 + root + iv for iv in intervals]
        return bass_note, chord_notes

    candidates = _candidate_inversions(root, quality)
    prev_sorted = sorted(prev_chord)

    def cost(voicing: list[int]) -> float:
        # Total voice movement distance + gentle center-of-gravity pull near MIDI 65 (F4).
        move = 0.0
        for note in voicing:
            move += min(abs(note - p) for p in prev_sorted)
        for p in prev_sorted:
            move += min(abs(p - note) for note in voicing)
        center = sum(voicing) / len(voicing)
        return move + 0.15 * abs(center - 65.0)

    best = min(candidates, key=cost)
    return bass_note, best


class Accompanist:
    """Translates detected chords and strums into real-time piano MIDI patterns."""

    def __init__(
        self,
        style: str = "ballad",
        default_bpm: float = 90.0,
        silence_timeout: float = 1.4,
        voice_leading: bool = True,
    ) -> None:
        if style not in STYLES:
            raise ValueError(f"Unknown style '{style}'. Choose from: {', '.join(STYLES)}")
        self.style = style
        self.default_bpm = default_bpm
        self.silence_timeout = silence_timeout
        self.voice_leading = voice_leading

        self._current_chord: str | None = None
        self._current_root: int | None = None
        self._current_quality: str | None = None
        self._current_bass: int | None = None
        self._current_voicing: list[int] | None = None
        self._last_sound_time: float = time.monotonic()
        self._last_step_time: float = 0.0
        self.last_trigger_time: float = -10.0
        self._staccato_off_time: float | None = None
        self._step_index: int = 0

    def reset(self, midi: MidiOutput | None = None) -> None:
        """Reset chord state and silence notes."""
        if midi is not None:
            midi.all_notes_off()
        self._current_chord = None
        self._current_root = None
        self._current_quality = None
        self._current_bass = None
        self._current_voicing = None
        self._staccato_off_time = None
        self._step_index = 0

    def _subdivision_sec(self, beat_sec: float) -> float:
        if self.style in ("arpeggio", "reggae_skank", "alberti", "coldplay_pulse"):
            return beat_sec / 2.0
        if self.style == "blues_shuffle":
            # Subtle 60/40 swing on eighth notes.
            return beat_sec * (0.60 if self._step_index % 2 == 0 else 0.40)
        return beat_sec

    def update(
        self,
        detection: ChordDetection,
        midi: MidiOutput,
        now: float | None = None,
    ) -> None:
        """Update MIDI accompaniment based on the latest audio analysis."""
        now = time.monotonic() if now is None else now

        # Handle scheduled staccato releases (for reggae_skank, etc.).
        if self._staccato_off_time is not None and now >= self._staccato_off_time:
            midi.release_active_notes()
            self._staccato_off_time = None

        if detection.chord_name is None or detection.root is None or detection.quality is None:
            if self._current_chord is not None and (now - self._last_sound_time) > self.silence_timeout:
                self.reset(midi)
            return

        self._last_sound_time = now
        chord_changed = detection.chord_name != self._current_chord
        bpm = detection.bpm or self.default_bpm
        beat_sec = 60.0 / bpm

        if chord_changed:
            self._current_chord = detection.chord_name
            self._current_root = detection.root
            self._current_quality = detection.quality
            self._current_bass, self._current_voicing = build_voicing(
                detection.root,
                detection.quality,
                prev_chord=self._current_voicing,
                voice_leading=self.voice_leading,
            )
            self._step_index = 0
            self._trigger_step(midi, is_new_chord=True, now=now, beat_sec=beat_sec)
            self._last_step_time = now
            self.last_trigger_time = now
            return

        subdivision = self._subdivision_sec(beat_sec)

        if detection.strum_detected and self.style in ("sustained", "ballad"):
            self._step_index += 1
            self._trigger_step(midi, is_new_chord=False, now=now, beat_sec=beat_sec)
            self._last_step_time = now
            self.last_trigger_time = now
        elif self.style != "sustained" and (now - self._last_step_time) >= subdivision:
            self._step_index += 1
            self._trigger_step(midi, is_new_chord=False, now=now, beat_sec=beat_sec)
            self._last_step_time = now
            self.last_trigger_time = now

    def _trigger_step(
        self,
        midi: MidiOutput,
        is_new_chord: bool,
        now: float,
        beat_sec: float,
    ) -> None:
        """Play the next pattern step for the active chord and style."""
        if self._current_root is None or self._current_quality is None:
            return

        if self._current_bass is None or self._current_voicing is None:
            self._current_bass, self._current_voicing = build_voicing(
                self._current_root,
                self._current_quality,
                prev_chord=self._current_voicing,
                voice_leading=self.voice_leading,
            )
        bass_note = self._current_bass
        chord_notes = self._current_voicing
        self._staccato_off_time = None

        if self.style == "sustained":
            if is_new_chord:
                midi.release_active_notes()
                midi.note_on(bass_note, velocity=75)
                midi.play_notes(chord_notes, velocity=70)
            return

        if self.style == "ballad":
            midi.release_active_notes()
            if self._step_index % 4 == 0:
                midi.note_on(bass_note, velocity=82)
                midi.play_notes(chord_notes, velocity=72)
            else:
                midi.play_notes(chord_notes, velocity=58)
            return

        if self.style == "arpeggio":
            pattern = [bass_note] + chord_notes + [chord_notes[0] + 12]
            note = pattern[self._step_index % len(pattern)]
            midi.release_active_notes()
            midi.note_on(note, velocity=76)
            return

        if self.style == "bass":
            fifth = bass_note + 7
            note = bass_note if self._step_index % 2 == 0 else fifth
            midi.release_active_notes()
            midi.note_on(note, velocity=85)
            return

        if self.style == "reggae_skank":
            # Off-beat crisp chord chop on odd eighth-notes, deep bass root on beat 1.
            midi.release_active_notes()
            if self._step_index % 2 == 1:
                midi.play_notes(chord_notes, velocity=82)
                self._staccato_off_time = now + min(0.14, beat_sec * 0.22)
            elif self._step_index % 4 == 0:
                midi.note_on(bass_note, velocity=78)
                self._staccato_off_time = now + min(0.20, beat_sec * 0.35)
            return

        if self.style == "blues_shuffle":
            # Classic swung boogie: Root+5th -> Root+6th in left hand + occasional right-hand stab.
            midi.release_active_notes()
            step = self._step_index % 4
            if step in (0, 1):
                midi.play_notes([bass_note, bass_note + 7], velocity=82 if step == 0 else 68)
            else:
                midi.play_notes([bass_note, bass_note + 9], velocity=80 if step == 2 else 68)
            if step in (0, 3):
                midi.play_notes(chord_notes[:3], velocity=66 if step == 0 else 58)
            return

        if self.style == "alberti":
            # Rolling Root -> 5th -> 3rd -> 5th pop/classical pattern.
            c0 = chord_notes[0]
            c1 = chord_notes[1] if len(chord_notes) > 1 else c0 + 4
            c2 = chord_notes[2] if len(chord_notes) > 2 else c0 + 7
            pattern = (c0, c2, c1, c2)
            midi.release_active_notes()
            if self._step_index % 4 == 0:
                midi.note_on(bass_note, velocity=76)
            midi.note_on(pattern[self._step_index % 4], velocity=72)
            return

        if self.style == "coldplay_pulse":
            # Driving steady eighth-note chord pulses with dynamic accents on 1 and 5.
            midi.release_active_notes()
            step = self._step_index % 8
            vel = 84 if step in (0, 4) else (68 if step % 2 == 0 else 60)
            if step in (0, 4):
                midi.note_on(bass_note, velocity=82)
            midi.play_notes(chord_notes, velocity=vel)
