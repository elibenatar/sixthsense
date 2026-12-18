"""Song-Sheet / Chord-Chart Sync ('Smart Teleprompter') engine for SixthSense."""

from __future__ import annotations

import re
from dataclasses import dataclass

from src.analyzer import CHORD_TEMPLATES, ChordDetection
from src.midi_out import NOTE_NAMES

_FLAT_TO_SHARP: dict[str, str] = {
    "DB": "C#",
    "EB": "D#",
    "GB": "F#",
    "AB": "G#",
    "BB": "A#",
}

_NOTE_TO_PC: dict[str, int] = {name: idx for idx, name in enumerate(NOTE_NAMES)}
_CHORD_RE = re.compile(r"^([A-Ga-g])([#b]?)(m|min|7|maj7|maj)?$", re.IGNORECASE)


@dataclass(frozen=True)
class SongSlot:
    """One chord position in a song chart."""

    label: str
    root: int
    quality: str
    section: str = ""


@dataclass(frozen=True)
class PresetSong:
    """Built-in starter song definition."""

    key: str
    title: str
    artist: str
    bpm: float
    style: str
    chart: str


PRESET_SONGS: dict[str, PresetSong] = {
    "let_it_be": PresetSong(
        key="let_it_be",
        title="Let It Be",
        artist="The Beatles",
        bpm=76.0,
        style="ballad",
        chart="[Verse] C G Am F | C G F C | [Chorus] Am G F C | C G F C",
    ),
    "knockin": PresetSong(
        key="knockin",
        title="Knockin' on Heaven's Door",
        artist="Bob Dylan",
        bpm=70.0,
        style="sustained",
        chart="[Loop] G D Am Am | G D C C",
    ),
    "zombie": PresetSong(
        key="zombie",
        title="Zombie",
        artist="The Cranberries",
        bpm=84.0,
        style="coldplay_pulse",
        chart="[Main] Em C G D | Em C G D",
    ),
    "wagon_wheel": PresetSong(
        key="wagon_wheel",
        title="Wagon Wheel",
        artist="Old Crow Medicine Show",
        bpm=76.0,
        style="arpeggio",
        chart="[Main] G D Em C | G D C C",
    ),
    "rising_sun": PresetSong(
        key="rising_sun",
        title="House of the Rising Sun",
        artist="The Animals",
        bpm=80.0,
        style="arpeggio",
        chart="[Verse] Am C D F | Am C E E | Am C D F | Am E Am E",
    ),
    "blues_e": PresetSong(
        key="blues_e",
        title="12-Bar Blues in E",
        artist="Standard",
        bpm=96.0,
        style="blues_shuffle",
        chart="[12-Bar] E7 E7 E7 E7 | A7 A7 E7 E7 | B7 A7 E7 B7",
    ),
}


def parse_chord_token(token: str) -> tuple[str, int, str] | None:
    """Parse a single chord token like 'Am', 'F#m', 'Bb', 'E7' into (label, root_pc, quality)."""
    clean = token.strip().strip(",;|")
    if not clean:
        return None
    m = _CHORD_RE.match(clean)
    if not m:
        return None
    letter, accidental, suffix = m.groups()
    note_key = f"{letter.upper()}{accidental}"
    if note_key.upper() in _FLAT_TO_SHARP:
        root_name = _FLAT_TO_SHARP[note_key.upper()]
    else:
        root_name = f"{letter.upper()}{accidental}"
    if root_name not in _NOTE_TO_PC:
        return None
    root = _NOTE_TO_PC[root_name]

    suf_low = (suffix or "").lower()
    if suf_low in ("m", "min"):
        quality = "min"
        label = f"{letter.upper()}{accidental}m"
    elif suf_low == "7":
        quality = "7"
        label = f"{letter.upper()}{accidental}7"
    else:
        quality = "maj"
        label = f"{letter.upper()}{accidental}"
    return label, root, quality


def parse_chart(chart_text: str) -> list[SongSlot]:
    """Parse a chord chart string (supporting pipes, newlines, and [Section] headers)."""
    slots: list[SongSlot] = []
    current_section = ""
    # Split on whitespace and pipes while preserving [Section] tokens.
    tokens = re.findall(r"\[[^\]]+\]|[^\s|]+", chart_text)
    for tok in tokens:
        if tok.startswith("[") and tok.endswith("]"):
            current_section = tok[1:-1].strip()
            continue
        parsed = parse_chord_token(tok)
        if parsed is not None:
            label, root, quality = parsed
            slots.append(SongSlot(label=label, root=root, quality=quality, section=current_section))
    return slots


def score_slot_against_chroma(slot: SongSlot, chroma: tuple[float, ...]) -> float:
    """Compute how strongly a 12-bin chromagram matches a specific song slot (0.0..1.0)."""
    if not chroma or len(chroma) != 12:
        return 0.0
    norm = sum(c * c for c in chroma) ** 0.5
    if norm <= 1e-6:
        return 0.0

    intervals = CHORD_TEMPLATES.get(slot.quality, CHORD_TEMPLATES["maj"])
    tpl = [0.0] * 12
    in_chord = [False] * 12
    for semi, weight in intervals:
        pc = (slot.root + semi) % 12
        tpl[pc] = weight
        in_chord[pc] = True
    tpl_norm = sum(v * v for v in tpl) ** 0.5
    if tpl_norm <= 1e-6:
        return 0.0

    dot = 0.0
    out_pen = 0.0
    for i in range(12):
        c = chroma[i] / norm
        if in_chord[i]:
            dot += c * (tpl[i] / tpl_norm)
        else:
            out_pen += c * 0.18
    return max(0.0, min(1.0, dot - out_pen))


class SongTeleprompter:
    """Tracks where you are in a chord chart using binary current-vs-next matching."""

    def __init__(
        self,
        slots: list[SongSlot],
        title: str = "Custom Chart",
        bpm: float = 84.0,
        loop_song: bool = True,
        beats_per_slot: float = 4.0,
        min_hold_sec: float = 0.40,
    ) -> None:
        if not slots:
            raise ValueError("Chord chart must contain at least one valid chord.")
        self.slots = list(slots)
        self.title = title
        self.bpm = bpm
        self.loop_song = loop_song
        self.beats_per_slot = beats_per_slot
        self.min_hold_sec = min_hold_sec

        self.index: int = -1  # -1 = waiting for first chord
        self.finished: bool = False
        self.last_advance_time: float = 0.0
        self._next_match_since: float | None = None
        self.curr_score: float = 0.0
        self.next_score: float = 0.0

    @property
    def current_slot(self) -> SongSlot | None:
        if 0 <= self.index < len(self.slots):
            return self.slots[self.index]
        return None

    @property
    def next_slot(self) -> SongSlot | None:
        if self.index < 0:
            return self.slots[0]
        nxt = self.index + 1
        if nxt < len(self.slots):
            return self.slots[nxt]
        return self.slots[0] if self.loop_song else None

    def restart(self, now: float = 0.0) -> None:
        self.index = -1
        self.finished = False
        self.last_advance_time = now
        self._next_match_since = None
        self.curr_score = 0.0
        self.next_score = 0.0

    def step_next(self, now: float) -> None:
        if self.index < 0:
            self.index = 0
        elif self.index + 1 < len(self.slots):
            self.index += 1
        elif self.loop_song:
            self.index = 0
        else:
            self.finished = True
            return
        self.finished = False
        self.last_advance_time = now
        self._next_match_since = None

    def step_prev(self, now: float) -> None:
        if self.index <= 0:
            self.index = 0
        else:
            self.index -= 1
        self.finished = False
        self.last_advance_time = now
        self._next_match_since = None

    def jump_to(self, idx: int, now: float) -> None:
        self.index = max(0, min(len(self.slots) - 1, int(idx)))
        self.finished = False
        self.last_advance_time = now
        self._next_match_since = None

    def update(self, detection: ChordDetection, now: float) -> tuple[ChordDetection, str]:
        """Track guitar position and emit a guaranteed-correct ChordDetection from the song chart."""
        if detection.bpm:
            self.bpm = detection.bpm

        if self.finished:
            empty = ChordDetection(None, None, None, 0.0, detection.rms, False, self.bpm, chroma=detection.chroma)
            return empty, f"SONG COMPLETE: {self.title} (press [R] to restart)"

        # Require actual gated chroma energy (not tiny room-hiss RMS) so silence never triggers bars.
        has_signal = any(c > 1e-4 for c in detection.chroma)

        # Waiting for the guitarist to start the first chord.
        if self.index < 0:
            first = self.slots[0]
            self.next_score = score_slot_against_chroma(first, detection.chroma) if has_signal else 0.0
            if has_signal and (self.next_score >= 0.45 or (detection.strum_detected and self.next_score >= 0.30)):
                self.index = 0
                self.last_advance_time = now
                self._next_match_since = None
            else:
                wait = ChordDetection(None, None, None, self.next_score, detection.rms, False, self.bpm, chroma=detection.chroma)
                return wait, f"READY: Play [{first.label}] to start '{self.title}'"

        curr = self.slots[self.index]
        nxt = self.next_slot
        self.curr_score = score_slot_against_chroma(curr, detection.chroma) if has_signal else 0.0
        self.next_score = (score_slot_against_chroma(nxt, detection.chroma) if (nxt and has_signal) else 0.0)

        elapsed_on_slot = now - self.last_advance_time
        if nxt is not None and has_signal:
            same_chord = (nxt.root == curr.root) and (nxt.quality == curr.quality)
            if same_chord:
                # Repeated bar of the same chord: only advance while actively playing that chord.
                bar_sec = (60.0 / self.bpm) * self.beats_per_slot
                if self.curr_score >= 0.32 and (
                    (detection.strum_detected and elapsed_on_slot >= bar_sec * 0.72)
                    or (elapsed_on_slot >= bar_sec * 1.05)
                ):
                    self.step_next(now)
            else:
                # Binary current-vs-next match: only advances when next chord clearly beats current!
                next_wins = self.next_score >= 0.48 and (self.next_score > self.curr_score + 0.06)
                if elapsed_on_slot >= self.min_hold_sec and next_wins:
                    if self._next_match_since is None:
                        self._next_match_since = now
                    elif (now - self._next_match_since) >= 0.075 or detection.strum_detected:
                        self.step_next(now)
                else:
                    self._next_match_since = None
        else:
            self._next_match_since = None

        active = self.slots[self.index]
        upcoming = self.next_slot
        out = ChordDetection(
            chord_name=active.label,
            root=active.root,
            quality=active.quality,
            confidence=max(self.curr_score, 0.85),
            rms=detection.rms,
            strum_detected=detection.strum_detected,
            bpm=self.bpm,
            detected_midi=detection.detected_midi,
            chroma=detection.chroma,
        )
        next_txt = upcoming.label if upcoming else "END"
        sec_txt = f" · {active.section}" if active.section else ""
        status = f"TELEPROMPTER ({self.index + 1}/{len(self.slots)}{sec_txt}): [{active.label}] -> Next: {next_txt}"
        return out, status
