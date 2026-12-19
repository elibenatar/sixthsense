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
from src.bridge import DEFAULT_BRIDGE_PORT, GuitarListenSession, LocalBridgeServer
from src.dashboard import render_ai_studio, render_dashboard, render_teleprompter
from src.midi_out import VOICES, MidiOutput, find_casio_port, list_midi_outputs, midi_to_note_name, parse_midi_channel
from src.riff_trader import TRADE_MODES, ChordLooper, RiffTrader
from src.sequencer import BackgroundSequencer, default_songs_dir, export_midi_file, list_saved_songs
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
        songs_dir: Path | str | None = None,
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

        self.view = view if view in ("jam", "teleprompter", "ai_studio") else "jam"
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
        self.sequencer = BackgroundSequencer(midi)
        self.songs_dir: Path = Path(songs_dir) if songs_dir is not None else default_songs_dir()
        self._saved_songs: list[Path] = list_saved_songs(self.songs_dir)
        self._saved_idx: int = -1
        self.listen_session: GuitarListenSession | None = None
        self.last_ai_command: str = ""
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
        if self.view in ("teleprompter", "ai_studio"):
            self.analyzer.tracking_mode = "continuous"
            self.analyzer.include_sevenths = True
        else:
            self.analyzer.tracking_mode = self.mode if self.mode in TRACKING_MODES else "strum_lock"
            self.analyzer.include_sevenths = self.include_sevenths

    def refresh_saved_songs(self) -> list[Path]:
        """Refresh the list of saved .mid files in self.songs_dir."""
        self._saved_songs = list_saved_songs(self.songs_dir)
        if not self._saved_songs:
            self._saved_idx = -1
        elif self._saved_idx >= len(self._saved_songs):
            self._saved_idx = 0
        return self._saved_songs

    def saved_library_label(self) -> str:
        if 0 <= self._saved_idx < len(self._saved_songs):
            return f"[{self._saved_idx + 1}/{len(self._saved_songs)}] {self._saved_songs[self._saved_idx].stem}"
        return ""

    def browse_saved_song(self, delta: int, now: float) -> None:
        """Step forward/backward through saved .mid songs in songs/ and load ready for [Space]."""
        songs = self.refresh_saved_songs()
        if not songs:
            self.set_notice(f"No saved .mid files in {self.songs_dir.name}/ yet", now)
            return
        if self._saved_idx < 0:
            self._saved_idx = 0 if delta >= 0 else len(songs) - 1
        else:
            self._saved_idx = (self._saved_idx + delta) % len(songs)
        target = songs[self._saved_idx]
        try:
            info = self.sequencer.load_midi_file(target)
            self.set_notice(
                f"Loaded [{self._saved_idx + 1}/{len(songs)}] {info['title']} ({info['duration_sec']:.0f}s) — press [Space] to play",
                now,
                duration=4.0,
            )
        except Exception as exc:
            self.set_notice(f"Could not load {target.name}: {exc}", now)

    def reset_outputs(self) -> None:
        """Silence all musical generators and any running AI sequencer without losing settings."""
        self.sequencer.stop()
        self.accompanist.reset(self.midi)
        self.band.reset(self.midi)
        self.trader.reset(self.midi)
        self.looper.reset(self.accompanist, self.midi)
        self.midi.all_notes_off()

    def start_listen_capture(self, seconds: float = 6.0, now: float | None = None) -> GuitarListenSession:
        """Pause outgoing MIDI and capture a timed window of live guitar input for AI/MCP."""
        t = time.monotonic() if now is None else now
        self.view = "ai_studio"
        self.reset_outputs()
        self.analyzer.reset()
        self._sync_analyzer_for_view()
        sess = GuitarListenSession(duration_sec=seconds, start_time=t)
        self.listen_session = sess
        self.last_ai_command = f"listen_to_guitar({sess.duration_sec:.1f}s)"
        self.set_notice(f"AI listening to guitar ({sess.duration_sec:.1f}s)...", t, duration=sess.duration_sec)
        return sess

    def dispatch_bridge(self, action: str, payload: dict) -> dict:
        """Handle a localhost MCP bridge command safely on the shared live hardware."""
        now = time.monotonic()
        if action == "status":
            seq = self.sequencer.status()
            return {
                "view": self.view,
                "mode": self.mode,
                "style": self.style,
                "voice": self.voice,
                "midi_port": self.midi.port_name,
                "channel": self.channel + 1,
                "gate": self.gate,
                "feedback_guard": self.feedback_guard,
                "voice_leading": self.voice_leading,
                "humanize": self.humanize,
                "sustain_pedal": self.sustain_pedal,
                "dynamic_energy": self.dynamic_energy,
                "active_notes": [midi_to_note_name(n) for n in sorted(self.midi.active_notes)],
                "midi_outputs": list_midi_outputs(),
                "audio_inputs": [{"index": d.index, "name": d.name} for d in list_audio_inputs()],
                "teleprompter": {
                    "title": self.teleprompter.title,
                    "bar": self.teleprompter.index + 1,
                    "total_bars": len(self.teleprompter.slots),
                    "current_chord": self.teleprompter.current_slot.label if self.teleprompter.current_slot else None,
                    "next_chord": self.teleprompter.next_slot.label if self.teleprompter.next_slot else None,
                    "bpm": self.teleprompter.bpm,
                    "one_man_band": self.tp_use_band,
                    "loop_song": self.teleprompter.loop_song,
                },
                "sequencer": {
                    "playing": seq.playing,
                    "kind": seq.kind,
                    "title": seq.title,
                    "bpm": seq.bpm,
                    "loop": seq.loop,
                    "current_beat": seq.current_beat,
                    "total_beats": seq.total_beats,
                    "elapsed_sec": seq.elapsed_sec,
                    "total_sec": seq.total_sec,
                    "progress": seq.progress,
                    "current_chord": seq.current_chord,
                    "last_error": seq.last_error,
                },
            }

        if action == "configure":
            if "midi_port" in payload:
                port_req = payload["midi_port"]
                self.midi.set_port(None if port_req in (None, "", "dry_run") else str(port_req))
            if "channel" in payload and payload["channel"] is not None:
                ch_idx = parse_midi_channel(payload["channel"], one_based=True)
                self.channel = ch_idx
                self.midi.set_channel(ch_idx)
            if "voice" in payload and payload["voice"] in VOICE_KEYS:
                self.voice_idx = VOICE_KEYS.index(payload["voice"])
                self.accompanist.base_voice = self.voice
                self.band.base_voice = self.voice
                self.midi.set_voice(self.voice)
            if "style" in payload and payload["style"] in STYLES:
                self.style_idx = STYLES.index(payload["style"])
                self.accompanist.style = self.style
                self.band.style = self.style
            if "mode" in payload and payload["mode"] in ALL_MODES:
                self.mode_idx = ALL_MODES.index(payload["mode"])
                if self.mode in TRADE_MODES:
                    self.trader.mode = self.mode
                self._sync_analyzer_for_view()
            if "one_man_band" in payload and payload["one_man_band"] is not None:
                self.tp_use_band = bool(payload["one_man_band"])
            if "gate" in payload and payload["gate"] is not None:
                self.analyzer.noise_floor = max(0.001, float(payload["gate"]))
            if "feedback_guard" in payload and payload["feedback_guard"] is not None:
                self.feedback_guard = bool(payload["feedback_guard"])
                self.analyzer.feedback_guard = self.feedback_guard
            if "voice_leading" in payload and payload["voice_leading"] is not None:
                self.voice_leading = bool(payload["voice_leading"])
                self.accompanist.voice_leading = self.voice_leading
                self.band.voice_leading = self.voice_leading
            if "humanize" in payload and payload["humanize"] is not None:
                self.humanize = bool(payload["humanize"])
                self.accompanist.humanize = self.humanize
                self.band.humanize = self.humanize
            if "sustain_pedal" in payload and payload["sustain_pedal"] is not None:
                self.sustain_pedal = bool(payload["sustain_pedal"])
                self.accompanist.sustain_pedal = self.sustain_pedal
                self.band.sustain_pedal = self.sustain_pedal
                if not self.sustain_pedal:
                    self.midi.set_sustain(False)
            if "dynamic_energy" in payload and payload["dynamic_energy"] is not None:
                self.dynamic_energy = bool(payload["dynamic_energy"])
                self.accompanist.dynamic_energy = self.dynamic_energy
                self.band.dynamic_energy = self.dynamic_energy
            self.last_ai_command = f"configure_rig({', '.join(payload.keys())})"
            self.set_notice("AI updated rig settings", now)
            return self.dispatch_bridge("status", {})

        if action == "play_chord":
            self.view = "ai_studio"
            self.reset_outputs()
            self._sync_analyzer_for_view()
            res = self.sequencer.play_chord(
                chord=str(payload["chord"]),
                duration_beats=float(payload.get("duration_beats", 4.0)),
                bpm=float(payload.get("bpm", 90.0)),
                voice=payload.get("voice"),
                velocity=int(payload.get("velocity", 80)),
                sustain=bool(payload.get("sustain", True)),
                blocking=bool(payload.get("wait", False)),
            )
            self.last_ai_command = f"play_chord({res['chord']})"
            self.set_notice(f"AI playing chord {res['chord']}", now)
            return res

        if action == "play_progression":
            self.view = "ai_studio"
            self.reset_outputs()
            self._sync_analyzer_for_view()
            res = self.sequencer.play_progression(
                chords=str(payload["chords"]),
                bpm=float(payload.get("bpm", 90.0)),
                style=str(payload.get("style", self.style)),
                bars_per_chord=float(payload.get("bars_per_chord", 1.0)),
                one_man_band=bool(payload.get("one_man_band", False)),
                voice=payload.get("voice"),
                loop=bool(payload.get("loop", False)),
                title=payload.get("title"),
                voice_leading=self.voice_leading,
                humanize=self.humanize,
                sustain_pedal=self.sustain_pedal,
                wait=bool(payload.get("wait", False)),
            )
            self.last_ai_command = f"play_progression({res['title']}, {res['bpm']:.0f} BPM)"
            self.set_notice(f"AI playing {res['title']}", now)
            return res

        if action == "play_arrangement":
            is_append = bool(payload.get("append", False))
            self.view = "ai_studio"
            if not is_append:
                self.reset_outputs()
            self._sync_analyzer_for_view()
            res = self.sequencer.play_arrangement(
                notes=payload.get("notes"),
                bpm=float(payload.get("bpm", 100.0)),
                title=str(payload.get("title", "AI Composition")),
                loop=bool(payload.get("loop", False)),
                voice=payload.get("voice"),
                channel_voices=payload.get("channel_voices"),
                sustain_events=payload.get("sustain_events"),
                sections=payload.get("sections"),
                order=payload.get("order"),
                append=is_append,
                wait=bool(payload.get("wait", False)),
            )
            tag = "appended" if is_append else f"{res['note_count']} notes"
            self.last_ai_command = f"play_arrangement({res['title']}, {tag})"
            self.set_notice(f"AI {'appended to' if is_append else 'playing'} {res['title']}", now)
            return res

        if action == "play_midi_file":
            self.view = "ai_studio"
            self.reset_outputs()
            self._sync_analyzer_for_view()
            res = self.sequencer.play_midi_file(
                path=str(payload["path"]),
                title=payload.get("title"),
                tempo_scale=float(payload.get("tempo_scale", 1.0)),
                loop=bool(payload.get("loop", False)),
                wait=bool(payload.get("wait", False)),
            )
            self.last_ai_command = f"play_midi_file({res['title']}, {res['note_count']} notes)"
            self.set_notice(f"AI playing MIDI file: {res['title']}", now)
            return res

        if action == "stop":
            self.reset_outputs()
            self.last_ai_command = "stop_playback()"
            self.set_notice("AI playback stopped", now)
            return {"stopped": True}

        if action == "listen_to_guitar":
            seconds = float(payload.get("seconds", 6.0))
            if "gate" in payload and payload["gate"] is not None:
                self.analyzer.noise_floor = max(0.001, float(payload["gate"]))
            sess = self.start_listen_capture(seconds=seconds, now=now)
            result = sess.wait_result(timeout=seconds + 3.0)
            if self.listen_session is sess:
                self.listen_session = None
            return result

        if action == "load_teleprompter":
            self.reset_outputs()
            preset_key = payload.get("preset")
            if preset_key and preset_key in PRESET_SONGS:
                self.load_preset(str(preset_key), now=now)
            else:
                chart_text = str(payload.get("chart", ""))
                title = str(payload.get("title", "AI Song Chart"))
                if not self.load_custom_chart(chart_text, now=now, title=title):
                    raise ValueError(f"No valid chords found in chart '{chart_text}'.")
            if "bpm" in payload and payload["bpm"] is not None:
                bpm_v = max(40.0, min(200.0, float(payload["bpm"])))
                self.teleprompter.bpm = bpm_v
                self.accompanist.default_bpm = bpm_v
                self.band.default_bpm = bpm_v
            if "style" in payload and payload["style"] in STYLES:
                self.style_idx = STYLES.index(payload["style"])
                self.accompanist.style = self.style
                self.band.style = self.style
            if "one_man_band" in payload and payload["one_man_band"] is not None:
                self.tp_use_band = bool(payload["one_man_band"])
            if "loop_song" in payload and payload["loop_song"] is not None:
                self.teleprompter.loop_song = bool(payload["loop_song"])
            self.view = "teleprompter"
            self._sync_analyzer_for_view()
            self.last_ai_command = f"load_teleprompter({self.teleprompter.title})"
            return {
                "view": self.view,
                "title": self.teleprompter.title,
                "bars": len(self.teleprompter.slots),
                "bpm": self.teleprompter.bpm,
                "style": self.style,
                "one_man_band": self.tp_use_band,
            }

        if action == "control_teleprompter":
            cmd = str(payload.get("action", "")).lower().strip()
            if cmd == "next":
                self.teleprompter.step_next(now)
            elif cmd == "prev":
                self.teleprompter.step_prev(now)
            elif cmd == "restart":
                self.teleprompter.restart(now)
                self.reset_outputs()
            elif cmd == "jump_to":
                self.teleprompter.jump_to(int(payload.get("bar_index", 0)), now)
            elif cmd in ("jam", "free_jam"):
                self.view = "jam"
                self.reset_outputs()
                self._sync_analyzer_for_view()
            elif cmd in ("teleprompter", "ai_studio"):
                self.view = cmd
                self.reset_outputs()
                self._sync_analyzer_for_view()
            else:
                raise ValueError(f"Unknown control_teleprompter action '{cmd}'.")
            self.last_ai_command = f"control_teleprompter({cmd})"
            return {
                "view": self.view,
                "bar": self.teleprompter.index + 1,
                "total_bars": len(self.teleprompter.slots),
                "current_chord": self.teleprompter.current_slot.label if self.teleprompter.current_slot else None,
            }

        if action == "export_midi":
            out_path = export_midi_file(
                output_path=str(payload["output_path"]),
                bpm=float(payload.get("bpm", 90.0)),
                notes=payload.get("notes"),
                chords=payload.get("chords"),
                bars_per_chord=float(payload.get("bars_per_chord", 1.0)),
                channel=int(payload.get("channel", self.channel + 1)),
            )
            self.refresh_saved_songs()
            self.last_ai_command = f"export_midi({out_path.name})"
            self.set_notice(f"Exported MIDI -> {out_path.name}", now)
            return {"saved_path": str(out_path.resolve())}

        if action == "list_saved_songs":
            songs = self.refresh_saved_songs()
            return {
                "songs_dir": str(self.songs_dir.resolve()),
                "count": len(songs),
                "songs": [{"name": p.stem, "filename": p.name, "path": str(p.resolve())} for p in songs],
            }

        raise ValueError(f"Unknown bridge action '{action}'.")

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
            self.sequencer.stop()
            self.should_quit = True
            return

        if k == " ":
            if self.sequencer.is_playing:
                self.reset_outputs()
                self.set_notice("AI playback stopped", now)
            elif self.view == "ai_studio":
                if self.sequencer.has_last_playback:
                    self.sequencer.replay_last()
                    self.set_notice(f"Replaying -> {self.sequencer.status().title}", now)
                else:
                    self.set_notice("No AI arrangement loaded yet", now)
            return

        if k == "i":
            self.view = "jam" if self.view == "ai_studio" else "ai_studio"
            self.reset_outputs()
            self.analyzer.reset()
            self._sync_analyzer_for_view()
            self.set_notice("AI Studio (MCP Ready)" if self.view == "ai_studio" else f"Free Jam -> {self.mode}", now)
            return

        if k == "t":
            self.view = "jam" if self.view == "teleprompter" else "teleprompter"
            self.reset_outputs()
            self.analyzer.reset()
            self._sync_analyzer_for_view()
            if self.view == "teleprompter":
                self.teleprompter.restart(now)
                self.set_notice(f"Teleprompter -> {self.teleprompter.title}", now)
            else:
                self.set_notice(f"Free Jam -> {self.mode}", now)
            return

        # AI Studio shortcuts: only active, meaningful controls (Play/Stop via Space handled above).
        if self.view == "ai_studio":
            if k == "l":
                loop_on = self.sequencer.toggle_loop()
                self.set_notice(f"AI Loop -> {'ON' if loop_on else 'OFF'}", now)
                return
            if k == "s":
                if not self.sequencer.has_last_playback:
                    self.set_notice("No AI arrangement loaded yet to save", now)
                    return
                try:
                    saved_path = self.sequencer.save_last(self.songs_dir)
                    songs = self.refresh_saved_songs()
                    if saved_path in songs:
                        self._saved_idx = songs.index(saved_path)
                    self.set_notice(f"Saved -> {self.songs_dir.name}/{saved_path.name}", now, duration=3.5)
                except Exception as exc:
                    self.set_notice(f"Save error: {exc}", now)
                return
            if k == "n":
                self.browse_saved_song(+1, now)
                return
            if k == "b":
                self.browse_saved_song(-1, now)
                return
            if k == "v":
                self.voice_idx = (self.voice_idx + 1) % len(VOICE_KEYS)
                self.accompanist.base_voice = self.voice
                self.band.base_voice = self.voice
                self.midi.set_voice(self.voice)
                self.sequencer.set_replay_voice(self.voice)
                self.set_notice(f"Voice -> {self.voice}", now)
                return
            if k == "c":
                self.channel = (self.channel + 1) % 16
                self.midi.set_channel(self.channel)
                self.midi.set_voice(self.voice)
                self.set_notice(f"MIDI Channel -> {self.channel + 1}", now)
                return
            if k == "p":
                self._ports = [None] + list_midi_outputs()
                self._port_idx = (self._port_idx + 1) % len(self._ports)
                try:
                    self.midi.set_port(self._ports[self._port_idx])
                    self.midi.set_voice(self.voice)
                    self.set_notice(f"MIDI Port -> {self.midi.port_name}", now)
                except Exception as exc:
                    self.set_notice(f"MIDI Port error: {exc}", now)
                return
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
    parser.add_argument(
        "--ai-studio",
        action="store_true",
        help="Launch directly into AI Studio (MCP Bridge & Sequencer) view.",
    )
    parser.add_argument(
        "--mcp",
        action="store_true",
        help="Run as an MCP server over stdio for AI clients (Antigravity, Claude Desktop, Cursor).",
    )
    parser.add_argument(
        "--bridge-port",
        type=int,
        default=DEFAULT_BRIDGE_PORT,
        help=f"Localhost port for MCP bridge (default: {DEFAULT_BRIDGE_PORT}; 0 disables bridge).",
    )
    parser.add_argument(
        "--songs-dir",
        type=str,
        default=None,
        help="Folder for saved AI MIDI songs (default: ./songs or next to sixthsense.exe).",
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

    if args.mcp:
        from src.mcp_server import run_mcp_stdio

        run_mcp_stdio(
            bridge_port=args.bridge_port,
            midi_port=args.midi_port,
            channel=channel_idx,
            voice=args.voice,
            audio_device=audio_device,
            dry_run=args.dry_run,
        )
        return

    teleprompter, start_view, init_style, init_bpm = _build_initial_teleprompter(args, console)
    if teleprompter is None:
        return
    if args.ai_studio:
        start_view = "ai_studio"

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
                songs_dir=args.songs_dir,
            )
            bridge: LocalBridgeServer | None = None
            if args.bridge_port > 0:
                bridge = LocalBridgeServer(ctrl.dispatch_bridge, port=args.bridge_port)
                bridge.start()

            initial = ChordDetection(None, None, None, 0.0, 0.0, False, init_bpm if start_view == "teleprompter" else None)
            last_det = initial

            def step(chunk, sim_time: float | None = None) -> tuple[ChordDetection, str, bool]:
                nonlocal last_det
                now = time.monotonic() if sim_time is None else sim_time
                key = _poll_keypress()
                key_pressed = bool(key)
                if key:
                    ctrl.handle_key(key, now=now)

                # If AI/MCP is actively listening to the user's guitar, capture pure audio without piano notes.
                active_listen = ctrl.listen_session
                if active_listen is not None:
                    if chunk is not None:
                        raw_det = analyzer.process_chunk(chunk, timestamp=now)
                        finished = active_listen.record(raw_det, now)
                        last_det = raw_det
                    else:
                        raw_det = last_det
                        finished = active_listen.remaining_sec(now) <= 0.0
                        if finished:
                            active_listen.finish_now(now)
                    if finished and ctrl.listen_session is active_listen:
                        ctrl.listen_session = None
                    rem = active_listen.remaining_sec(now)
                    return raw_det, f"AI LISTENING TO GUITAR ({rem:.1f}s remaining)...", key_pressed

                if ctrl.view == "ai_studio":
                    if chunk is not None:
                        raw_det = analyzer.process_chunk(
                            chunk,
                            timestamp=now,
                            active_midi_notes=midi.active_notes,
                        )
                        last_det = raw_det
                    else:
                        raw_det = ChordDetection(None, None, None, 0.0, 0.0, False, None)
                    seq_st = ctrl.sequencer.status()
                    if seq_st.last_error:
                        default_st = f"Playback error: {seq_st.last_error}"
                    elif seq_st.playing:
                        default_st = f"AI Playing: {seq_st.title} (press [Space] to stop)"
                    elif ctrl.sequencer.has_last_playback:
                        default_st = f"Loaded: {seq_st.title} — press [Space] to replay"
                    else:
                        default_st = "AI Studio ready — ask your AI to play a song or progression!"
                    return raw_det, (ctrl.active_notice(now) or default_st), key_pressed

                # If the audio mic temporarily stalled (chunk is None), keep UI & hotkeys responsive without DSP errors.
                if chunk is None:
                    if ctrl.view == "teleprompter":
                        tp_status = ctrl.active_notice(now) or f"Waiting for audio input... ({ctrl.teleprompter.title})"
                        return last_det, tp_status, key_pressed
                    return last_det, (ctrl.active_notice(now) or f"Mode: {ctrl.mode}"), key_pressed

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
                    last_det = chart_det
                    return chart_det, (ctrl.active_notice(now) or status), key_pressed

                mode = ctrl.mode
                if mode in TRADE_MODES and trader.phase == "responding":
                    det = ChordDetection(None, None, None, 0.0, 0.0, False, None)
                    status = trader.update(det, midi, now=now)
                    last_det = det
                    return det, status, key_pressed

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
                last_det = det
                return det, status, key_pressed

            try:
                if args.no_ui:
                    last_log = ""
                    if isinstance(audio, WavAudioStream):
                        sim_t = 0.0
                        for chunk in audio.chunks():
                            sim_t += len(chunk) / audio.sample_rate
                            det, status, _ = step(chunk, sim_time=sim_t if args.fast else None)
                            if ctrl.should_quit:
                                break
                            line = status if ctrl.view == "teleprompter" else f"Chord: {det.chord_name} | {status}"
                            if line != last_log:
                                print(line)
                                last_log = line
                    else:
                        while not ctrl.should_quit:
                            chunk = audio.read_chunk(timeout=0.05)
                            det, status, _ = step(chunk)
                            if ctrl.should_quit:
                                break
                            line = status if ctrl.view == "teleprompter" else f"Chord: {det.chord_name} | {status}"
                            if line != last_log:
                                print(line)
                                last_log = line
                else:
                    def render(det: ChordDetection, status: str):
                        if ctrl.view == "ai_studio":
                            ls = ctrl.listen_session
                            return render_ai_studio(
                                ctrl.sequencer.status(),
                                det,
                                midi.active_notes,
                                audio.device_name,
                                midi.port_name,
                                ctrl.voice,
                                channel=ctrl.channel + 1,
                                has_loaded_track=ctrl.sequencer.has_last_playback,
                                saved_count=len(ctrl._saved_songs),
                                saved_label=ctrl.saved_library_label(),
                                bridge_url=bridge.url if (bridge and bridge.is_running) else None,
                                last_ai_command=ctrl.last_ai_command,
                                listen_remaining=ls.remaining_sec() if ls else 0.0,
                                listen_total=ls.duration_sec if ls else 0.0,
                                status_text=status,
                            )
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
                    ui_refresh_interval = 0.10  # 10 Hz steady refresh eliminates Windows cmd.exe flicker
                    last_ui_t = 0.0
                    last_ui_sig: tuple = ()

                    def maybe_refresh(live_ctx: Live, det: ChordDetection, status: str, force: bool = False) -> None:
                        nonlocal last_ui_t, last_ui_sig
                        now_ui = time.monotonic()
                        sig = (ctrl.view, status, ctrl.last_ai_command, ctrl.sequencer.is_playing)
                        if force or sig != last_ui_sig or (now_ui - last_ui_t) >= ui_refresh_interval:
                            live_ctx.update(render(det, status), refresh=True)
                            last_ui_t = now_ui
                            last_ui_sig = sig

                    with Live(
                        render(initial, init_status),
                        console=console,
                        screen=True,
                        auto_refresh=False,
                    ) as live:
                        if isinstance(audio, WavAudioStream):
                            sim_t = 0.0
                            for chunk in audio.chunks():
                                sim_t += len(chunk) / audio.sample_rate
                                det, status, key_pressed = step(chunk, sim_time=sim_t if args.fast else None)
                                if ctrl.should_quit:
                                    break
                                handle_custom_chart_prompt(live)
                                maybe_refresh(live, det, status, force=key_pressed)
                        else:
                            while not ctrl.should_quit:
                                chunk = audio.read_chunk(timeout=0.05)
                                det, status, key_pressed = step(chunk)
                                if ctrl.should_quit:
                                    break
                                handle_custom_chart_prompt(live)
                                maybe_refresh(live, det, status, force=key_pressed)
            except KeyboardInterrupt:
                pass
            finally:
                ctrl.sequencer.stop()
                if bridge is not None:
                    bridge.stop()


if __name__ == "__main__":
    main()
