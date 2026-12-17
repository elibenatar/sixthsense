"""MIDI output module for SixthSense (Casio CT-S100 / any USB-MIDI keyboard)."""

from __future__ import annotations

from typing import Iterable
import time
import mido

NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")

VOICES: dict[str, int | None] = {
    "keep": None,
    "piano": 0,
    "bright_piano": 1,
    "electric_piano": 4,
    "harpsichord": 6,
    "organ": 16,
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
    """Manages a MIDI output port with safe note tracking, channel switching, and cleanup."""

    def __init__(
        self,
        port_name: str | None = None,
        channel: int = 0,
        dry_run: bool = False,
    ) -> None:
        self.channel = max(0, min(15, int(channel)))
        self.dry_run = dry_run
        self._active_notes: set[int] = set()
        self.sustain_down: bool = False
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

    @property
    def active_notes(self) -> set[int]:
        """Return a copy of currently sounding MIDI note numbers."""
        return set(self._active_notes)

    def set_port(self, port_name: str | None) -> None:
        """Switch to another MIDI output port (or None for dry-run)."""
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
        """Switch MIDI channel (0-15) after safely releasing active notes on the old channel."""
        next_ch = max(0, min(15, int(channel)))
        if next_ch == self.channel:
            return
        self.all_notes_off()
        self.channel = next_ch

    def set_voice(self, voice: str | int | None) -> None:
        """Send a General MIDI Program Change, or skip if 'keep' / None."""
        if voice is None:
            return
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
            self._port.send(
                mido.Message("program_change", channel=self.channel, program=program)
            )

    def note_on(self, note: int, velocity: int = 80) -> None:
        """Trigger a MIDI note on."""
        note = max(0, min(127, int(note)))
        velocity = max(1, min(127, int(velocity)))
        if note in self._active_notes:
            self.note_off(note)
        self._active_notes.add(note)
        if self._port is not None:
            self._port.send(
                mido.Message("note_on", channel=self.channel, note=note, velocity=velocity)
            )

    def note_off(self, note: int) -> None:
        """Stop a sounding MIDI note."""
        note = max(0, min(127, int(note)))
        self._active_notes.discard(note)
        if self._port is not None:
            self._port.send(
                mido.Message("note_off", channel=self.channel, note=note, velocity=0)
            )

    def set_sustain(self, down: bool) -> None:
        """Send MIDI Sustain Pedal (CC 64): 127 = down, 0 = up."""
        down = bool(down)
        if down == self.sustain_down and self._port is not None:
            return
        self.sustain_down = down
        if self._port is not None:
            self._port.send(
                mido.Message("control_change", channel=self.channel, control=64, value=127 if down else 0)
            )

    def play_notes(
        self,
        notes: Iterable[int],
        velocity: int = 80,
        velocities: Iterable[int] | None = None,
        roll_sec: float = 0.0,
    ) -> None:
        """Trigger multiple notes simultaneously or with a gentle humanized micro-roll."""
        note_list = list(notes)
        vel_list = list(velocities) if velocities is not None else [velocity] * len(note_list)
        for idx, (note, vel) in enumerate(zip(note_list, vel_list)):
            if idx > 0 and roll_sec > 0.0 and not self.dry_run:
                time.sleep(roll_sec)
            self.note_on(note, velocity=vel)

    def stop_notes(self, notes: Iterable[int]) -> None:
        """Stop multiple notes simultaneously."""
        for note in notes:
            self.note_off(note)

    def release_active_notes(self) -> None:
        """Send clean note_off for active notes without CC 123 (preserves reverb/release tail)."""
        for note in list(self._active_notes):
            self.note_off(note)

    def all_notes_off(self) -> None:
        """Panic/reset: lift sustain pedal, silence active notes, and send MIDI All Notes Off (CC 123)."""
        self.set_sustain(False)
        self.release_active_notes()
        if self._port is not None:
            self._port.send(
                mido.Message("control_change", channel=self.channel, control=123, value=0)
            )

    def close(self) -> None:
        """Stop all notes and close the MIDI port."""
        self.all_notes_off()
        if self._port is not None:
            self._port.close()
            self._port = None
