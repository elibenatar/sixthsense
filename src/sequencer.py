"""Background beat-accurate MIDI sequencer and .mid exporter for SixthSense AI Studio / MCP."""

from __future__ import annotations

from dataclasses import dataclass
import heapq
from pathlib import Path
import re
import shutil
import sys
import threading
import time
from typing import Any

import mido

from src.accompanist import STYLES, Accompanist, build_voicing
from src.analyzer import ChordDetection
from src.band import OneManBand
from src.midi_out import NOTE_NAMES, VOICES, MidiOutput, parse_midi_channel, parse_voice_program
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


def default_songs_dir() -> Path:
    """Return the local songs/ library folder (next to sixthsense.exe when frozen, else ./songs)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "songs"
    return Path.cwd() / "songs"


def list_saved_songs(songs_dir: str | Path | None = None) -> list[Path]:
    """List saved .mid / .midi files in the local songs library, sorted by name."""
    folder = Path(songs_dir) if songs_dir is not None else default_songs_dir()
    if not folder.exists() or not folder.is_dir():
        return []
    files = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in (".mid", ".midi")]
    files.sort(key=lambda p: p.name.lower())
    return files


def _slugify_song_name(title: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", title.strip()).strip("._-")
    return cleaned[:64] or "ai_track"


def normalize_note_item(item: dict[str, Any] | list[Any] | tuple[Any, ...]) -> dict[str, Any]:
    """Normalize either a dict note or compact array [note, start_beat, duration?, velocity?, channel?] into a dict."""
    if isinstance(item, dict):
        out: dict[str, Any] = {
            "note": parse_note_to_midi(item["note"]),
            "start_beat": max(0.0, float(item.get("start_beat", 0.0))),
            "duration_beats": max(0.05, float(item.get("duration_beats", 1.0))),
            "velocity": max(1, min(127, int(round(float(item.get("velocity", 80)))))),
        }
        if item.get("channel") is not None:
            out["channel"] = parse_midi_channel(item["channel"], one_based=True) + 1
        return out
    if isinstance(item, (list, tuple)) and len(item) >= 2:
        out = {
            "note": parse_note_to_midi(item[0]),
            "start_beat": max(0.0, float(item[1])),
            "duration_beats": max(0.05, float(item[2])) if len(item) >= 3 and item[2] is not None else 1.0,
            "velocity": max(1, min(127, int(round(float(item[3]))))) if len(item) >= 4 and item[3] is not None else 80,
        }
        if len(item) >= 5 and item[4] is not None:
            out["channel"] = parse_midi_channel(item[4], one_based=True) + 1
        return out
    raise ValueError(
        f"Invalid note entry '{item}'. Use dict {{'note','start_beat','duration_beats','velocity','channel'}} "
        "or compact list [note, start_beat, duration_beats?, velocity?, channel?]."
    )


def normalize_channel_voices(channel_voices: dict[int | str, str | int] | None) -> dict[int, int]:
    """Safely parse channel_voices keys like 1, '1', '\"1\"', 'ch2' and values like 'piano', 'acoustic_grand_piano', 0.

    Returns a clean mapping of 0-based MIDI channel (0..15) -> GM program number (0..127).
    """
    if not channel_voices or not isinstance(channel_voices, dict):
        return {}
    resolved: dict[int, int] = {}
    for ch_k, v_val in channel_voices.items():
        try:
            ch_i = parse_midi_channel(ch_k, one_based=True)
        except ValueError:
            continue
        prog = parse_voice_program(v_val, strict=False)
        if prog is not None:
            resolved[ch_i] = prog
    return resolved


def expand_arrangement_notes(
    notes: list[Any] | None = None,
    sections: dict[str, Any] | None = None,
    order: list[str] | None = None,
) -> tuple[list[dict[str, Any]], float]:
    """Normalize direct notes and/or expand reusable `sections` + `order` into a flat note list + total_beats."""
    normalized: list[dict[str, Any]] = []
    cursor_beat = 0.0

    if sections and order:
        for sec_name in order:
            if sec_name not in sections:
                raise ValueError(f"Section '{sec_name}' in `order` not found in `sections`.")
            raw_sec = sections[sec_name]
            if isinstance(raw_sec, dict):
                sec_notes = raw_sec.get("notes", [])
                explicit_beats = raw_sec.get("beats")
            else:
                sec_notes = raw_sec
                explicit_beats = None
            sec_max = 0.0
            for raw_item in sec_notes:
                n = normalize_note_item(raw_item)
                end_b = n["start_beat"] + n["duration_beats"]
                if end_b > sec_max:
                    sec_max = end_b
                shifted = dict(n)
                shifted["start_beat"] = round(n["start_beat"] + cursor_beat, 4)
                normalized.append(shifted)
            sec_len = float(explicit_beats) if explicit_beats is not None else max(1.0, sec_max)
            cursor_beat += sec_len

    for raw_item in notes or []:
        n = normalize_note_item(raw_item)
        normalized.append(n)
        end_b = n["start_beat"] + n["duration_beats"]
        if end_b > cursor_beat:
            cursor_beat = end_b

    return normalized, max(1.0, cursor_beat)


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
    last_error: str | None = None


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
        self._live_pq: list[tuple[float, int, int, str, int | None, int, int]] | None = None
        self._live_seq_i: int = 0
        self._live_beat_sec: float = 0.6
        self._last_error: str | None = None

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
                if kind in ("progression", "arrangement", "midi_file"):
                    kwargs["loop"] = self._loop
            return self._loop

    def set_replay_voice(self, voice: str | None) -> None:
        """Update the voice used when the user replays the last loaded AI arrangement."""
        with self._lock:
            if self._last_playback is not None:
                kind, kwargs = self._last_playback
                if kind in ("chord", "progression", "arrangement"):
                    kwargs["voice"] = voice

    def replay_last(self) -> dict[str, Any] | None:
        """Replay the last loaded AI chord, progression, arrangement, or MIDI file without re-prompting."""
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
        if kind == "midi_file":
            return self.play_midi_file(**kwargs)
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
                last_error=self._last_error,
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
            self._live_pq = None
            self._current_chord = None

        if worker is not None and worker is not threading.current_thread() and worker.is_alive():
            worker.join(timeout=0.5)
        self.midi.all_notes_off()

    def _start_worker(
        self,
        target,
        kind: str,
        title: str,
        bpm: float,
        loop: bool,
        total_beats: float,
        setup_locked=None,
    ) -> int:
        self.stop()
        with self._lock:
            self._gen += 1
            gen = self._gen
            self._stop_event = threading.Event()
            self._playing = True
            self._kind = kind
            self._title = title
            self._bpm = max(40.0, min(240.0, float(bpm)))
            self._loop = bool(loop)
            self._current_beat = 0.0
            self._total_beats = max(0.25, float(total_beats))
            self._pass_start = time.monotonic()
            self._current_chord = None
            self._last_error = None
            if setup_locked is not None:
                setup_locked(self._pass_start)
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
        had_error = False
        try:
            target(gen, stop_ev)
        except Exception as exc:
            had_error = True
            with self._lock:
                if self._gen == gen:
                    self._last_error = f"{type(exc).__name__}: {exc}"
        finally:
            with self._lock:
                if self._gen == gen:
                    self._playing = False
                    self._kind = "idle"
                    self._pass_start = None
                    self._live_pq = None
                    if not stop_ev.is_set() and not had_error:
                        self._current_beat = self._total_beats
                    self._current_chord = None
            if not stop_ev.is_set():
                try:
                    self.midi.release_active_notes()
                    self.midi.set_sustain(False)
                except Exception:
                    pass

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
        notes: list[Any] | None = None,
        bpm: float = 100.0,
        title: str = "AI Composition",
        loop: bool = False,
        voice: str | None = None,
        channel_voices: dict[int | str, str | int] | None = None,
        sustain_events: list[dict[str, Any]] | None = None,
        sections: dict[str, Any] | None = None,
        order: list[str] | None = None,
        append: bool = False,
        wait: bool = False,
    ) -> dict[str, Any]:
        """Play a full multi-track polyphonic arrangement with exact beat timings.

        Accepts either dict notes `{'note': 'C4', 'start_beat': 0.0, 'duration_beats': 1.0, 'velocity': 80, 'channel': 1}`
        or compact arrays `['C4', 0.0, 1.0, 80, 1]`. Also supports reusable `sections` + `order` repeats and
        `append=True` to stitch multi-part songs seamlessly into one continuous playable/replayable track!
        """
        norm_notes, chunk_beats = expand_arrangement_notes(notes=notes, sections=sections, order=order)
        if not norm_notes:
            raise ValueError("Arrangement must include at least one note (via `notes` or `sections`+`order`).")
        bpm_val = max(40.0, min(240.0, float(bpm)))

        norm_sustain: list[dict[str, Any]] = []
        for ev in sustain_events or []:
            sb = max(0.0, float(ev.get("beat", ev.get("start_beat", 0.0))))
            entry: dict[str, Any] = {"beat": sb, "down": bool(ev.get("down", True))}
            if ev.get("channel") is not None:
                entry["channel"] = parse_midi_channel(ev["channel"], one_based=True) + 1
            norm_sustain.append(entry)
            if sb > chunk_beats:
                chunk_beats = sb

        resolved_ch_voices = normalize_channel_voices(channel_voices)
        clean_ch_voices = {str(ch_i + 1): prog for ch_i, prog in resolved_ch_voices.items()} or None

        # Handle seamless append to an existing arrangement (both live while playing and for [Space] Replay!).
        if append:
            with self._lock:
                prev_saved = self._last_playback
                if prev_saved is not None and prev_saved[0] == "arrangement":
                    prev_kwargs = prev_saved[1]
                    prev_notes = list(prev_kwargs.get("notes", []))
                    prev_sustain = list(prev_kwargs.get("sustain_events") or [])
                    prev_total = max(
                        1.0,
                        self._total_beats,
                        max((n["start_beat"] + n["duration_beats"] for n in prev_notes), default=0.0),
                    )
                    shifted_notes = [
                        {**n, "start_beat": round(n["start_beat"] + prev_total, 4)} for n in norm_notes
                    ]
                    shifted_sustain = [
                        {**e, "beat": round(e["beat"] + prev_total, 4)} for e in norm_sustain
                    ]
                    combined_notes = prev_notes + shifted_notes
                    combined_sustain = prev_sustain + shifted_sustain
                    new_total = prev_total + chunk_beats
                    prev_kwargs["notes"] = combined_notes
                    prev_kwargs["sustain_events"] = combined_sustain or None
                    if title and title != "AI Composition":
                        prev_kwargs["title"] = title
                        self._title = title

                    # Live zero-gap append into the actively running arrangement queue!
                    if (
                        self._playing
                        and self._kind == "arrangement"
                        and self._live_pq is not None
                        and self._pass_start is not None
                    ):
                        beat_sec = self._live_beat_sec
                        pass_start = self._pass_start
                        for n in shifted_notes:
                            ch_i = None if n.get("channel") is None else max(0, min(15, int(n["channel"]) - 1))
                            heapq.heappush(
                                self._live_pq,
                                (pass_start + n["start_beat"] * beat_sec, 2, self._live_seq_i, "on", ch_i, n["note"], n["velocity"]),
                            )
                            self._live_seq_i += 1
                            heapq.heappush(
                                self._live_pq,
                                (pass_start + (n["start_beat"] + n["duration_beats"]) * beat_sec, 0, self._live_seq_i, "off", ch_i, n["note"], 0),
                            )
                            self._live_seq_i += 1
                        for ev in shifted_sustain:
                            ch_i = None if ev.get("channel") is None else max(0, min(15, int(ev["channel"]) - 1))
                            heapq.heappush(
                                self._live_pq,
                                (pass_start + ev["beat"] * beat_sec, 1, self._live_seq_i, "sus", ch_i, 1 if ev["down"] else 0, 0),
                            )
                            self._live_seq_i += 1
                        self._total_beats = new_total
                        return {
                            "title": self._title,
                            "note_count": len(combined_notes),
                            "appended_notes": len(shifted_notes),
                            "stitched_live": True,
                            "bpm": self._bpm,
                            "total_beats": round(new_total, 2),
                            "loop": self._loop,
                        }

        parsed_notes: list[tuple[float, float, int, int, int | None]] = []
        for item in norm_notes:
            ch_raw = item.get("channel")
            ch_idx = None if ch_raw is None else parse_midi_channel(ch_raw, one_based=True)
            parsed_notes.append((item["start_beat"], item["start_beat"] + item["duration_beats"], item["note"], item["velocity"], ch_idx))

        parsed_sustain: list[tuple[float, bool, int | None]] = []
        for ev in norm_sustain:
            ch_raw = ev.get("channel")
            ch_idx = None if ch_raw is None else parse_midi_channel(ch_raw, one_based=True)
            parsed_sustain.append((ev["beat"], ev["down"], ch_idx))

        total_beats = max(1.0, chunk_beats)
        beat_sec = 60.0 / bpm_val

        def _build_pq(
            pass_start: float,
            notes_src: list[tuple[float, float, int, int, int | None]],
            sus_src: list[tuple[float, bool, int | None]],
        ) -> tuple[list[tuple[float, int, int, str, int | None, int, int]], int]:
            pq_local: list[tuple[float, int, int, str, int | None, int, int]] = []
            seq_i = 0
            for start_b, end_b, m_note, vel, ch_idx in notes_src:
                heapq.heappush(pq_local, (pass_start + start_b * beat_sec, 2, seq_i, "on", ch_idx, m_note, vel))
                seq_i += 1
                heapq.heappush(pq_local, (pass_start + end_b * beat_sec, 0, seq_i, "off", ch_idx, m_note, 0))
                seq_i += 1
            for sb, down, ch_idx in sus_src:
                heapq.heappush(pq_local, (pass_start + sb * beat_sec, 1, seq_i, "sus", ch_idx, 1 if down else 0, 0))
                seq_i += 1
            return pq_local, seq_i

        def setup_initial_pq(pass_start: float) -> None:
            # Synchronously seed _live_pq BEFORE the worker thread starts to eliminate any append=True race!
            pq0, seq0 = _build_pq(pass_start, parsed_notes, parsed_sustain)
            self._live_pq = pq0
            self._live_seq_i = seq0
            self._live_beat_sec = beat_sec

        def runner(gen: int, stop_ev: threading.Event) -> None:
            if voice:
                self.midi.set_voice(voice)
            for ch_i, prog in resolved_ch_voices.items():
                self.midi.set_voice(prog, channel=ch_i)

            first_pass = True
            while not stop_ev.is_set():
                if first_pass:
                    with self._lock:
                        pq = self._live_pq if self._live_pq is not None else []
                else:
                    pass_start = time.monotonic()
                    active_notes_src = parsed_notes
                    active_sus_src = parsed_sustain
                    with self._lock:
                        if self._last_playback and self._last_playback[0] == "arrangement":
                            saved_kw = self._last_playback[1]
                            active_notes_src = [
                                (
                                    n["start_beat"],
                                    n["start_beat"] + n["duration_beats"],
                                    n["note"],
                                    n["velocity"],
                                    None if n.get("channel") is None else parse_midi_channel(n["channel"], one_based=True),
                                )
                                for n in saved_kw.get("notes", [])
                            ]
                            active_sus_src = [
                                (
                                    e["beat"],
                                    e["down"],
                                    None if e.get("channel") is None else parse_midi_channel(e["channel"], one_based=True),
                                )
                                for e in (saved_kw.get("sustain_events") or [])
                            ]
                    pq, seq_i = _build_pq(pass_start, active_notes_src, active_sus_src)
                    with self._lock:
                        if self._gen == gen:
                            self._pass_start = pass_start
                            self._live_pq = pq
                            self._live_seq_i = seq_i
                            self._live_beat_sec = beat_sec
                first_pass = False

                while not stop_ev.is_set():
                    with self._lock:
                        if not pq:
                            break
                        due_t = pq[0][0]
                    now = time.monotonic()
                    if due_t > now + 0.001:
                        if not self._sleep_until(min(due_t, now + 0.05), stop_ev):
                            break
                        continue
                    with self._lock:
                        if not pq or pq[0][0] > time.monotonic() + 0.001:
                            continue
                        _, _, _, etype, ch_idx, a, b = heapq.heappop(pq)
                    if etype == "on":
                        self.midi.note_on(a, velocity=b, channel=ch_idx)
                    elif etype == "off":
                        self.midi.note_off(a, channel=ch_idx)
                    elif etype == "sus":
                        self.midi.set_sustain(bool(a), channel=ch_idx)

                if not self._loop:
                    break
            self.midi.all_notes_off()

        if not append or self._last_playback is None or self._last_playback[0] != "arrangement":
            with self._lock:
                self._last_playback = (
                    "arrangement",
                    {
                        "notes": [dict(n) for n in norm_notes],
                        "bpm": bpm_val,
                        "title": title,
                        "loop": loop,
                        "voice": voice,
                        "channel_voices": clean_ch_voices,
                        "sustain_events": [dict(e) for e in norm_sustain] if norm_sustain else None,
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
            setup_locked=setup_initial_pq,
        )
        if wait and not loop and self._thread is not None:
            self._thread.join(timeout=(total_beats * 60.0 / bpm_val) + 2.0)
        return {
            "title": title,
            "note_count": len(norm_notes),
            "bpm": bpm_val,
            "total_beats": round(total_beats, 2),
            "loop": loop,
        }

    def play_midi_file(
        self,
        path: str | Path,
        title: str | None = None,
        tempo_scale: float = 1.0,
        loop: bool = False,
        wait: bool = False,
    ) -> dict[str, Any]:
        """Play a full standard .mid file (any length / thousands of notes) directly on USB-MIDI."""
        mid_path = Path(path)
        if not mid_path.exists():
            raise ValueError(f"MIDI file not found: {mid_path}")
        mid = mido.MidiFile(str(mid_path))
        scale = max(0.25, min(2.5, float(tempo_scale)))

        merged = mido.merge_tracks(mid.tracks)
        tpb = mid.ticks_per_beat if (mid.ticks_per_beat and mid.ticks_per_beat > 0) else 480
        tempo = 500000  # 120 BPM default MIDI tempo
        first_bpm: float | None = None
        abs_sec = 0.0
        events: list[tuple[float, mido.Message]] = []
        note_count = 0
        first_note_sec: float | None = None

        for msg in merged:
            if msg.time:
                abs_sec += mido.tick2second(msg.time, tpb, tempo) / scale
            if msg.is_meta:
                if msg.type == "set_tempo":
                    tempo = msg.tempo
                    if first_bpm is None:
                        first_bpm = mido.tempo2bpm(tempo) * scale
                continue
            if msg.type in ("note_on", "note_off", "program_change", "control_change"):
                events.append((abs_sec, msg))
                if msg.type == "note_on" and msg.velocity > 0:
                    note_count += 1
                    if first_note_sec is None:
                        first_note_sec = abs_sec

        if not events:
            raise ValueError(f"MIDI file '{mid_path.name}' contains no playable MIDI events.")

        # Trim dead leading silence (>0.25s before first note) so songs start right away instead of appearing stuck.
        if first_note_sec is not None and first_note_sec > 0.25:
            trim_sec = first_note_sec - 0.05
            events = [(max(0.0, t - trim_sec), m) for t, m in events]

        bpm_val = max(40.0, min(240.0, float(first_bpm or (120.0 * scale))))
        total_sec = max(0.5, events[-1][0])
        total_beats = max(1.0, total_sec * (bpm_val / 60.0))
        display_title = title or mid_path.stem

        def runner(gen: int, stop_ev: threading.Event) -> None:
            while not stop_ev.is_set():
                pass_start = time.monotonic()
                with self._lock:
                    if self._gen == gen:
                        self._pass_start = pass_start
                for due_offset, msg in events:
                    if stop_ev.is_set():
                        break
                    due_t = pass_start + due_offset
                    if not self._sleep_until(due_t, stop_ev):
                        break
                    ch = getattr(msg, "channel", 0)
                    if msg.type == "note_on":
                        if msg.velocity > 0:
                            self.midi.note_on(msg.note, velocity=msg.velocity, channel=ch)
                        else:
                            self.midi.note_off(msg.note, channel=ch)
                    elif msg.type == "note_off":
                        self.midi.note_off(msg.note, channel=ch)
                    elif msg.type == "program_change":
                        self.midi.set_voice(msg.program, channel=ch)
                    elif msg.type == "control_change" and msg.control == 64:
                        self.midi.set_sustain(msg.value >= 64, channel=ch)
                if not self._loop:
                    break
            self.midi.all_notes_off()

        with self._lock:
            self._last_playback = (
                "midi_file",
                {
                    "path": str(mid_path.resolve()),
                    "title": display_title,
                    "tempo_scale": scale,
                    "loop": loop,
                    "wait": False,
                },
            )
        self._start_worker(
            runner,
            kind="midi_file",
            title=display_title,
            bpm=bpm_val,
            loop=loop,
            total_beats=total_beats,
        )
        if wait and not loop and self._thread is not None:
            self._thread.join(timeout=total_sec + 3.0)
        return {
            "title": display_title,
            "path": str(mid_path.resolve()),
            "note_count": note_count,
            "duration_sec": round(total_sec, 2),
            "bpm": round(bpm_val, 1),
            "tempo_scale": scale,
            "loop": loop,
        }

    def load_midi_file(self, path: str | Path, title: str | None = None) -> dict[str, Any]:
        """Load a saved .mid file into ready-to-play state (press [Space] to play) without blasting audio."""
        mid_path = Path(path)
        if not mid_path.exists():
            raise ValueError(f"MIDI file not found: {mid_path}")
        mid = mido.MidiFile(str(mid_path))
        merged = mido.merge_tracks(mid.tracks)
        tempo = 500000
        first_bpm: float | None = None
        abs_sec = 0.0
        note_count = 0
        for msg in merged:
            if msg.time:
                abs_sec += mido.tick2second(msg.time, mid.ticks_per_beat, tempo)
            if msg.is_meta and msg.type == "set_tempo":
                tempo = msg.tempo
                if first_bpm is None:
                    first_bpm = mido.tempo2bpm(tempo)
            elif msg.type == "note_on" and msg.velocity > 0:
                note_count += 1

        bpm_val = max(40.0, min(240.0, float(first_bpm or 120.0)))
        total_sec = max(0.5, abs_sec)
        total_beats = max(1.0, total_sec * (bpm_val / 60.0))
        display_title = title or mid_path.stem

        self.stop()
        with self._lock:
            self._title = display_title
            self._bpm = bpm_val
            self._total_beats = total_beats
            self._current_beat = 0.0
            self._last_playback = (
                "midi_file",
                {
                    "path": str(mid_path.resolve()),
                    "title": display_title,
                    "tempo_scale": 1.0,
                    "loop": self._loop,
                    "wait": False,
                },
            )
        return {
            "title": display_title,
            "path": str(mid_path.resolve()),
            "note_count": note_count,
            "duration_sec": round(total_sec, 2),
            "bpm": round(bpm_val, 1),
        }

    def save_last(self, songs_dir: str | Path | None = None, name: str | None = None) -> Path:
        """Save the currently loaded/last AI arrangement, progression, chord, or MIDI file into songs/."""
        with self._lock:
            if self._last_playback is None:
                raise ValueError("No AI arrangement loaded yet to save.")
            kind, saved = self._last_playback
            kwargs = dict(saved)
            cur_title = self._title or "ai_track"

        folder = Path(songs_dir) if songs_dir is not None else default_songs_dir()
        folder.mkdir(parents=True, exist_ok=True)

        if kind == "midi_file":
            src_path = Path(kwargs["path"]).resolve()
            if src_path.parent == folder.resolve() and name is None:
                return src_path
            base = _slugify_song_name(name or kwargs.get("title") or src_path.stem)
            dst = folder / f"{base}.mid"
            idx = 2
            while dst.exists() and dst.resolve() != src_path:
                dst = folder / f"{base}_{idx}.mid"
                idx += 1
            shutil.copy2(src_path, dst)
            return dst

        base = _slugify_song_name(name or kwargs.get("title") or cur_title)
        dst = folder / f"{base}.mid"
        idx = 2
        while dst.exists():
            dst = folder / f"{base}_{idx}.mid"
            idx += 1

        voice_raw = kwargs.get("voice")
        voice_prog = parse_voice_program(voice_raw, strict=False)

        if kind == "arrangement":
            return export_midi_file(
                output_path=dst,
                bpm=float(kwargs.get("bpm", 100.0)),
                notes=kwargs.get("notes"),
                channel=self.midi.channel + 1,
                voice_program=voice_prog,
                channel_voices=kwargs.get("channel_voices"),
                sustain_events=kwargs.get("sustain_events"),
            )
        if kind == "progression":
            return export_midi_file(
                output_path=dst,
                bpm=float(kwargs.get("bpm", 90.0)),
                chords=str(kwargs.get("chords", "")),
                bars_per_chord=float(kwargs.get("bars_per_chord", 1.0)),
                channel=self.midi.channel + 1,
                voice_program=voice_prog,
            )
        if kind == "chord":
            return export_midi_file(
                output_path=dst,
                bpm=float(kwargs.get("bpm", 90.0)),
                chords=str(kwargs.get("chord", "C")),
                bars_per_chord=max(0.25, float(kwargs.get("duration_beats", 4.0)) / 4.0),
                channel=self.midi.channel + 1,
                voice_program=voice_prog,
            )
        raise ValueError(f"Unsupported playback kind '{kind}' for saving.")


def export_midi_file(
    output_path: str | Path,
    bpm: float = 90.0,
    notes: list[dict[str, Any]] | None = None,
    chords: str | None = None,
    bars_per_chord: float = 1.0,
    channel: int = 1,
    voice_program: int | None = None,
    channel_voices: dict[int | str, str | int] | None = None,
    sustain_events: list[dict[str, Any]] | None = None,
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

    default_ch = parse_midi_channel(channel, one_based=True)
    if voice_program is not None:
        prog_val = parse_voice_program(voice_program, strict=False)
        if prog_val is not None:
            track.append(mido.Message("program_change", channel=default_ch, program=prog_val, time=0))
    for ch_i, prog in normalize_channel_voices(channel_voices).items():
        track.append(mido.Message("program_change", channel=ch_i, program=prog, time=0))

    events: list[tuple[int, int, mido.Message]] = []  # (abs_tick, order, msg)

    if notes:
        for raw_item in notes:
            item = normalize_note_item(raw_item)
            m_note = item["note"]
            start_tick = int(round(item["start_beat"] * ticks_per_beat))
            dur_tick = max(12, int(round(item["duration_beats"] * ticks_per_beat)))
            vel = item["velocity"]
            ch_raw = item.get("channel")
            ch_idx = default_ch if ch_raw is None else max(0, min(15, int(ch_raw) - 1))
            events.append((start_tick, 2, mido.Message("note_on", channel=ch_idx, note=m_note, velocity=vel, time=0)))
            events.append((start_tick + dur_tick, 0, mido.Message("note_off", channel=ch_idx, note=m_note, velocity=0, time=0)))
        for ev in sustain_events or []:
            sb = max(0.0, float(ev.get("beat", ev.get("start_beat", 0.0))))
            s_tick = int(round(sb * ticks_per_beat))
            ch_raw = ev.get("channel")
            ch_idx = default_ch if ch_raw is None else parse_midi_channel(ch_raw, one_based=True)
            val = 127 if bool(ev.get("down", True)) else 0
            events.append((s_tick, 1, mido.Message("control_change", channel=ch_idx, control=64, value=val, time=0)))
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
