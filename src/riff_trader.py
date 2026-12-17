"""Call-and-Response Trade Riffs and Teach-&-Solo Chord Looper for SixthSense."""

from __future__ import annotations

from dataclasses import dataclass

from src.accompanist import Accompanist
from src.analyzer import ChordDetection
from src.midi_out import MidiOutput

TRADE_MODES = ("trade_mirror", "trade_harmony", "trade_answer")

# Minor pentatonic intervals (semitones from root) for blues/rock answers.
_MINOR_PENT = (0, 3, 5, 7, 10, 12)


@dataclass
class RiffEvent:
    """Single note event in a captured or generated riff."""

    notes: list[int]
    duration: float
    velocity: int = 80


def _to_piano_register(midi_note: int) -> int:
    """Shift a guitar note cleanly into piano mid/upper register (C4..C6)."""
    note = midi_note
    while note < 60:
        note += 12
    while note > 84:
        note -= 12
    return note


def _harmonize_third(midi_note: int, key_root: int) -> int:
    """Return a musical 3rd above midi_note relative to key_root."""
    rel = (midi_note - key_root) % 12
    # Diatonic major-ish / minor-friendly 3rd intervals.
    interval = 4 if rel in (0, 5, 7) else 3
    return min(90, midi_note + interval)


class RiffTrader:
    """Listens to a guitar riff, waits for a pause, then hands off to piano to respond."""

    def __init__(
        self,
        mode: str = "trade_mirror",
        pause_handoff_sec: float = 0.45,
        min_note_sec: float = 0.06,
    ) -> None:
        if mode not in TRADE_MODES:
            raise ValueError(f"Unknown trade mode '{mode}'. Choose from: {', '.join(TRADE_MODES)}")
        self.mode = mode
        self.pause_handoff_sec = pause_handoff_sec
        self.min_note_sec = min_note_sec

        self.phase: str = "listening"  # "listening" | "responding"
        self._captured: list[tuple[int, float]] = []
        self._active_note: int | None = None
        self._active_note_since: float = 0.0
        self._last_sound_time: float = 0.0

        self._response_queue: list[RiffEvent] = []
        self._response_idx: int = 0
        self._next_event_time: float = 0.0
        self.last_trigger_time: float = -10.0

    def reset(self, midi: MidiOutput | None = None) -> None:
        if midi is not None:
            midi.all_notes_off()
        self.phase = "listening"
        self._captured.clear()
        self._active_note = None
        self._response_queue.clear()
        self._response_idx = 0

    def _finalize_active_note(self, now: float) -> None:
        if self._active_note is not None:
            dur = now - self._active_note_since
            if dur >= self.min_note_sec:
                self._captured.append((self._active_note, min(1.2, dur)))
            self._active_note = None

    def _build_response(self) -> list[RiffEvent]:
        if not self._captured:
            return []

        # Estimate riff root from the final or lowest note.
        key_root = self._captured[-1][0] % 12

        if self.mode == "trade_mirror":
            return [
                RiffEvent(notes=[_to_piano_register(n)], duration=max(0.14, min(0.75, d)), velocity=84)
                for n, d in self._captured[-12:]
            ]

        if self.mode == "trade_harmony":
            events: list[RiffEvent] = []
            for n, d in self._captured[-12:]:
                lead = _to_piano_register(n)
                harm = _harmonize_third(lead, key_root)
                events.append(RiffEvent(notes=[lead, harm], duration=max(0.15, min(0.75, d)), velocity=80))
            return events

        # trade_answer: generate a 5-note minor pentatonic answer phrase in the player's tempo.
        avg_dur = sum(d for _, d in self._captured) / len(self._captured)
        step_dur = max(0.15, min(0.38, avg_dur))
        base = 60 + key_root
        scale = [base + iv for iv in _MINOR_PENT]
        # Musical contour: climb/answer then resolve cleanly to root.
        last_pc = self._captured[-1][0] % 12
        if last_pc == key_root:
            contour = (3, 4, 3, 1, 0)
        else:
            contour = (2, 3, 5, 3, 0)

        events = []
        for idx, deg in enumerate(contour):
            dur = step_dur * (1.8 if idx == len(contour) - 1 else 1.0)
            vel = 88 if idx == len(contour) - 1 else 78
            events.append(RiffEvent(notes=[scale[deg]], duration=dur, velocity=vel))
        return events

    def update(self, detection: ChordDetection, midi: MidiOutput, now: float) -> str:
        """Advance the Listen -> Respond state machine and return a short status string."""
        if self.phase == "responding":
            if now >= self._next_event_time:
                if self._response_idx >= len(self._response_queue):
                    midi.all_notes_off()
                    self.phase = "listening"
                    self._captured.clear()
                    self._response_queue.clear()
                    self._response_idx = 0
                    return "YOUR TURN (Listening for riff...)"

                ev = self._response_queue[self._response_idx]
                midi.release_active_notes()
                midi.play_notes(ev.notes, velocity=ev.velocity)
                self.last_trigger_time = now
                self._next_event_time = now + ev.duration
                self._response_idx += 1
            return f"PIANO ANSWERING ({self._response_idx}/{len(self._response_queue)})"

        # Listening phase: record clean monophonic notes.
        if detection.detected_midi is not None and detection.rms > 0.0:
            self._last_sound_time = now
            if self._active_note != detection.detected_midi:
                self._finalize_active_note(now)
                self._active_note = detection.detected_midi
                self._active_note_since = now
            return f"LISTENING ({len(self._captured) + 1} notes)"

        # Silence detected: finalize note and check if player paused to hand off.
        self._finalize_active_note(now)
        if len(self._captured) >= 2 and (now - self._last_sound_time) >= self.pause_handoff_sec:
            self._response_queue = self._build_response()
            if self._response_queue:
                self.phase = "responding"
                self._response_idx = 0
                self._next_event_time = now
                return "HANDOFF -> PIANO ANSWERING"

        return f"YOUR TURN ({len(self._captured)} notes captured)"


class ChordLooper:
    """Teach-&-Solo Looper: records a 4-chord progression then loops it so you can solo."""

    def __init__(self, loop_bars: int = 4, beats_per_bar: int = 4) -> None:
        self.loop_bars = loop_bars
        self.beats_per_bar = beats_per_bar
        self.phase: str = "teaching"  # "teaching" | "looping"
        self.progression: list[tuple[str, int, str]] = []
        self.loop_bpm: float = 90.0
        self._loop_index: int = 0
        self._bar_start_time: float = 0.0

    def reset(self, accompanist: Accompanist, midi: MidiOutput) -> None:
        self.phase = "teaching"
        self.progression.clear()
        self._loop_index = 0
        accompanist.reset(midi)

    def lock_now(self, now: float) -> bool:
        """Manually lock the current recorded chords into a loop."""
        if not self.progression:
            return False
        self.phase = "looping"
        self._loop_index = 0
        self._bar_start_time = now
        return True

    def update(
        self,
        detection: ChordDetection,
        accompanist: Accompanist,
        midi: MidiOutput,
        now: float,
    ) -> str:
        """Record chords while teaching, or drive the Accompanist automatically while looping."""
        if self.phase == "teaching":
            if detection.bpm:
                self.loop_bpm = detection.bpm
            if (
                detection.chord_name is not None
                and detection.root is not None
                and detection.quality is not None
            ):
                if not self.progression or self.progression[-1][0] != detection.chord_name:
                    self.progression.append((detection.chord_name, detection.root, detection.quality))
                accompanist.update(detection, midi, now=now)
                if len(self.progression) >= self.loop_bars:
                    self.phase = "looping"
                    self._loop_index = 0
                    self._bar_start_time = now
            else:
                accompanist.update(detection, midi, now=now)

            names = " -> ".join(c[0] for c in self.progression) or "(play 4 chords)"
            return f"TEACHING ({len(self.progression)}/{self.loop_bars}): {names}"

        # Looping phase: ignore live guitar chords so player can solo freely!
        bar_sec = (60.0 / self.loop_bpm) * self.beats_per_bar
        if now - self._bar_start_time >= bar_sec:
            self._bar_start_time = now
            self._loop_index = (self._loop_index + 1) % len(self.progression)

        chord_name, root, quality = self.progression[self._loop_index]
        synth_det = ChordDetection(
            chord_name=chord_name,
            root=root,
            quality=quality,
            confidence=1.0,
            rms=0.1,
            strum_detected=False,
            bpm=self.loop_bpm,
        )
        accompanist.update(synth_det, midi, now=now)
        names = " -> ".join(
            f"[{c[0]}]" if i == self._loop_index else c[0]
            for i, c in enumerate(self.progression)
        )
        return f"LOOPING ({self.loop_bpm:.0f} BPM): {names}"
