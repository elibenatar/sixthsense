"""Background beat-accurate MIDI sequencer and .mid exporter for SixthSense AI Studio / MCP."""

from __future__ import annotations

from dataclasses import dataclass
import heapq
from pathlib import Path
import re
import threading
import time
from typing import Any

import mido

from src.accompanist import STYLES, Accompanist, build_voicing
from src.analyzer import ChordDetection
from src.band import OneManBand
from src.midi_out import NOTE_NAMES, MidiOutput
from src.song_sheet import parse_chart, parse_chord_token

_FLAT_TO_SHARP = {
    "DB": "C#",
    "EB": "D#",
    "GB": "F#",
    "AB": "G#",
    "BB": "A#",
}
_NOTE_TO_PC = {name: i for i, name in enumerate(NOTE_NAMES)}
_NOTE_NAME_RE = re.compile(r"^([A-Ga-g])([#b]?)(-?\d)$")


def parse_note_to_midi(note: int | str) -> int:
    """Parse a MIDI integer (0..127) or note name like 'C4', 'F#3', 'Bb4' into a MIDI note number."""
    if isinstance(note, (int, float)) and not isinstance(note, bool):
        return max(0, min(127, int(round(note))))
    text = str(note).strip()
    if text.isdigit():
        return max(0, min(127, int(text)))
    m = _NOTE_NAME_RE.match(text)
    if not m:
        raise ValueError(f"Invalid note '{note}'. Use MIDI 0-127 or note name like 'C4', 'F#3', 'Bb4'.")
    letter, acc, oct_str = m.groups()
    key = f"{letter.upper()}{acc}"
    sharp = _FLAT_TO_SHARP.get(key.upper(), key)
    if sharp not in _NOTE_TO_PC:
        raise ValueError(f"Unknown pitch class in note '{note}'.")
    midi_num = (int(oct_str) + 1) * 12 + _NOTE_TO_PC[sharp]
    return max(0, min(127, midi_num))


@dataclass(frozen=True)
class SequencerStatus:
    """Snapshot of what the background MIDI sequencer is currently playing."""

    playing: bool
    kind: str  # "idle" | "chord" | "progression" | "arrangement"
    title: str
    bpm: float
    loop: bool
    current_beat: float
    total_beats: float
    current_chord: str | None = None
    elapsed_sec: float = 0.0
    total_sec: float = 0.0
    progress: float = 0.0


class BackgroundSequencer:
    """Non-blocking, beat-accurate MIDI playback engine supporting chords, progressions, and arrangements."""

    def __init__(self, midi: MidiOutput) -> None:
        self.midi = midi
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._gen: int = 0

        self._playing: bool = False
        self._kind: str = "idle"
        self._title: str = ""
        self._bpm: float = 90.0
        self._loop: bool = False
        self._current_beat: float = 0.0
        self._total_beats: float = 0.0
        self._current_chord: str | None = None
        self._pass_start: float | None = None
        self._last_playback: tuple[str, dict[str, Any]] | None = None

    @property
    def is_playing(self) -> bool:
        with self._lock:
            return self._playing

    @property
    def has_last_playback(self) -> bool:
        with self._lock:
            return self._last_playback is not None

    def toggle_loop(self) -> bool:
        """Toggle looping on the active or last-loaded AI playback."""
        with self._lock:
            self._loop = not self._loop
            if self._last_playback is not None:
                kind, kwargs = self._last_playback
                if kind in ("progression", "arrangement"):
                    kwargs["loop"] = self._loop
            return self._loop

    def set_replay_voice(self, voice: str | None) -> None:
        """Update the voice used when the user replays the last loaded AI arrangement."""
        with self._lock:
            if self._last_playback is not None:
                _, kwargs = self._last_playback
                kwargs["voice"] = voice

    def replay_last(self) -> dict[str, Any] | None:
        """Replay the last loaded AI chord, progression, or arrangement without re-prompting."""
        with self._lock:
            if self._last_playback is None:
                return None
            kind, saved = self._last_playback
            kwargs = dict(saved)

        if kind == "chord":
            return self.play_chord(**kwargs)
        if kind == "progression":
            return self.play_progression(**kwargs)
        if kind == "arrangement":
            return self.play_arrangement(**kwargs)
        return None

    def status(self) -> SequencerStatus:
        with self._lock:
            beat_sec = 60.0 / max(40.0, self._bpm)
            if self._playing and self._pass_start is not None:
                live_beat = min(self._total_beats, max(0.0, (time.monotonic() - self._pass_start) / beat_sec))
            else:
                live_beat = self._current_beat
            total_sec = self._total_beats * beat_sec if self._total_beats > 0.0 else 0.0
            elapsed_sec = min(total_sec, live_beat * beat_sec) if total_sec > 0.0 else 0.0
            progress = min(1.0, live_beat / self._total_beats) if self._total_beats > 0.0 else 0.0
            return SequencerStatus(
                playing=self._playing,
                kind=self._kind,
                title=self._title,
                bpm=self._bpm,
                loop=self._loop,
                current_beat=round(live_beat, 2),
                total_beats=round(self._total_beats, 2),
                current_chord=self._current_chord,
                elapsed_sec=round(elapsed_sec, 2),
                total_sec=round(total_sec, 2),
                progress=round(progress, 4),
            )

    def stop(self) -> None:
        """Immediately halt active playback and silence all MIDI channels."""
        with self._lock:
            self._gen += 1
            self._stop_event.set()
            worker = self._thread
            self._thread = None
            self._playing = False
            self._kind = "idle"
            self._current_beat = 0.0
            self._pass_start = None
            self._current_chord = None

        if worker is not None and worker is not threading.current_thread() and worker.is_alive():
            worker.join(timeout=0.5)
        self.midi.all_notes_off()

    def _start_worker(self, target, kind: str, title: str, bpm: float, loop: bool, total_beats: float) -> int:
        self.stop()
        with self._lock:
            self._gen += 1
            gen = self._gen
            self._stop_event = threading.Event()
            self._playing = True
            self._kind = kind
            self._title = title
            self._bpm = max(40.0, min(220.0, float(bpm)))
            self._loop = bool(loop)
            self._current_beat = 0.0
            self._total_beats = max(0.25, float(total_beats))
            self._pass_start = time.monotonic()
            self._current_chord = None
            stop_ev = self._stop_event
            th = threading.Thread(
                target=self._run_guarded,
                args=(gen, stop_ev, target),
                name=f"sixthsense-seq-{kind}",
                daemon=True,
            )
            self._thread = th
            th.start()
            return gen

    def _run_guarded(self, gen: int, stop_ev: threading.Event, target) -> None:
        try:
            target(gen, stop_ev)
        finally:
            with self._lock:
                if self._gen == gen:
                    self._playing = False
                    self._kind = "idle"
                    self._pass_start = None
                    if not stop_ev.is_set():
                        self._current_beat = self._total_beats
                    self._current_chord = None
            if not stop_ev.is_set():
                self.midi.release_active_notes()
                self.midi.set_sustain(False)

    def _sleep_until(self, target_t: float, stop_ev: threading.Event) -> bool:
        """High-precision cancellable wait. Returns False if cancelled."""
        while not stop_ev.is_set():
            rem = target_t - time.monotonic()
            if rem <= 0.0:
                return True
            stop_ev.wait(timeout=min(rem, 0.02))
        return False

    def play_chord(
        self,
        chord: str,
        duration_beats: float = 4.0,
        bpm: float = 90.0,
        voice: str | None = None,
        velocity: int = 80,
        sustain: bool = True,
        blocking: bool = False,
    ) -> dict[str, Any]:
        """Play a single voiced chord (e.g. 'Am', 'F#m', 'E7') cleanly for duration_beats."""
        parsed = parse_chord_token(chord)
        if parsed is None:
            raise ValueError(f"Could not parse chord '{chord}'. Try e.g. 'C', 'Am', 'F#m', 'Bb', 'E7'.")
        label, root, quality = parsed
        dur_beats = max(0.25, float(duration_beats))
        bpm_val = max(40.0, min(220.0, float(bpm)))
        bass, notes = build_voicing(root, quality, prev_chord=None, voice_leading=True)

        def runner(gen: int, stop_ev: threading.Event) -> None:
            if voice:
                self.midi.set_voice(voice)
            with self._lock:
                if self._gen == gen:
                    self._current_chord = label
            if sustain:
                self.midi.set_sustain(True)
            self.midi.play_notes([bass, *notes], velocity=velocity, roll_sec=0.008)
            start_t = time.monotonic()
            with self._lock:
                if self._gen == gen:
                    self._pass_start = start_t
            total_sec = dur_beats * (60.0 / bpm_val)
            while not stop_ev.is_set():
                elapsed = time.monotonic() - start_t
                with self._lock:
                    if self._gen == gen:
                        self._current_beat = min(dur_beats, elapsed / (60.0 / bpm_val))
                if elapsed >= total_sec:
                    break
                stop_ev.wait(timeout=min(0.025, total_sec - elapsed))
            if sustain:
                self.midi.set_sustain(False)
            self.midi.release_active_notes()

        with self._lock:
            self._last_playback = (
                "chord",
                {
                    "chord": chord,
                    "duration_beats": dur_beats,
                    "bpm": bpm_val,
                    "voice": voice,
                    "velocity": velocity,
                    "sustain": sustain,
                    "blocking": False,
                },
            )
        self._start_worker(runner, kind="chord", title=f"Chord: {label}", bpm=bpm_val, loop=False, total_beats=dur_beats)
        if blocking and self._thread is not None:
            self._thread.join(timeout=(dur_beats * 60.0 / bpm_val) + 1.0)
        return {"chord": label, "notes": [bass, *notes], "duration_beats": dur_beats, "bpm": bpm_val}

    def play_progression(
        self,
        chords: str,
        bpm: float = 90.0,
        style: str = "ballad",
        bars_per_chord: float = 1.0,
        one_man_band: bool = False,
        voice: str | None = None,
        loop: bool = False,
        title: str | None = None,
        voice_leading: bool = True,
        humanize: bool = True,
        sustain_pedal: bool = True,
        wait: bool = False,
    ) -> dict[str, Any]:
        """Play a chord progression through SixthSense's voice-led Accompanist or OneManBand."""
        slots = parse_chart(chords)
        if not slots:
            raise ValueError(f"No valid chords found in '{chords}'. Try e.g. 'C G Am F'.")
        safe_style = style if style in STYLES else "ballad"
        bpm_val = max(40.0, min(200.0, float(bpm)))
        bpc = max(0.25, float(bars_per_chord))
        beats_per_slot = bpc * 4.0
        total_beats = len(slots) * beats_per_slot
        display_title = title or " · ".join(s.label for s in slots[:8]) + (" …" if len(slots) > 8 else "")

        def runner(gen: int, stop_ev: threading.Event) -> None:
            if voice:
                self.midi.set_voice(voice)
            engine: OneManBand | Accompanist = (
                OneManBand(
                    style=safe_style,
                    default_bpm=bpm_val,
                    voice_leading=voice_leading,
                    humanize=humanize,
                    sustain_pedal=sustain_pedal,
                    dynamic_energy=False,
                    base_voice=voice or "piano",
                )
                if one_man_band
                else Accompanist(
                    style=safe_style,
                    default_bpm=bpm_val,
                    voice_leading=voice_leading,
                    humanize=humanize,
                    sustain_pedal=sustain_pedal,
                    dynamic_energy=False,
                    base_voice=voice or "piano",
                )
            )
            beat_sec = 60.0 / bpm_val
            slot_sec = beats_per_slot * beat_sec
            tick_sec = 0.015  # 66 Hz precision tick for tight groove

            while not stop_ev.is_set():
                pass_start = time.monotonic()
                with self._lock:
                    if self._gen == gen:
                        self._pass_start = pass_start
                for idx, slot in enumerate(slots):
                    if stop_ev.is_set():
                        break
                    slot_start = pass_start + idx * slot_sec
                    slot_end = slot_start + slot_sec
                    with self._lock:
                        if self._gen == gen:
                            self._current_chord = slot.label
                    first_tick = True
                    while not stop_ev.is_set():
                        now = time.monotonic()
                        if now >= slot_end:
                            break
                        with self._lock:
                            if self._gen == gen:
                                self._current_beat = min(total_beats, (now - pass_start) / beat_sec)
                        det = ChordDetection(
                            chord_name=slot.label,
                            root=slot.root,
                            quality=slot.quality,
                            confidence=1.0,
                            rms=0.06,
                            strum_detected=first_tick,
                            bpm=bpm_val,
                        )
                        first_tick = False
                        engine.update(det, self.midi, now=now)
                        next_t = min(slot_end, now + tick_sec)
                        if not self._sleep_until(next_t, stop_ev):
                            break
                if not self._loop:
                    break
            engine.reset(self.midi)

        with self._lock:
            self._last_playback = (
                "progression",
                {
                    "chords": chords,
                    "bpm": bpm_val,
                    "style": safe_style,
                    "bars_per_chord": bpc,
                    "one_man_band": one_man_band,
                    "voice": voice,
                    "loop": loop,
                    "title": title,
                    "voice_leading": voice_leading,
                    "humanize": humanize,
                    "sustain_pedal": sustain_pedal,
                    "wait": False,
                },
            )
        self._start_worker(
            runner,
            kind="progression",
            title=display_title,
            bpm=bpm_val,
            loop=loop,
            total_beats=total_beats,
        )
        if wait and not loop and self._thread is not None:
            self._thread.join(timeout=(total_beats * 60.0 / bpm_val) + 2.0)
        return {
            "title": display_title,
            "chords": [s.label for s in slots],
            "bars": len(slots),
            "bpm": bpm_val,
            "style": safe_style,
            "one_man_band": one_man_band,
            "loop": loop,
            "total_beats": total_beats,
        }

    def play_arrangement(
        self,
        notes: list[dict[str, Any]],
        bpm: float = 100.0,
        title: str = "AI Composition",
        loop: bool = False,
        voice: str | None = None,
        channel_voices: dict[int | str, str | int] | None = None,
        sustain_events: list[dict[str, Any]] | None = None,
        wait: bool = False,
    ) -> dict[str, Any]:
        """Play a full multi-track polyphonic arrangement with exact beat timings.

        Each note dict supports:
          - note: int (0..127) or str ('C4', 'F#3', 'Bb4')
          - start_beat: float (>= 0.0)
          - duration_beats: float (default 1.0)
          - velocity: int (1..127, default 80)
          - channel: int 1..16 (optional; defaults to MidiOutput's primary channel)
        """
        if not notes:
            raise ValueError("Arrangement must include at least one note.")
        bpm_val = max(40.0, min(240.0, float(bpm)))

        parsed_notes: list[tuple[float, float, int, int, int | None]] = []
        max_beat = 0.0
        for item in notes:
            midi_note = parse_note_to_midi(item["note"])
            start_b = max(0.0, float(item.get("start_beat", 0.0)))
            dur_b = max(0.05, float(item.get("duration_beats", 1.0)))
            vel = max(1, min(127, int(item.get("velocity", 80))))
            ch_raw = item.get("channel")
            ch_idx = None if ch_raw is None else max(0, min(15, int(ch_raw) - 1))
            parsed_notes.append((start_b, start_b + dur_b, midi_note, vel, ch_idx))
            if start_b + dur_b > max_beat:
                max_beat = start_b + dur_b

        parsed_sustain: list[tuple[float, bool, int | None]] = []
        for ev in sustain_events or []:
            sb = max(0.0, float(ev.get("beat", ev.get("start_beat", 0.0))))
            down = bool(ev.get("down", True))
            ch_raw = ev.get("channel")
            ch_idx = None if ch_raw is None else max(0, min(15, int(ch_raw) - 1))
            parsed_sustain.append((sb, down, ch_idx))
            if sb > max_beat:
                max_beat = sb

        total_beats = max(1.0, max_beat)

        def runner(gen: int, stop_ev: threading.Event) -> None:
            if voice:
                self.midi.set_voice(voice)
            if channel_voices:
                for ch_k, v_val in channel_voices.items():
                    ch_i = max(0, min(15, int(ch_k) - 1))
                    self.midi.set_voice(v_val, channel=ch_i)

            beat_sec = 60.0 / bpm_val
            while not stop_ev.is_set():
                pass_start = time.monotonic()
                with self._lock:
                    if self._gen == gen:
                        self._pass_start = pass_start
                # Priority queue of (due_time, order_tiebreak, event_type, ch, val1, val2)
                # Order: note_off (0) before sustain (1) before note_on (2) at identical beats.
                pq: list[tuple[float, int, int, str, int | None, int, int]] = []
                seq_i = 0
                for start_b, end_b, m_note, vel, ch_idx in parsed_notes:
                    heapq.heappush(pq, (pass_start + start_b * beat_sec, 2, seq_i, "on", ch_idx, m_note, vel))
                    seq_i += 1
                    heapq.heappush(pq, (pass_start + end_b * beat_sec, 0, seq_i, "off", ch_idx, m_note, 0))
                    seq_i += 1
                for sb, down, ch_idx in parsed_sustain:
                    heapq.heappush(pq, (pass_start + sb * beat_sec, 1, seq_i, "sus", ch_idx, 1 if down else 0, 0))
                    seq_i += 1

                while pq and not stop_ev.is_set():
                    due_t, _, _, etype, ch_idx, a, b = pq[0]
                    now = time.monotonic()
                    with self._lock:
                        if self._gen == gen:
                            self._current_beat = min(total_beats, max(0.0, (now - pass_start) / beat_sec))
                    if due_t > now + 0.001:
                        if not self._sleep_until(due_t, stop_ev):
                            break
                        continue
                    heapq.heappop(pq)
                    if etype == "on":
                        self.midi.note_on(a, velocity=b, channel=ch_idx)
                    elif etype == "off":
                        self.midi.note_off(a, channel=ch_idx)
                    elif etype == "sus":
                        self.midi.set_sustain(bool(a), channel=ch_idx)

                if not self._loop:
                    break
            self.midi.all_notes_off()

        with self._lock:
            self._last_playback = (
                "arrangement",
                {
                    "notes": [dict(n) for n in notes],
                    "bpm": bpm_val,
                    "title": title,
                    "loop": loop,
                    "voice": voice,
                    "channel_voices": dict(channel_voices) if channel_voices else None,
                    "sustain_events": [dict(e) for e in sustain_events] if sustain_events else None,
                    "wait": False,
                },
            )
        self._start_worker(
            runner,
            kind="arrangement",
            title=title,
            bpm=bpm_val,
            loop=loop,
            total_beats=total_beats,
        )
        if wait and not loop and self._thread is not None:
            self._thread.join(timeout=(total_beats * 60.0 / bpm_val) + 2.0)
        return {
            "title": title,
            "note_count": len(parsed_notes),
            "bpm": bpm_val,
            "total_beats": round(total_beats, 2),
            "loop": loop,
        }


def export_midi_file(
    output_path: str | Path,
    bpm: float = 90.0,
    notes: list[dict[str, Any]] | None = None,
    chords: str | None = None,
    bars_per_chord: float = 1.0,
    channel: int = 1,
    voice_program: int | None = None,
) -> Path:
    """Export an AI arrangement or chord progression to a standard Type-1 .mid file."""
    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    ticks_per_beat = 480
    mid = mido.MidiFile(ticks_per_beat=ticks_per_beat)
    track = mido.MidiTrack()
    mid.tracks.append(track)

    bpm_val = max(40.0, min(240.0, float(bpm)))
    track.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(bpm_val), time=0))

    default_ch = max(0, min(15, int(channel) - 1))
    if voice_program is not None:
        track.append(mido.Message("program_change", channel=default_ch, program=int(voice_program), time=0))

    events: list[tuple[int, int, mido.Message]] = []  # (abs_tick, order, msg)

    if notes:
        for item in notes:
            m_note = parse_note_to_midi(item["note"])
            start_tick = int(round(max(0.0, float(item.get("start_beat", 0.0))) * ticks_per_beat))
            dur_tick = max(12, int(round(max(0.05, float(item.get("duration_beats", 1.0))) * ticks_per_beat)))
            vel = max(1, min(127, int(item.get("velocity", 80))))
            ch_raw = item.get("channel")
            ch_idx = default_ch if ch_raw is None else max(0, min(15, int(ch_raw) - 1))
            events.append((start_tick, 1, mido.Message("note_on", channel=ch_idx, note=m_note, velocity=vel, time=0)))
            events.append((start_tick + dur_tick, 0, mido.Message("note_off", channel=ch_idx, note=m_note, velocity=0, time=0)))
    elif chords:
        slots = parse_chart(chords)
        if not slots:
            raise ValueError(f"No valid chords found in '{chords}'.")
        slot_ticks = int(round(max(0.25, float(bars_per_chord)) * 4.0 * ticks_per_beat))
        prev_chord: list[int] | None = None
        for idx, slot in enumerate(slots):
            bass, chord_notes = build_voicing(slot.root, slot.quality, prev_chord=prev_chord, voice_leading=True)
            prev_chord = chord_notes
            t0 = idx * slot_ticks
            t1 = t0 + max(24, slot_ticks - 24)
            for n in (bass, *chord_notes):
                events.append((t0, 1, mido.Message("note_on", channel=default_ch, note=n, velocity=78, time=0)))
                events.append((t1, 0, mido.Message("note_off", channel=default_ch, note=n, velocity=0, time=0)))
    else:
        raise ValueError("Provide either 'notes' or 'chords' to export_midi_file.")

    events.sort(key=lambda e: (e[0], e[1]))
    last_tick = 0
    for abs_tick, _, msg in events:
        msg.time = max(0, abs_tick - last_tick)
        track.append(msg)
        last_tick = abs_tick

    track.append(mido.MetaMessage("end_of_track", time=0))
    mid.save(str(out_path))
    return out_path
