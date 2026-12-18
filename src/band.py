"""One Man Band engine: drives Keys (Ch 1), Acoustic Bass (Ch 2), and Drums (Ch 10) simultaneously."""

from __future__ import annotations

import random
import time

from src.accompanist import EnergyTracker, build_voicing
from src.analyzer import ChordDetection
from src.midi_out import MidiOutput

# General MIDI Drum Map (Channel 10 = index 9)
DRUM_CH = 9
KICK = 36
SNARE = 38
HIHAT_CLOSED = 42
HIHAT_OPEN = 46
CRASH = 49

# General MIDI Acoustic Bass program
ACOUSTIC_BASS_PROGRAM = 32


class OneManBand:
    """Drives a full 3-piece backing band (Keys + Acoustic Bass + Drums) synced to guitar."""

    def __init__(
        self,
        style: str = "ballad",
        default_bpm: float = 95.0,
        silence_timeout: float = 1.8,
        voice_leading: bool = True,
        humanize: bool = True,
        sustain_pedal: bool = True,
        dynamic_energy: bool = False,
        base_voice: str = "piano",
    ) -> None:
        self.style = style
        self.default_bpm = default_bpm
        self.silence_timeout = silence_timeout
        self.voice_leading = voice_leading
        self.humanize = humanize
        self.sustain_pedal = sustain_pedal
        self.dynamic_energy = dynamic_energy
        self.base_voice = base_voice
        self.energy = EnergyTracker()
        self._applied_energy_voice: str | None = None

        self._current_chord: str | None = None
        self._current_root: int | None = None
        self._current_quality: str | None = None
        self._current_voicing: list[int] | None = None
        self._bass_initialized: bool = False
        self._last_sound_time: float = time.monotonic()
        self._last_step_time: float = 0.0
        self.last_trigger_time: float = -10.0
        self._staccato_off_time: float | None = None
        self._step_index: int = 0
        self._rng = random.Random()

    @staticmethod
    def bass_channel(midi: MidiOutput) -> int:
        """Use MIDI Channel 2 (index 1), or Channel 3 (index 2) if primary keys are on Ch 2."""
        return 2 if midi.channel == 1 else 1

    def _vel(self, base: int, spread: int = 5) -> int:
        if not self.humanize:
            return max(1, min(127, base))
        return max(20, min(122, base + self._rng.randint(-spread, spread)))

    def _chord_vels(self, notes: list[int], base: int) -> list[int]:
        if not self.humanize or not notes:
            return [max(1, min(127, base))] * len(notes)
        last = len(notes) - 1
        return [self._vel(base + (5 if i == last else (-2 if i > 0 else 0))) for i in range(len(notes))]

    def _roll_sec(self, tight: bool = False) -> float:
        if not self.humanize:
            return 0.0
        return self._rng.uniform(0.002, 0.004) if tight else self._rng.uniform(0.006, 0.011)

    @property
    def effective_style(self) -> str:
        if not self.dynamic_energy:
            return self.style
        if self.energy.tier == "verse":
            return "sustained"
        if self.energy.tier == "chorus":
            return "coldplay_pulse"
        return self.style

    def reset(self, midi: MidiOutput | None = None) -> None:
        if midi is not None:
            midi.all_notes_off()
        self._current_chord = None
        self._current_root = None
        self._current_quality = None
        self._current_voicing = None
        self._bass_initialized = False
        self._staccato_off_time = None
        self._step_index = 0
        self.energy.reset()
        self._applied_energy_voice = None

    def _subdivision_sec(self, beat_sec: float) -> float:
        if self.effective_style == "blues_shuffle":
            return beat_sec * (0.60 if self._step_index % 2 == 0 else 0.40)
        return beat_sec / 2.0  # 8th-note grid for full band drums/bass/keys

    def update(self, detection: ChordDetection, midi: MidiOutput, now: float | None = None) -> str:
        """Advance the 3-piece band based on detected guitar chord and tempo."""
        now = time.monotonic() if now is None else now

        if self._staccato_off_time is not None and now >= self._staccato_off_time:
            midi.release_active_notes(channel=midi.channel)
            self._staccato_off_time = None

        if detection.chord_name is None or detection.root is None or detection.quality is None:
            if self._current_chord is not None and (now - self._last_sound_time) > self.silence_timeout:
                self.reset(midi)
            if self._current_chord is None:
                return "ONE MAN BAND — Strum a chord to bring in Keys, Bass & Drums!"
            return f"ONE MAN BAND: {self._current_chord} (Ch {midi.channel + 1} Keys · Ch {self.bass_channel(midi) + 1} Bass · Ch 10 Drums)"

        self._last_sound_time = now
        prev_tier = self.energy.tier
        if self.dynamic_energy:
            self.energy.update(detection.rms, now)
        tier_changed = self.dynamic_energy and (self.energy.tier != prev_tier)

        bpm = detection.bpm or self.default_bpm
        beat_sec = 60.0 / bpm

        if not self._bass_initialized:
            midi.set_voice(ACOUSTIC_BASS_PROGRAM, channel=self.bass_channel(midi))
            self._bass_initialized = True

        if detection.chord_name != self._current_chord or tier_changed:
            if detection.chord_name != self._current_chord:
                self._current_chord = detection.chord_name
                self._current_root = detection.root
                self._current_quality = detection.quality
                _, self._current_voicing = build_voicing(
                    detection.root,
                    detection.quality,
                    prev_chord=self._current_voicing,
                    voice_leading=self.voice_leading,
                )
            if self.dynamic_energy and self.base_voice != "keep":
                target_voice = "strings" if self.energy.tier == "verse" else self.base_voice
                if target_voice != self._applied_energy_voice:
                    midi.set_voice(target_voice, channel=midi.channel)
                    self._applied_energy_voice = target_voice
            self._step_index = 0
            self._trigger_band_step(midi, is_new_chord=True, now=now, beat_sec=beat_sec)
            self._last_step_time = now
            self.last_trigger_time = now
        elif (now - self._last_step_time) >= self._subdivision_sec(beat_sec):
            self._step_index += 1
            self._trigger_band_step(midi, is_new_chord=False, now=now, beat_sec=beat_sec)
            self._last_step_time = now
            self.last_trigger_time = now

        energy_tag = f" · {self.energy.tier.upper()}" if self.dynamic_energy else ""
        return (
            f"ONE MAN BAND ({bpm:.0f} BPM{energy_tag}): {self._current_chord} "
            f"[Ch {midi.channel + 1} Keys · Ch {self.bass_channel(midi) + 1} Bass · Ch 10 Drums]"
        )

    def _trigger_band_step(
        self,
        midi: MidiOutput,
        is_new_chord: bool,
        now: float,
        beat_sec: float,
    ) -> None:
        if self._current_root is None or self._current_quality is None or self._current_voicing is None:
            return

        keys_ch = midi.channel
        bass_ch = self.bass_channel(midi)
        step = self._step_index % 8  # 8 eighth-notes per 4/4 bar
        root = self._current_root
        chord = list(self._current_voicing)
        eff = self.effective_style
        vel_scale = (0.78 if self.energy.tier == "verse" else (1.18 if self.energy.tier == "chorus" else 1.0)) if self.dynamic_energy else 1.0

        if self.dynamic_energy and self.energy.tier == "chorus" and chord:
            top_oct = chord[0] + 12
            if top_oct <= 84 and top_oct not in chord:
                chord.append(top_oct)

        def sv(v: int) -> int:
            return max(20, min(124, int(round(v * vel_scale))))

        # Acoustic bass pocket: C2..B2 (MIDI 36..47)
        bass_root = 36 + root
        if bass_root < 40:
            bass_root += 12  # Keep above E2 (40) for punch on small speakers
        bass_fifth = bass_root + 7 if (bass_root + 7) <= 55 else bass_root - 5

        # ---- 1. DRUMS (Channel 10) ----
        midi.release_active_notes(channel=DRUM_CH)
        if self.dynamic_energy and self.energy.tier == "verse":
            # Soft verse: gentle hi-hat pulse + light kick on beat 1 only.
            midi.note_on(HIHAT_CLOSED, self._vel(sv(54 if step % 2 == 0 else 42)), channel=DRUM_CH)
            if step == 0:
                midi.note_on(KICK, self._vel(sv(76)), channel=DRUM_CH)
        elif eff == "reggae_skank":
            midi.note_on(HIHAT_OPEN if step == 6 else HIHAT_CLOSED, self._vel(sv(66 if step % 2 == 0 else 50)), channel=DRUM_CH)
            if step == 4:
                midi.note_on(KICK, self._vel(sv(96)), channel=DRUM_CH)
                midi.note_on(SNARE, self._vel(sv(86)), channel=DRUM_CH)
        elif eff == "coldplay_pulse":
            midi.note_on(HIHAT_CLOSED, self._vel(sv(72 if step % 2 == 0 else 56)), channel=DRUM_CH)
            if step in (0, 3, 4):
                midi.note_on(KICK, self._vel(sv(98 if step in (0, 4) else 80)), channel=DRUM_CH)
            if step in (2, 6):
                midi.note_on(SNARE, self._vel(sv(92)), channel=DRUM_CH)
        else:
            midi.note_on(HIHAT_CLOSED, self._vel(sv(68 if step % 2 == 0 else 52)), channel=DRUM_CH)
            if step in (0, 4):
                midi.note_on(KICK, self._vel(sv(96 if step == 0 else 88)), channel=DRUM_CH)
            if step in (2, 6):
                midi.note_on(SNARE, self._vel(sv(88)), channel=DRUM_CH)

        if is_new_chord and step == 0 and not (self.dynamic_energy and self.energy.tier == "verse"):
            midi.note_on(CRASH, self._vel(sv(68)), channel=DRUM_CH)

        # ---- 2. ACOUSTIC BASS (Channel 2) ----
        if eff == "blues_shuffle":
            if step in (0, 2, 4, 6):
                third = bass_root + (3 if self._current_quality == "min" else 4)
                walk = {0: bass_root, 2: third, 4: bass_root + 7, 6: bass_root + 9}
                midi.release_active_notes(channel=bass_ch)
                midi.note_on(walk[step], self._vel(sv(90 if step == 0 else 82)), channel=bass_ch)
        elif eff == "reggae_skank":
            if step in (0, 3, 6):
                midi.release_active_notes(channel=bass_ch)
                midi.note_on(bass_root if step != 6 else bass_fifth, self._vel(sv(92 if step == 0 else 78)), channel=bass_ch)
        elif eff == "coldplay_pulse":
            midi.release_active_notes(channel=bass_ch)
            midi.note_on(bass_root, self._vel(sv(90 if step in (0, 4) else 74)), channel=bass_ch)
        else:
            if step in (0, 4, 7):
                midi.release_active_notes(channel=bass_ch)
                note = bass_root if step in (0, 7) else bass_fifth
                vel = 92 if step == 0 else (84 if step == 4 else 72)
                midi.note_on(note, self._vel(sv(vel)), channel=bass_ch)

        # ---- 3. KEYS / CHORDS (Primary Channel, default Ch 1) ----
        use_sustain = self.sustain_pedal and eff not in ("reggae_skank", "blues_shuffle")
        if not use_sustain:
            midi.set_sustain(False, channel=keys_ch)
        elif is_new_chord:
            midi.set_sustain(False, channel=keys_ch)

        if eff == "reggae_skank":
            if step % 2 == 1:
                midi.release_active_notes(channel=keys_ch)
                midi.play_notes(chord, velocities=self._chord_vels(chord, sv(80)), roll_sec=self._roll_sec(tight=True), channel=keys_ch)
                self._staccato_off_time = now + min(0.14, beat_sec * 0.22)
        elif eff == "blues_shuffle":
            if step in (0, 5):
                midi.release_active_notes(channel=keys_ch)
                rh = chord[:3]
                midi.play_notes(rh, velocities=self._chord_vels(rh, sv(72 if step == 0 else 64)), roll_sec=self._roll_sec(tight=True), channel=keys_ch)
        elif eff == "arpeggio":
            pattern = chord + [chord[0] + 12]
            midi.release_active_notes(channel=keys_ch)
            midi.note_on(pattern[step % len(pattern)], self._vel(sv(74)), channel=keys_ch)
            if use_sustain:
                midi.set_sustain(True, channel=keys_ch)
        elif eff == "alberti":
            c0 = chord[0]
            c1 = chord[1] if len(chord) > 1 else c0 + 4
            c2 = chord[2] if len(chord) > 2 else c0 + 7
            pattern = (c0, c2, c1, c2)
            midi.release_active_notes(channel=keys_ch)
            midi.note_on(pattern[step % 4], self._vel(sv(72)), channel=keys_ch)
            if use_sustain:
                midi.set_sustain(True, channel=keys_ch)
        elif eff == "coldplay_pulse":
            midi.release_active_notes(channel=keys_ch)
            base_vel = 80 if step in (0, 4) else (66 if step % 2 == 0 else 58)
            midi.play_notes(chord, velocities=self._chord_vels(chord, sv(base_vel)), roll_sec=self._roll_sec(tight=True), channel=keys_ch)
            if use_sustain:
                midi.set_sustain(True, channel=keys_ch)
        elif eff == "sustained":
            if is_new_chord:
                midi.release_active_notes(channel=keys_ch)
                midi.play_notes(chord, velocities=self._chord_vels(chord, sv(70)), roll_sec=self._roll_sec(), channel=keys_ch)
                if use_sustain:
                    midi.set_sustain(True, channel=keys_ch)
        else:
            if step in (0, 4):
                midi.release_active_notes(channel=keys_ch)
                midi.play_notes(
                    chord,
                    velocities=self._chord_vels(chord, sv(74 if step == 0 else 60)),
                    roll_sec=self._roll_sec(),
                    channel=keys_ch,
                )
                if use_sustain:
                    midi.set_sustain(True, channel=keys_ch)
