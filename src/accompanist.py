"""Musical accompaniment engine with voice leading, humanization, sustain pedal, and 8 styles."""

from __future__ import annotations

import random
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

# Styles that sound lush with sustain pedal (CC 64); crisp styles keep pedal up.
_SUSTAIN_STYLES = {"sustained", "ballad", "arpeggio", "alberti", "coldplay_pulse"}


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
    """Translates detected chords and strums into real-time humanized piano MIDI patterns."""

    def __init__(
        self,
        style: str = "ballad",
        default_bpm: float = 90.0,
        silence_timeout: float = 1.4,
        voice_leading: bool = True,
        humanize: bool = True,
        sustain_pedal: bool = True,
    ) -> None:
        if style not in STYLES:
            raise ValueError(f"Unknown style '{style}'. Choose from: {', '.join(STYLES)}")
        self.style = style
        self.default_bpm = default_bpm
        self.silence_timeout = silence_timeout
        self.voice_leading = voice_leading
        self.humanize = humanize
        self.sustain_pedal = sustain_pedal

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
        self._rng = random.Random()

    def _human_vel(self, base: int, spread: int = 5) -> int:
        if not self.humanize:
            return max(1, min(127, base))
        return max(20, min(120, base + self._rng.randint(-spread, spread)))

    def _chord_velocities(self, notes: list[int], base: int) -> list[int]:
        """Bring out the top note of a chord slightly and add gentle human velocity variation."""
        if not self.humanize or not notes:
            return [max(1, min(127, base))] * len(notes)
        vels: list[int] = []
        last_idx = len(notes) - 1
        for i in range(len(notes)):
            voice_bias = 5 if i == last_idx else (-2 if i > 0 else 0)
            vels.append(self._human_vel(base + voice_bias, spread=5))
        return vels

    def _chord_roll_sec(self, tight: bool = False) -> float:
        if not self.humanize:
            return 0.0
        return self._rng.uniform(0.002, 0.005) if tight else self._rng.uniform(0.007, 0.013)

    def reset(self, midi: MidiOutput | None = None) -> None:
        """Reset chord state, lift sustain pedal, and silence notes."""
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
        """Play the next pattern step with smooth sustain pedaling and humanization."""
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

        use_sustain = self.sustain_pedal and self.style in _SUSTAIN_STYLES
        if not use_sustain:
            midi.set_sustain(False)
        elif is_new_chord:
            # Lift sustain pedal cleanly on chord changes so previous harmony never bleeds into the new chord.
            midi.set_sustain(False)

        if self.style == "sustained":
            if is_new_chord:
                midi.release_active_notes()
                all_notes = [bass_note] + chord_notes
                vels = [self._human_vel(75)] + self._chord_velocities(chord_notes, 70)
                midi.play_notes(all_notes, velocities=vels, roll_sec=self._chord_roll_sec())
                if use_sustain:
                    midi.set_sustain(True)
            return

        if self.style == "ballad":
            midi.release_active_notes()
            if self._step_index % 4 == 0:
                all_notes = [bass_note] + chord_notes
                vels = [self._human_vel(82)] + self._chord_velocities(chord_notes, 72)
                midi.play_notes(all_notes, velocities=vels, roll_sec=self._chord_roll_sec())
            else:
                vels = self._chord_velocities(chord_notes, 58)
                midi.play_notes(chord_notes, velocities=vels, roll_sec=self._chord_roll_sec())
            if use_sustain:
                midi.set_sustain(True)
            return

        if self.style == "arpeggio":
            pattern = [bass_note] + chord_notes + [chord_notes[0] + 12]
            note = pattern[self._step_index % len(pattern)]
            midi.release_active_notes()
            vel = self._human_vel(80 if self._step_index % len(pattern) == 0 else 72)
            midi.note_on(note, velocity=vel)
            if use_sustain:
                midi.set_sustain(True)
            return

        if self.style == "bass":
            fifth = bass_note + 7
            note = bass_note if self._step_index % 2 == 0 else fifth
            midi.release_active_notes()
            midi.note_on(note, velocity=self._human_vel(85 if self._step_index % 2 == 0 else 77))
            return

        if self.style == "reggae_skank":
            midi.release_active_notes()
            if self._step_index % 2 == 1:
                vels = self._chord_velocities(chord_notes, 82)
                midi.play_notes(chord_notes, velocities=vels, roll_sec=self._chord_roll_sec(tight=True))
                self._staccato_off_time = now + min(0.14, beat_sec * 0.22)
            elif self._step_index % 4 == 0:
                midi.note_on(bass_note, velocity=self._human_vel(78))
                self._staccato_off_time = now + min(0.20, beat_sec * 0.35)
            return

        if self.style == "blues_shuffle":
            midi.release_active_notes()
            step = self._step_index % 4
            if step in (0, 1):
                midi.play_notes([bass_note, bass_note + 7], velocity=self._human_vel(82 if step == 0 else 68))
            else:
                midi.play_notes([bass_note, bass_note + 9], velocity=self._human_vel(80 if step == 2 else 68))
            if step in (0, 3):
                rh = chord_notes[:3]
                vels = self._chord_velocities(rh, 66 if step == 0 else 58)
                midi.play_notes(rh, velocities=vels, roll_sec=self._chord_roll_sec(tight=True))
            return

        if self.style == "alberti":
            c0 = chord_notes[0]
            c1 = chord_notes[1] if len(chord_notes) > 1 else c0 + 4
            c2 = chord_notes[2] if len(chord_notes) > 2 else c0 + 7
            pattern = (c0, c2, c1, c2)
            midi.release_active_notes()
            if self._step_index % 4 == 0:
                midi.note_on(bass_note, velocity=self._human_vel(76))
            midi.note_on(pattern[self._step_index % 4], velocity=self._human_vel(70))
            if use_sustain:
                midi.set_sustain(True)
            return

        if self.style == "coldplay_pulse":
            midi.release_active_notes()
            step = self._step_index % 8
            base_vel = 84 if step in (0, 4) else (68 if step % 2 == 0 else 60)
            if step in (0, 4):
                all_notes = [bass_note] + chord_notes
                vels = [self._human_vel(82)] + self._chord_velocities(chord_notes, base_vel)
                midi.play_notes(all_notes, velocities=vels, roll_sec=self._chord_roll_sec(tight=True))
            else:
                vels = self._chord_velocities(chord_notes, base_vel)
                midi.play_notes(chord_notes, velocities=vels, roll_sec=self._chord_roll_sec(tight=True))
            if use_sustain:
                midi.set_sustain(True)
