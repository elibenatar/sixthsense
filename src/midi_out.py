"""MIDI output module for SixthSense (Casio CT-S100 / any multi-channel USB-MIDI keyboard)."""

from __future__ import annotations

import heapq
import threading
import time
from typing import Iterable

import mido

NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")

VOICES: dict[str, int | None] = {
    "keep": None,
    "piano": 0,
    "bright_piano": 1,
    "electric_piano": 4,
    "harpsichord": 6,
    "organ": 16,
    "acoustic_bass": 32,
    "strings": 48,
    "pad": 88,
}


def midi_to_note_name(midi_note: int) -> str:
    """Convert a MIDI note number (0-127) to a human-readable name like 'C4'."""
    octave = (midi_note // 12) - 1
    return f"{NOTE_NAMES[midi_note % 12]}{octave}"


def list_midi_outputs() -> list[str]:
    """Return available MIDI output port names."""
    return list(mido.get_output_names())


def find_casio_port(ports: Iterable[str] | None = None) -> str | None:
    """Find a Casio / CT-S100 MIDI output port if connected."""
    available = list(ports) if ports is not None else list_midi_outputs()
    for port in available:
        lower = port.lower()
        if "casio" in lower or "ct-s100" in lower:
            return port
    return None


class MidiOutput:
    """Manages a multi-channel MIDI output port with safe note tracking and cleanup."""

    def __init__(
        self,
        port_name: str | None = None,
        channel: int = 0,
        dry_run: bool = False,
    ) -> None:
        self.channel = max(0, min(15, int(channel)))
        self.dry_run = dry_run
        # Track active notes per MIDI channel: channel -> set of MIDI note numbers.
        self._channel_notes: dict[int, set[int]] = {}
        self._channel_sustain: dict[int, bool] = {}
        self._touched_channels: set[int] = {self.channel}
        self._lock = threading.RLock()
        self._roll_cond = threading.Condition(self._lock)
        self._roll_queue: list[tuple[float, int, int, int, int]] = []  # (due_t, gen, ch, note, vel)
        self._roll_gen: int = 0
        self._roll_closed: bool = False
        self._roll_thread: threading.Thread | None = None
        self._port: mido.ports.BaseOutput | None = None
        self.port_name: str = "Dry Run (No MIDI)"

        if dry_run:
            return

        available = list_midi_outputs()
        target = port_name or find_casio_port(available)
        if not target:
            if available:
                target = available[0]
            else:
                raise RuntimeError(
                    "No MIDI output ports found. Plug in your keyboard via USB or use --dry-run."
                )

        self.port_name = target
        self._port = mido.open_output(target)

    def __enter__(self) -> MidiOutput:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def _resolve_ch(self, channel: int | None) -> int:
        ch = self.channel if channel is None else max(0, min(15, int(channel)))
        self._touched_channels.add(ch)
        return ch

    def _ensure_roll_worker(self) -> None:
        if self._roll_thread is not None or self._roll_closed:
            return
        self._roll_thread = threading.Thread(target=self._roll_worker, name="sixthsense-midi-roll", daemon=True)
        self._roll_thread.start()

    def _roll_worker(self) -> None:
        with self._roll_cond:
            while not self._roll_closed:
                if not self._roll_queue:
                    self._roll_cond.wait(timeout=0.5)
                    continue
                due_t, gen, ch, note, vel = self._roll_queue[0]
                wait_sec = due_t - time.monotonic()
                if wait_sec > 0.0005:
                    self._roll_cond.wait(timeout=wait_sec)
                    continue
                heapq.heappop(self._roll_queue)
                if gen != self._roll_gen:
                    continue
                self.note_on(note, velocity=vel, channel=ch)

    def _cancel_pending_rolls(self) -> None:
        self._roll_gen += 1
        self._roll_queue.clear()
        self._roll_cond.notify_all()

    @property
    def active_notes(self) -> set[int]:
        """Return currently sounding melodic MIDI notes (excludes Ch 10 percussion)."""
        with self._lock:
            notes: set[int] = set()
            for ch, ch_notes in self._channel_notes.items():
                if ch != 9:
                    notes.update(ch_notes)
            return notes

    def active_notes_for(self, channel: int) -> set[int]:
        """Return currently sounding MIDI notes on a specific channel (0-15)."""
        with self._lock:
            return set(self._channel_notes.get(channel, set()))

    @property
    def sustain_down(self) -> bool:
        """Whether sustain pedal (CC 64) is currently down on the primary channel."""
        with self._lock:
            return self._channel_sustain.get(self.channel, False)

    def set_port(self, port_name: str | None) -> None:
        """Switch to another MIDI output port (or None for dry-run)."""
        with self._lock:
            self.all_notes_off()
            if self._port is not None:
                self._port.close()
                self._port = None

            if port_name is None:
                self.dry_run = True
                self.port_name = "Dry Run (No MIDI)"
                return

            self.dry_run = False
            self.port_name = port_name
            self._port = mido.open_output(port_name)

    def set_channel(self, channel: int) -> None:
        """Switch primary MIDI channel (0-15) after safely releasing active notes."""
        with self._lock:
            next_ch = max(0, min(15, int(channel)))
            if next_ch == self.channel:
                return
            self.all_notes_off()
            self.channel = next_ch
            self._touched_channels.add(next_ch)

    def set_voice(self, voice: str | int | None, channel: int | None = None) -> None:
        """Send a General MIDI Program Change on channel (default: primary), or skip if 'keep'."""
        if voice is None:
            return
        with self._lock:
            ch = self._resolve_ch(channel)
            if isinstance(voice, str):
                key = voice.lower().strip()
                if key not in VOICES:
                    raise ValueError(f"Unknown voice '{voice}'. Choose from: {', '.join(VOICES)}")
                program = VOICES[key]
                if program is None:
                    return
            else:
                program = int(voice)

            if self._port is not None:
                self._port.send(mido.Message("program_change", channel=ch, program=program))

    def set_sustain(self, down: bool, channel: int | None = None) -> None:
        """Send MIDI Sustain Pedal (CC 64): 127 = down, 0 = up."""
        with self._lock:
            ch = self._resolve_ch(channel)
            down = bool(down)
            if down == self._channel_sustain.get(ch, False) and self._port is not None:
                return
            self._channel_sustain[ch] = down
            if self._port is not None:
                self._port.send(
                    mido.Message("control_change", channel=ch, control=64, value=127 if down else 0)
                )

    def note_on(self, note: int, velocity: int = 80, channel: int | None = None) -> None:
        """Trigger a MIDI note on."""
        with self._lock:
            ch = self._resolve_ch(channel)
            note = max(0, min(127, int(note)))
            velocity = max(1, min(127, int(velocity)))
            active = self._channel_notes.setdefault(ch, set())
            if note in active:
                self.note_off(note, channel=ch)
            active.add(note)
            if self._port is not None:
                self._port.send(
                    mido.Message("note_on", channel=ch, note=note, velocity=velocity)
                )

    def note_off(self, note: int, channel: int | None = None) -> None:
        """Stop a sounding MIDI note."""
        with self._lock:
            ch = self._resolve_ch(channel)
            note = max(0, min(127, int(note)))
            active = self._channel_notes.get(ch)
            if active is not None:
                active.discard(note)
            if self._port is not None:
                self._port.send(
                    mido.Message("note_off", channel=ch, note=note, velocity=0)
                )

    def play_notes(
        self,
        notes: Iterable[int],
        velocity: int = 80,
        velocities: Iterable[int] | None = None,
        roll_sec: float = 0.0,
        channel: int | None = None,
    ) -> None:
        """Trigger multiple notes simultaneously or with a non-blocking humanized micro-roll."""
        with self._lock:
            ch = self._resolve_ch(channel)
            note_list = list(notes)
            vel_list = list(velocities) if velocities is not None else [velocity] * len(note_list)
            if not note_list:
                return
            if roll_sec <= 0.0 or self.dry_run or self._port is None:
                for note, vel in zip(note_list, vel_list):
                    self.note_on(note, velocity=vel, channel=ch)
                return

            # Fire the lowest/first note immediately and schedule upper chord tones non-blockingly.
            self.note_on(note_list[0], velocity=vel_list[0], channel=ch)
            if len(note_list) > 1:
                self._ensure_roll_worker()
                base_t = time.monotonic()
                gen = self._roll_gen
                for idx in range(1, len(note_list)):
                    heapq.heappush(
                        self._roll_queue,
                        (base_t + idx * roll_sec, gen, ch, note_list[idx], vel_list[idx]),
                    )
                self._roll_cond.notify_all()

    def stop_notes(self, notes: Iterable[int], channel: int | None = None) -> None:
        """Stop multiple notes simultaneously."""
        with self._lock:
            ch = self._resolve_ch(channel)
            for note in notes:
                self.note_off(note, channel=ch)

    def release_active_notes(self, channel: int | None = None) -> None:
        """Send clean note_off for active notes without CC 123 (preserves reverb/release tail)."""
        with self._lock:
            if channel is None:
                self._cancel_pending_rolls()
                for ch, notes in list(self._channel_notes.items()):
                    for note in list(notes):
                        self.note_off(note, channel=ch)
                return

            ch = self._resolve_ch(channel)
            if self._roll_queue:
                self._roll_queue = [item for item in self._roll_queue if item[2] != ch]
                heapq.heapify(self._roll_queue)
            for note in list(self._channel_notes.get(ch, set())):
                self.note_off(note, channel=ch)

    def all_notes_off(self) -> None:
        """Panic/reset: lift sustain pedal, silence active notes, and send CC 123 on all touched channels."""
        with self._lock:
            self._cancel_pending_rolls()
            for ch in list(self._touched_channels):
                self.set_sustain(False, channel=ch)
                self.release_active_notes(channel=ch)
                if self._port is not None:
                    self._port.send(
                        mido.Message("control_change", channel=ch, control=123, value=0)
                    )

    def close(self) -> None:
        """Stop all notes across all channels and close the MIDI port."""
        with self._lock:
            self._roll_closed = True
            self.all_notes_off()
            self._roll_cond.notify_all()
            if self._port is not None:
                self._port.close()
                self._port = None
