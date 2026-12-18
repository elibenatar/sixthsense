"""Main CLI entry point for SixthSense."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
import time

from rich.console import Console
from rich.live import Live

from src.accompanist import STYLES, Accompanist, build_voicing
from src.analyzer import TRACKING_MODES, AudioAnalyzer, ChordDetection
from src.audio_in import LiveAudioStream, WavAudioStream, list_audio_inputs
from src.band import OneManBand
from src.dashboard import render_dashboard, render_teleprompter
from src.midi_out import VOICES, MidiOutput, find_casio_port, list_midi_outputs, midi_to_note_name
from src.riff_trader import TRADE_MODES, ChordLooper, RiffTrader
from src.song_sheet import PRESET_SONGS, SongTeleprompter, parse_chart

try:
    import msvcrt
except ImportError:
    msvcrt = None  # type: ignore[assignment]

ALL_MODES = (*TRACKING_MODES, "one_man_band", *TRADE_MODES, "teach_loop")
VOICE_KEYS = tuple(VOICES.keys())
PRESET_KEYS = tuple(PRESET_SONGS.keys())
GATE_PRESETS = (0.002, 0.004, 0.008, 0.014, 0.020)


class LiveControlState:
    """Holds mutable live settings controlled by single-key shortcuts during a session."""

    def __init__(
        self,
        mode: str,
        style: str,
        voice: str,
        channel: int,
        gate: float,
        feedback_guard: bool,
        voice_leading: bool,
        include_sevenths: bool,
        midi: MidiOutput,
        analyzer: AudioAnalyzer,
        accompanist: Accompanist,
        band: OneManBand,
        trader: RiffTrader,
        looper: ChordLooper,
        humanize: bool = True,
        sustain_pedal: bool = True,
        dynamic_energy: bool = False,
        view: str = "jam",
        teleprompter: SongTeleprompter | None = None,
        preset_key: str = "let_it_be",
        tp_use_band: bool | None = None,
    ) -> None:
        self.mode_idx = ALL_MODES.index(mode) if mode in ALL_MODES else 0
        self.style_idx = STYLES.index(style) if style in STYLES else 1
        self.voice_idx = VOICE_KEYS.index(voice) if voice in VOICE_KEYS else 1
        self.gate_idx = min(range(len(GATE_PRESETS)), key=lambda i: abs(GATE_PRESETS[i] - gate))
        self.preset_idx = PRESET_KEYS.index(preset_key) if preset_key in PRESET_KEYS else 0
        self.channel = max(0, min(15, channel))
        self.feedback_guard = feedback_guard
        self.voice_leading = voice_leading
        self.include_sevenths = include_sevenths
        self.humanize = humanize
        self.sustain_pedal = sustain_pedal
        self.dynamic_energy = dynamic_energy

        self.view = "teleprompter" if view == "teleprompter" else "jam"
        self.tp_use_band = (mode == "one_man_band") if tp_use_band is None else tp_use_band
        if teleprompter is not None:
            self.teleprompter = teleprompter
        else:
            preset = PRESET_SONGS[PRESET_KEYS[self.preset_idx]]
            self.teleprompter = SongTeleprompter(
                slots=parse_chart(preset.chart),
                title=f"{preset.title} — {preset.artist}",
                bpm=preset.bpm,
                loop_song=True,
            )

        self.midi = midi
        self.analyzer = analyzer
        self.accompanist = accompanist
        self.band = band
        self.trader = trader
        self.looper = looper
        self.should_quit = False
        self.prompt_custom_chart = False
        self.notice = ""
        self._notice_until: float = 0.0

        self._ports: list[str | None] = [None] + list_midi_outputs()
        if midi.dry_run:
            self._port_idx = 0
        elif midi.port_name in self._ports:
            self._port_idx = self._ports.index(midi.port_name)
        else:
            self._port_idx = 0

        self._sync_analyzer_for_view()

    @property
    def mode(self) -> str:
        return ALL_MODES[self.mode_idx]

    @property
    def style(self) -> str:
        return STYLES[self.style_idx]

    @property
    def voice(self) -> str:
        return VOICE_KEYS[self.voice_idx]

    @property
    def gate(self) -> float:
        return GATE_PRESETS[self.gate_idx]

    @property
    def preset_key(self) -> str:
        return PRESET_KEYS[self.preset_idx]

    def _sync_analyzer_for_view(self) -> None:
        if self.view == "teleprompter":
            self.analyzer.tracking_mode = "continuous"
            self.analyzer.include_sevenths = True
        else:
            self.analyzer.tracking_mode = self.mode if self.mode in TRACKING_MODES else "strum_lock"
            self.analyzer.include_sevenths = self.include_sevenths

    def reset_outputs(self) -> None:
        """Silence all musical generators without losing current settings."""
        self.accompanist.reset(self.midi)
        self.band.reset(self.midi)
        self.trader.reset(self.midi)
        self.looper.reset(self.accompanist, self.midi)
        self.midi.all_notes_off()

    def load_preset(self, preset_key: str, now: float | None = None) -> None:
        """Load one of the built-in starter songs into the Teleprompter."""
        if preset_key not in PRESET_SONGS:
            return
        self.preset_idx = PRESET_KEYS.index(preset_key)
        preset = PRESET_SONGS[preset_key]
        slots = parse_chart(preset.chart)
        loop_flag = self.teleprompter.loop_song
        self.teleprompter = SongTeleprompter(
            slots=slots,
            title=f"{preset.title} — {preset.artist}",
            bpm=preset.bpm,
            loop_song=loop_flag,
        )
        if preset.style in STYLES:
            self.style_idx = STYLES.index(preset.style)
            self.accompanist.style = self.style
            self.band.style = self.style
        self.accompanist.default_bpm = preset.bpm
        self.band.default_bpm = preset.bpm
        self.reset_outputs()
        self.teleprompter.restart(time.monotonic() if now is None else now)
        self.set_notice(f"Song -> {preset.title} ({len(slots)} bars)", now)

    def set_notice(self, text: str, now: float | None = None, duration: float = 2.5) -> None:
        """Display a transient status notice for a few seconds."""
        t = time.monotonic() if now is None else now
        self.notice = text
        self._notice_until = t + duration

    def active_notice(self, now: float) -> str:
        """Return current transient notice if still fresh, otherwise empty string."""
        if self.notice and now <= self._notice_until:
            return self.notice
        return ""

    def load_custom_chart(self, chart_text: str, now: float | None = None, title: str = "Custom Chart") -> bool:
        """Parse and load a user-entered chord chart into the Teleprompter."""
        slots = parse_chart(chart_text)
        if not slots:
            self.set_notice("No valid chords found — keeping current song", now)
            return False
        loop_flag = self.teleprompter.loop_song
        self.teleprompter = SongTeleprompter(
            slots=slots,
            title=title,
            bpm=self.teleprompter.bpm,
            loop_song=loop_flag,
        )
        self.reset_outputs()
        self.teleprompter.restart(time.monotonic() if now is None else now)
        self.set_notice(f"Loaded '{title}' ({len(slots)} bars)", now)
        return True

    def handle_key(self, key: str, now: float | None = None) -> None:
        """Apply a single-key toggle/cycle command."""
        k = key.lower()
        now = time.monotonic() if now is None else now

        if k == "q":
            self.should_quit = True
            return

        if k == "t":
            self.view = "teleprompter" if self.view == "jam" else "jam"
            self.reset_outputs()
            self.analyzer.reset()
            self._sync_analyzer_for_view()
            if self.view == "teleprompter":
                self.teleprompter.restart(now)
                self.set_notice(f"Teleprompter -> {self.teleprompter.title}", now)
            else:
                self.set_notice(f"Free Jam -> {self.mode}", now)
            return

        # Teleprompter-only shortcuts
        if self.view == "teleprompter":
            if k == "a":
                next_key = PRESET_KEYS[(self.preset_idx + 1) % len(PRESET_KEYS)]
                self.load_preset(next_key, now=now)
                return
            if k == "w":
                self.prompt_custom_chart = True
                return
            if k == "n":
                self.teleprompter.step_next(now)
                self.set_notice(f"Bar {self.teleprompter.index + 1}/{len(self.teleprompter.slots)}", now)
                return
            if k == "b":
                self.teleprompter.step_prev(now)
                self.set_notice(f"Bar {self.teleprompter.index + 1}/{len(self.teleprompter.slots)}", now)
                return
            if k == "o":
                self.tp_use_band = not self.tp_use_band
                self.reset_outputs()
                self.set_notice(f"Ensemble -> {'One Man Band' if self.tp_use_band else 'Solo Piano'}", now)
                return
            if k == "x":
                self.teleprompter.loop_song = not self.teleprompter.loop_song
                self.set_notice(f"Loop Song -> {'ON' if self.teleprompter.loop_song else 'OFF'}", now)
                return

        if k == "m" and self.view == "jam":
            self.mode_idx = (self.mode_idx + 1) % len(ALL_MODES)
            self.reset_outputs()
            self._sync_analyzer_for_view()
            if self.mode in TRADE_MODES:
                self.trader.mode = self.mode
            self.set_notice(f"Mode -> {self.mode}", now)
        elif k == "s":
            self.style_idx = (self.style_idx + 1) % len(STYLES)
            self.accompanist.style = self.style
            self.band.style = self.style
            self.set_notice(f"Style -> {self.style}", now)
        elif k == "v":
            self.voice_idx = (self.voice_idx + 1) % len(VOICE_KEYS)
            self.accompanist.base_voice = self.voice
            self.band.base_voice = self.voice
            self.midi.set_voice(self.voice)
            self.set_notice(f"Voice -> {self.voice}", now)
        elif k == "c":
            self.channel = (self.channel + 1) % 16
            self.midi.set_channel(self.channel)
            self.midi.set_voice(self.voice)
            self.set_notice(f"MIDI Channel -> {self.channel + 1}", now)
        elif k == "p":
            self._ports = [None] + list_midi_outputs()
            self._port_idx = (self._port_idx + 1) % len(self._ports)
            try:
                self.midi.set_port(self._ports[self._port_idx])
                self.midi.set_voice(self.voice)
                self.set_notice(f"MIDI Port -> {self.midi.port_name}", now)
            except Exception as exc:
                self.set_notice(f"MIDI Port error: {exc}", now)
        elif k == "g":
            self.gate_idx = (self.gate_idx + 1) % len(GATE_PRESETS)
            self.analyzer.noise_floor = self.gate
            self.set_notice(f"Mic Gate -> {self.gate:.3f}", now)
        elif k == "f":
            self.feedback_guard = not self.feedback_guard
            self.analyzer.feedback_guard = self.feedback_guard
            self.set_notice(f"Feedback Guard -> {'ON' if self.feedback_guard else 'OFF'}", now)
        elif k == "l":
            self.voice_leading = not self.voice_leading
            self.accompanist.voice_leading = self.voice_leading
            self.band.voice_leading = self.voice_leading
            self.set_notice(f"Voice Leading -> {'ON' if self.voice_leading else 'OFF'}", now)
        elif k == "h":
            self.humanize = not self.humanize
            self.accompanist.humanize = self.humanize
            self.band.humanize = self.humanize
            self.set_notice(f"Humanize -> {'ON' if self.humanize else 'OFF'}", now)
        elif k == "u":
            self.sustain_pedal = not self.sustain_pedal
            self.accompanist.sustain_pedal = self.sustain_pedal
            self.band.sustain_pedal = self.sustain_pedal
            if not self.sustain_pedal:
                self.midi.set_sustain(False)
            self.set_notice(f"Sustain Pedal (CC 64) -> {'ON' if self.sustain_pedal else 'OFF'}", now)
        elif k == "e":
            self.dynamic_energy = not self.dynamic_energy
            self.accompanist.dynamic_energy = self.dynamic_energy
            self.band.dynamic_energy = self.dynamic_energy
            if not self.dynamic_energy:
                self.midi.set_voice(self.voice)
            self.set_notice(f"Dynamic Energy (Verse/Chorus) -> {'ON' if self.dynamic_energy else 'OFF'}", now)
        elif k == "7" and self.view == "jam":
            self.include_sevenths = not self.include_sevenths
            self.analyzer.include_sevenths = self.include_sevenths
            self.set_notice(f"Chords -> {'Extended (+7ths)' if self.include_sevenths else 'Basic (Maj/Min)'}", now)
        elif k == "k" and self.view == "jam":
            if self.mode == "teach_loop" and self.looper.lock_now(now):
                self.set_notice("LOOP LOCKED — Solo freely!", now)
        elif k == "r":
            self.reset_outputs()
            self.analyzer.reset()
            if self.view == "teleprompter":
                self.teleprompter.restart(now)
                self.set_notice("Restarted — back to Bar 1", now)
            else:
                self.set_notice("Reset — all notes silenced", now)


def _poll_keypress() -> str | None:
    """Non-blocking single keypress reader on Windows consoles."""
    if msvcrt is None or not sys.stdin.isatty():
        return None
    if msvcrt.kbhit():
        ch = msvcrt.getwch()
        if ch in ("\x00", "\xe0") and msvcrt.kbhit():
            msvcrt.getwch()  # Swallow extended arrow/function key code
            return None
        return ch
    return None


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="sixthsense",
        description="SixthSense: Real-time guitar-to-piano accompaniment for USB-MIDI keyboards.",
    )
    parser.add_argument("--list-devices", action="store_true", help="List audio inputs and MIDI outputs.")
    parser.add_argument("--test-midi", action="store_true", help="Play a C-G-Am-F test progression on MIDI out.")
    parser.add_argument("--wav", type=str, default=None, help="Read guitar audio from a .wav file instead of mic.")
    parser.add_argument("--fast", action="store_true", help="Process --wav as fast as possible (no real-time sleep).")
    parser.add_argument("--audio-device", type=str, default=None, help="Audio input device index or name.")
    parser.add_argument("--midi-port", type=str, default=None, help="MIDI output port name (auto-detects Casio).")
    parser.add_argument("--channel", type=int, default=1, help="MIDI channel 1-16 (default: 1).")
    parser.add_argument("--style", choices=STYLES, default="ballad", help="Piano accompaniment style.")
    parser.add_argument(
        "--mode",
        choices=ALL_MODES,
        default="strum_lock",
        help="Jam / tracking mode (chords, Trade Riffs, or 4-chord Teach & Solo looper).",
    )
    parser.add_argument("--voice", choices=VOICE_KEYS, default="piano", help="MIDI instrument voice.")
    parser.add_argument("--dry-run", action="store_true", help="Run without opening a physical MIDI output port.")
    parser.add_argument("--gate", type=float, default=0.004, help="Mic noise gate RMS threshold (default: 0.004).")
    parser.add_argument(
        "--feedback-guard",
        action="store_true",
        help="Enable open-speaker feedback guard (piano-attack blanking + self-note attenuation).",
    )
    parser.add_argument(
        "--sevenths",
        action="store_true",
        help="Include dominant 7th chords in detection (default: Major/Minor triads only).",
    )
    parser.add_argument(
        "--no-voice-leading",
        action="store_true",
        help="Disable smooth chord inversion voice leading.",
    )
    parser.add_argument(
        "--no-humanize",
        action="store_true",
        help="Disable chord micro-roll and velocity humanization.",
    )
    parser.add_argument(
        "--no-sustain",
        action="store_true",
        help="Disable automatic MIDI Sustain Pedal (CC 64).",
    )
    parser.add_argument(
        "--dynamic-energy",
        action="store_true",
        help="Enable Dynamic Energy Following (soft Verse -> normal Build -> loud Chorus with octaves).",
    )
    parser.add_argument(
        "--preset",
        choices=tuple(PRESET_SONGS.keys()),
        default=None,
        help="Launch Song-Sheet Teleprompter with a built-in starter song.",
    )
    parser.add_argument(
        "--song",
        type=str,
        default=None,
        help="Launch Song-Sheet Teleprompter with a custom chord chart (e.g. 'C G Am F | C G F C').",
    )
    parser.add_argument(
        "--song-file",
        type=str,
        default=None,
        help="Launch Song-Sheet Teleprompter from a text file containing chords.",
    )
    parser.add_argument("--no-ui", action="store_true", help="Disable the Rich live dashboard and print plain logs.")
    return parser.parse_args()


def _print_devices(console: Console) -> None:
    console.print("[bold]Audio Input Devices:[/bold]")
    inputs = list_audio_inputs()
    if not inputs:
        console.print("  (none found)")
    for dev in inputs:
        console.print(f"  [{dev.index}] {dev.name} ({dev.channels}ch @ {int(dev.default_samplerate)} Hz)")

    console.print("\n[bold]MIDI Output Ports:[/bold]")
    ports = list_midi_outputs()
    casio = find_casio_port(ports)
    if not ports:
        console.print("  (none found)")
    for port in ports:
        tag = " [green](Casio detected)[/green]" if port == casio else ""
        console.print(f"  - {port}{tag}")


def _run_midi_test(console: Console, midi_port: str | None, channel: int, voice: str, dry_run: bool) -> None:
    progression = [("C", 0, "maj"), ("G", 7, "maj"), ("Am", 9, "min"), ("F", 5, "maj")]
    with MidiOutput(port_name=midi_port, channel=channel, dry_run=dry_run) as midi:
        midi.set_voice(voice)
        console.print(f"[bold]Testing MIDI output:[/bold] {midi.port_name} (ch={channel + 1}, voice={voice})")
        prev_chord: list[int] | None = None
        for name, root, quality in progression:
            bass, chord = build_voicing(root, quality, prev_chord=prev_chord, voice_leading=True)
            prev_chord = chord
            midi.release_active_notes()
            midi.note_on(bass, velocity=80)
            midi.play_notes(chord, velocity=74)
            console.print(f"  Playing {name} -> notes {[bass] + chord}")
            time.sleep(0.8)
        midi.all_notes_off()
    console.print("[green]MIDI test complete.[/green]")


def _build_initial_teleprompter(args: argparse.Namespace, console: Console) -> tuple[SongTeleprompter | None, str, str, float]:
    """Build initial SongTeleprompter + (view, style, bpm) from CLI flags (or default Let It Be)."""
    start_view = "teleprompter" if (args.preset or args.song or args.song_file) else "jam"
    style = args.style
    bpm = 84.0

    if args.preset:
        preset = PRESET_SONGS[args.preset]
        title = f"{preset.title} — {preset.artist}"
        bpm = preset.bpm
        if style == "ballad":
            style = preset.style
        slots = parse_chart(preset.chart)
    elif args.song_file:
        p = Path(args.song_file)
        title = p.stem
        slots = parse_chart(p.read_text(encoding="utf-8"))
    elif args.song:
        title = "Custom Chart"
        slots = parse_chart(args.song)
    else:
        preset = PRESET_SONGS[PRESET_KEYS[0]]
        title = f"{preset.title} — {preset.artist}"
        bpm = preset.bpm
        slots = parse_chart(preset.chart)

    if not slots:
        console.print("[red]Error: No valid chords found in chart.[/red]")
        return None, start_view, style, bpm

    return SongTeleprompter(slots=slots, title=title, bpm=bpm, loop_song=True), start_view, style, bpm


def main() -> None:
    """Run SixthSense."""
    args = _parse_args()
    console = Console()

    if args.list_devices:
        _print_devices(console)
        return

    channel_idx = max(0, min(15, args.channel - 1))

    if args.test_midi:
        _run_midi_test(console, args.midi_port, channel_idx, args.voice, args.dry_run)
        return

    audio_device: int | str | None = args.audio_device
    if audio_device is not None and audio_device.isdigit():
        audio_device = int(audio_device)

    teleprompter, start_view, init_style, init_bpm = _build_initial_teleprompter(args, console)
    if teleprompter is None:
        return

    analyzer_mode = args.mode if args.mode in TRACKING_MODES else "strum_lock"
    accompanist = Accompanist(
        style=init_style,
        default_bpm=init_bpm,
        voice_leading=not args.no_voice_leading,
        humanize=not args.no_humanize,
        sustain_pedal=not args.no_sustain,
        dynamic_energy=args.dynamic_energy,
        base_voice=args.voice,
    )
    band = OneManBand(
        style=init_style,
        default_bpm=init_bpm,
        voice_leading=not args.no_voice_leading,
        humanize=not args.no_humanize,
        sustain_pedal=not args.no_sustain,
        dynamic_energy=args.dynamic_energy,
        base_voice=args.voice,
    )
    trader = RiffTrader(mode=args.mode if args.mode in TRADE_MODES else "trade_mirror")
    looper = ChordLooper()

    with MidiOutput(port_name=args.midi_port, channel=channel_idx, dry_run=args.dry_run) as midi:
        midi.set_voice(args.voice)

        if args.wav:
            stream_ctx = WavAudioStream(args.wav, sample_rate=44100, block_size=1024, realtime=not args.fast)
        else:
            stream_ctx = LiveAudioStream(device=audio_device, sample_rate=None, block_size=1024)

        with stream_ctx as audio:
            analyzer = AudioAnalyzer(
                sample_rate=audio.sample_rate,
                noise_floor=args.gate,
                feedback_guard=args.feedback_guard,
                include_sevenths=args.sevenths,
                tracking_mode=analyzer_mode,
            )
            ctrl = LiveControlState(
                mode=args.mode,
                style=init_style,
                voice=args.voice,
                channel=channel_idx,
                gate=args.gate,
                feedback_guard=args.feedback_guard,
                voice_leading=not args.no_voice_leading,
                include_sevenths=args.sevenths,
                midi=midi,
                analyzer=analyzer,
                accompanist=accompanist,
                band=band,
                trader=trader,
                looper=looper,
                humanize=not args.no_humanize,
                sustain_pedal=not args.no_sustain,
                dynamic_energy=args.dynamic_energy,
                view=start_view,
                teleprompter=teleprompter,
                preset_key=args.preset or PRESET_KEYS[0],
                tp_use_band=args.mode == "one_man_band",
            )
            initial = ChordDetection(None, None, None, 0.0, 0.0, False, init_bpm if start_view == "teleprompter" else None)

            def step(chunk, sim_time: float | None = None) -> tuple[ChordDetection, str]:
                now = time.monotonic() if sim_time is None else sim_time
                key = _poll_keypress()
                if key:
                    ctrl.handle_key(key, now=now)

                if ctrl.view == "teleprompter":
                    last_trig = band.last_trigger_time if ctrl.tp_use_band else accompanist.last_trigger_time
                    raw_det = analyzer.process_chunk(
                        chunk,
                        timestamp=now,
                        active_midi_notes=midi.active_notes,
                        last_piano_trigger_time=last_trig,
                    )
                    chart_det, status = ctrl.teleprompter.update(raw_det, now)
                    if ctrl.tp_use_band:
                        band.update(chart_det, midi, now=now)
                    else:
                        accompanist.update(chart_det, midi, now=now)
                    return chart_det, (ctrl.active_notice(now) or status)

                mode = ctrl.mode
                if mode in TRADE_MODES and trader.phase == "responding":
                    det = ChordDetection(None, None, None, 0.0, 0.0, False, None)
                    status = trader.update(det, midi, now=now)
                    return det, status

                if mode in TRADE_MODES:
                    last_trig = trader.last_trigger_time
                elif mode == "one_man_band":
                    last_trig = band.last_trigger_time
                else:
                    last_trig = accompanist.last_trigger_time
                det = analyzer.process_chunk(
                    chunk,
                    timestamp=now,
                    active_midi_notes=midi.active_notes,
                    last_piano_trigger_time=last_trig,
                )
                if mode in TRADE_MODES:
                    trader.mode = mode
                    status = trader.update(det, midi, now=now)
                    if det.detected_midi is not None:
                        det = ChordDetection(
                            chord_name=midi_to_note_name(det.detected_midi),
                            root=det.root,
                            quality=det.quality,
                            confidence=det.confidence,
                            rms=det.rms,
                            strum_detected=det.strum_detected,
                            bpm=det.bpm,
                            detected_midi=det.detected_midi,
                            chroma=det.chroma,
                        )
                elif mode == "one_man_band":
                    status = band.update(det, midi, now=now)
                elif mode == "teach_loop":
                    status = looper.update(det, accompanist, midi, now=now)
                else:
                    accompanist.update(det, midi, now=now)
                    status = ctrl.active_notice(now) or f"Mode: {mode}"
                return det, status

            try:
                if args.no_ui:
                    last_log = ""
                    if isinstance(audio, WavAudioStream):
                        sim_t = 0.0
                        for chunk in audio.chunks():
                            sim_t += len(chunk) / audio.sample_rate
                            det, status = step(chunk, sim_time=sim_t if args.fast else None)
                            if ctrl.should_quit:
                                break
                            line = status if ctrl.view == "teleprompter" else f"Chord: {det.chord_name} | {status}"
                            if line != last_log:
                                print(line)
                                last_log = line
                    else:
                        while not ctrl.should_quit:
                            chunk = audio.read_chunk()
                            if chunk is None:
                                continue
                            det, status = step(chunk)
                            line = status if ctrl.view == "teleprompter" else f"Chord: {det.chord_name} | {status}"
                            if line != last_log:
                                print(line)
                                last_log = line
                else:
                    def render(det: ChordDetection, status: str):
                        if ctrl.view == "teleprompter":
                            active_tier = band.energy.tier if ctrl.tp_use_band else accompanist.energy.tier
                            return render_teleprompter(
                                ctrl.teleprompter,
                                det,
                                midi.active_notes,
                                audio.device_name,
                                midi.port_name,
                                ctrl.style,
                                ctrl.voice,
                                use_band=ctrl.tp_use_band,
                                channel=ctrl.channel + 1,
                                gate=ctrl.gate,
                                feedback_guard=ctrl.feedback_guard,
                                voice_leading=ctrl.voice_leading,
                                humanize=ctrl.humanize,
                                sustain_pedal=ctrl.sustain_pedal,
                                dynamic_energy=ctrl.dynamic_energy,
                                energy_tier=active_tier,
                                status_text=status,
                            )
                        active_tier = band.energy.tier if ctrl.mode == "one_man_band" else accompanist.energy.tier
                        return render_dashboard(
                            det,
                            midi.active_notes,
                            audio.device_name,
                            midi.port_name,
                            ctrl.style,
                            ctrl.voice,
                            status_text=status,
                            mode=ctrl.mode,
                            channel=ctrl.channel + 1,
                            gate=ctrl.gate,
                            feedback_guard=ctrl.feedback_guard,
                            voice_leading=ctrl.voice_leading,
                            include_sevenths=ctrl.include_sevenths,
                            humanize=ctrl.humanize,
                            sustain_pedal=ctrl.sustain_pedal,
                            dynamic_energy=ctrl.dynamic_energy,
                            energy_tier=active_tier,
                        )

                    def handle_custom_chart_prompt(live_ctx: Live) -> None:
                        if not ctrl.prompt_custom_chart:
                            return
                        ctrl.prompt_custom_chart = False
                        ctrl.reset_outputs()
                        live_ctx.stop()
                        try:
                            console.print(
                                "\n[bold cyan]Enter custom chord chart[/bold cyan] "
                                "[dim](e.g. C G Am F | C G F C — press Enter to cancel):[/dim]"
                            )
                            raw_chart = input("Chart > ").strip()
                            if raw_chart:
                                ctrl.load_custom_chart(raw_chart, now=time.monotonic())
                            else:
                                ctrl.notice = "Custom chart cancelled"
                        except (EOFError, KeyboardInterrupt):
                            ctrl.notice = "Custom chart cancelled"
                        finally:
                            live_ctx.start()

                    init_status = (
                        f"READY: Play [{ctrl.teleprompter.slots[0].label}] to start"
                        if ctrl.view == "teleprompter"
                        else f"Mode: {ctrl.mode}"
                    )
                    with Live(render(initial, init_status), console=console, refresh_per_second=12) as live:
                        if isinstance(audio, WavAudioStream):
                            sim_t = 0.0
                            for chunk in audio.chunks():
                                sim_t += len(chunk) / audio.sample_rate
                                det, status = step(chunk, sim_time=sim_t if args.fast else None)
                                if ctrl.should_quit:
                                    break
                                handle_custom_chart_prompt(live)
                                live.update(render(det, status))
                        else:
                            while not ctrl.should_quit:
                                chunk = audio.read_chunk()
                                if chunk is None:
                                    continue
                                det, status = step(chunk)
                                if ctrl.should_quit:
                                    break
                                handle_custom_chart_prompt(live)
                                live.update(render(det, status))
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
