"""MCP Server for SixthSense — lets AI models play USB-MIDI keyboards, listen to guitar, and drive Teleprompter."""

from __future__ import annotations

import argparse
import atexit
import json
import threading
import time
from typing import Any
import urllib.error
import urllib.request

from src.accompanist import STYLES
from src.analyzer import AudioAnalyzer
from src.audio_in import LiveAudioStream, list_audio_inputs
from src.bridge import DEFAULT_BRIDGE_HOST, DEFAULT_BRIDGE_PORT, GuitarListenSession
from src.midi_out import VOICES, MidiOutput, list_midi_outputs, midi_to_note_name, parse_midi_channel
from src.sequencer import BackgroundSequencer, default_songs_dir, export_midi_file, list_saved_songs
from src.song_sheet import PRESET_SONGS, SongTeleprompter, parse_chart

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:  # pragma: no cover - compatibility fallback for mcp 1.x
    from mcp.server.fastmcp import FastMCP as MCPServer  # type: ignore[no-redef]


_SERVER_INSTRUCTIONS = """
You are connected to SixthSense, a real-time USB-MIDI keyboard performer & guitar accompanist
(supporting Casio Casiotone CT-S100, Roland FP-10, and any USB-MIDI controller).

Workflows you excel at:
1. Play a song or invent a progression:
   - Call `play_progression` for fast voice-led chord grooves (8 styles: sustained, ballad,
     arpeggio, bass, reggae_skank, blues_shuffle, alberti, coldplay_pulse) or `one_man_band=True`
     (Ch 1 Keys + Ch 2 Acoustic Bass + Ch 10 Drums). Set `loop=True` so the user can jam over it!
   - Call `play_arrangement` for melodies, original two-handed piano pieces, or multi-channel tracks.
     TIP for long/full songs (hundreds or thousands of notes):
       * Use compact note arrays `["E4", 0.0, 0.5, 82]` (or `["E4", 0.0, 0.5, 82, 1]`) instead of verbose dicts (3-4x fewer tokens!).
       * Use `sections` + `order` to define repeating verses/choruses ONCE without repeating notes!
       * Use `append=True` to stitch extra sections seamlessly into the running song with zero pause (and `[Space]` replays the full stitched song!).
       * Or write a `.mid` file and call `play_midi_file(path)` for unlimited multi-thousand-note songs in a single call!
     Channel 10 GM Drums: 36=Kick, 38=Snare, 42=Closed Hat, 46=Open Hat, 49=Crash.
2. Listen to the user's guitar and back them up:
   - Call `listen_to_guitar(seconds=6..10)` to hear their chords, riff notes, BPM, and energy.
   - Then immediately call `play_progression(..., loop=True)` or `play_arrangement(...)` to jam
     with them, OR call `load_teleprompter_song(...)` to push their progression into the live
     zero-latency Song-Sheet Teleprompter!
3. Multi-round AI Call-and-Response (Trade Riffs):
   - Alternate `listen_to_guitar(seconds=5)` and `play_arrangement(..., wait=True)` so your musical
     reply finishes cleanly before listening for their next lick.
4. Hardware tips:
   - On Casio CT-S100, Channel 4 with voice='keep' uses the tone selected on the keyboard's panel.
   - Always call `stop_playback` if the user asks to stop or silence stuck notes.
""".strip()


class SixthSenseBackend:
    """Routes tool calls to a running SixthSense UI bridge when available, else runs standalone."""

    def __init__(
        self,
        bridge_host: str = DEFAULT_BRIDGE_HOST,
        bridge_port: int = DEFAULT_BRIDGE_PORT,
        midi_port: str | None = None,
        channel: int = 0,
        voice: str = "piano",
        audio_device: int | str | None = None,
        dry_run: bool = False,
        allow_bridge: bool = True,
    ) -> None:
        self.bridge_url = f"http://{bridge_host}:{bridge_port}"
        self.allow_bridge = allow_bridge and bridge_port > 0
        self._init_midi_port = midi_port
        self._init_channel = max(0, min(15, int(channel)))
        self._init_voice = voice if voice in VOICES else "piano"
        self._audio_device = audio_device
        self._dry_run = dry_run

        self._lock = threading.RLock()
        self._midi: MidiOutput | None = None
        self._seq: BackgroundSequencer | None = None
        self._style: str = "ballad"
        self._voice: str = self._init_voice
        self._gate: float = 0.004
        self._one_man_band: bool = False
        self._teleprompter: SongTeleprompter | None = None

    def _bridge_alive(self) -> bool:
        if not self.allow_bridge:
            return False
        try:
            with urllib.request.urlopen(f"{self.bridge_url}/health", timeout=0.25) as resp:
                if resp.status == 200:
                    data = json.loads(resp.read().decode("utf-8"))
                    return bool(data.get("ok"))
        except Exception:
            return False
        return False

    def _call_bridge(self, method: str, path: str, payload: dict[str, Any] | None = None, timeout: float = 15.0) -> dict[str, Any]:
        url = f"{self.bridge_url}/{path.lstrip('/')}"
        if method == "GET":
            req = urllib.request.Request(url, method="GET")
        else:
            raw = json.dumps(payload or {}).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=raw,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                parsed = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            try:
                err_msg = json.loads(err_body).get("error", err_body)
            except Exception:
                err_msg = err_body
            raise RuntimeError(f"SixthSense bridge error: {err_msg}") from exc

        if not parsed.get("ok"):
            raise RuntimeError(parsed.get("error", "Unknown SixthSense bridge error"))
        data = dict(parsed.get("data", {}))
        data.setdefault("backend_mode", "attached_ui")
        return data

    def _ensure_standalone(self) -> tuple[MidiOutput, BackgroundSequencer]:
        with self._lock:
            if self._midi is None:
                try:
                    self._midi = MidiOutput(
                        port_name=self._init_midi_port,
                        channel=self._init_channel,
                        dry_run=self._dry_run,
                    )
                except RuntimeError:
                    # Graceful dry-run fallback if no USB-MIDI keyboard is plugged in yet.
                    self._midi = MidiOutput(port_name=None, channel=self._init_channel, dry_run=True)
                self._midi.set_voice(self._voice)
                self._seq = BackgroundSequencer(self._midi)
            assert self._seq is not None
            return self._midi, self._seq

    def _release_standalone_if_attached(self) -> None:
        """If the user just opened sixthsense.exe, close standalone MIDI cleanly to avoid port conflicts."""
        with self._lock:
            if self._seq is not None:
                self._seq.stop()
                self._seq = None
            if self._midi is not None:
                self._midi.close()
                self._midi = None

    def close(self) -> None:
        self._release_standalone_if_attached()

    def dispatch(self, action: str, payload: dict[str, Any] | None = None, timeout: float = 15.0) -> dict[str, Any]:
        """Execute an action via the running SixthSense UI bridge if present, else standalone."""
        body = payload or {}
        if self._bridge_alive():
            self._release_standalone_if_attached()
            method = "GET" if action == "status" else "POST"
            return self._call_bridge(method, action, body, timeout=timeout)
        return self._dispatch_standalone(action, body)

    def _dispatch_standalone(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        midi, seq = self._ensure_standalone()

        if action == "status":
            st = seq.status()
            return {
                "backend_mode": "standalone",
                "view": "standalone_mcp",
                "style": self._style,
                "voice": self._voice,
                "midi_port": midi.port_name,
                "channel": midi.channel + 1,
                "gate": self._gate,
                "active_notes": [midi_to_note_name(n) for n in sorted(midi.active_notes)],
                "midi_outputs": list_midi_outputs(),
                "audio_inputs": [{"index": d.index, "name": d.name} for d in list_audio_inputs()],
                "sequencer": {
                    "playing": st.playing,
                    "kind": st.kind,
                    "title": st.title,
                    "bpm": st.bpm,
                    "loop": st.loop,
                    "current_beat": st.current_beat,
                    "total_beats": st.total_beats,
                    "elapsed_sec": st.elapsed_sec,
                    "total_sec": st.total_sec,
                    "progress": st.progress,
                    "current_chord": st.current_chord,
                    "last_error": st.last_error,
                },
            }

        if action == "configure":
            if "midi_port" in payload:
                port_req = payload["midi_port"]
                midi.set_port(None if port_req in (None, "", "dry_run") else str(port_req))
            if "channel" in payload and payload["channel"] is not None:
                midi.set_channel(parse_midi_channel(payload["channel"], one_based=True))
            if "voice" in payload and payload["voice"] in VOICES:
                self._voice = str(payload["voice"])
                midi.set_voice(self._voice)
            if "style" in payload and payload["style"] in STYLES:
                self._style = str(payload["style"])
            if "one_man_band" in payload and payload["one_man_band"] is not None:
                self._one_man_band = bool(payload["one_man_band"])
            if "gate" in payload and payload["gate"] is not None:
                self._gate = max(0.001, float(payload["gate"]))
            return self._dispatch_standalone("status", {})

        if action == "play_chord":
            res = seq.play_chord(
                chord=str(payload["chord"]),
                duration_beats=float(payload.get("duration_beats", 4.0)),
                bpm=float(payload.get("bpm", 90.0)),
                voice=payload.get("voice"),
                velocity=int(payload.get("velocity", 80)),
                sustain=bool(payload.get("sustain", True)),
                blocking=bool(payload.get("wait", False)),
            )
            res["backend_mode"] = "standalone"
            return res

        if action == "play_progression":
            res = seq.play_progression(
                chords=str(payload["chords"]),
                bpm=float(payload.get("bpm", 90.0)),
                style=str(payload.get("style", self._style)),
                bars_per_chord=float(payload.get("bars_per_chord", 1.0)),
                one_man_band=bool(payload.get("one_man_band", self._one_man_band)),
                voice=payload.get("voice"),
                loop=bool(payload.get("loop", False)),
                title=payload.get("title"),
                wait=bool(payload.get("wait", False)),
            )
            res["backend_mode"] = "standalone"
            return res

        if action == "play_arrangement":
            res = seq.play_arrangement(
                notes=payload.get("notes"),
                bpm=float(payload.get("bpm", 100.0)),
                title=str(payload.get("title", "AI Composition")),
                loop=bool(payload.get("loop", False)),
                voice=payload.get("voice"),
                channel_voices=payload.get("channel_voices"),
                sustain_events=payload.get("sustain_events"),
                sections=payload.get("sections"),
                order=payload.get("order"),
                append=bool(payload.get("append", False)),
                wait=bool(payload.get("wait", False)),
            )
            res["backend_mode"] = "standalone"
            return res

        if action == "play_midi_file":
            res = seq.play_midi_file(
                path=str(payload["path"]),
                title=payload.get("title"),
                tempo_scale=float(payload.get("tempo_scale", 1.0)),
                loop=bool(payload.get("loop", False)),
                wait=bool(payload.get("wait", False)),
            )
            res["backend_mode"] = "standalone"
            return res

        if action == "stop":
            seq.stop()
            return {"stopped": True, "backend_mode": "standalone"}

        if action == "listen_to_guitar":
            seconds = max(1.0, min(30.0, float(payload.get("seconds", 6.0))))
            gate = float(payload["gate"]) if payload.get("gate") is not None else self._gate
            seq.stop()
            with LiveAudioStream(device=self._audio_device, sample_rate=None, block_size=1024) as audio:
                analyzer = AudioAnalyzer(
                    sample_rate=audio.sample_rate,
                    noise_floor=gate,
                    feedback_guard=False,
                    include_sevenths=True,
                    tracking_mode="continuous",
                )
                sess = GuitarListenSession(duration_sec=seconds, start_time=time.monotonic())
                deadline = time.monotonic() + seconds + 1.5
                while time.monotonic() < deadline:
                    chunk = audio.read_chunk(timeout=0.1)
                    now = time.monotonic()
                    if chunk is None:
                        if sess.remaining_sec(now) <= 0.0:
                            break
                        continue
                    det = analyzer.process_chunk(chunk, timestamp=now)
                    if sess.record(det, now):
                        break
            res = sess.finish_now()
            res["backend_mode"] = "standalone"
            return res

        if action == "load_teleprompter":
            preset_key = payload.get("preset")
            if preset_key and preset_key in PRESET_SONGS:
                p = PRESET_SONGS[str(preset_key)]
                slots = parse_chart(p.chart)
                title = f"{p.title} — {p.artist}"
                bpm = float(payload.get("bpm") or p.bpm)
            else:
                slots = parse_chart(str(payload.get("chart", "")))
                title = str(payload.get("title", "AI Song Chart"))
                bpm = float(payload.get("bpm") or 84.0)
            if not slots:
                raise ValueError("No valid chords found in chart.")
            self._teleprompter = SongTeleprompter(
                slots=slots,
                title=title,
                bpm=bpm,
                loop_song=bool(payload.get("loop_song", True)),
            )
            return {
                "backend_mode": "standalone",
                "title": title,
                "bars": len(slots),
                "bpm": bpm,
                "note": "Loaded in standalone MCP memory. Launch sixthsense.exe to see the live visual Teleprompter, or call play_progression() to play it now.",
            }

        if action == "control_teleprompter":
            if self._teleprompter is None:
                return {
                    "backend_mode": "standalone",
                    "note": "No Teleprompter chart loaded yet. Call load_teleprompter_song first (or launch sixthsense.exe for the live UI).",
                }
            cmd = str(payload.get("action", "")).lower().strip()
            now = time.monotonic()
            if cmd == "next":
                self._teleprompter.step_next(now)
            elif cmd == "prev":
                self._teleprompter.step_prev(now)
            elif cmd == "restart":
                self._teleprompter.restart(now)
            elif cmd == "jump_to":
                self._teleprompter.jump_to(int(payload.get("bar_index", 0)), now)
            return {
                "backend_mode": "standalone",
                "bar": self._teleprompter.index + 1,
                "total_bars": len(self._teleprompter.slots),
                "current_chord": self._teleprompter.current_slot.label if self._teleprompter.current_slot else None,
            }

        if action == "export_midi":
            out_path = export_midi_file(
                output_path=str(payload["output_path"]),
                bpm=float(payload.get("bpm", 90.0)),
                notes=payload.get("notes"),
                chords=payload.get("chords"),
                bars_per_chord=float(payload.get("bars_per_chord", 1.0)),
                channel=int(payload.get("channel", midi.channel + 1)),
            )
            return {"saved_path": str(out_path.resolve()), "backend_mode": "standalone"}

        if action == "list_saved_songs":
            folder = default_songs_dir()
            songs = list_saved_songs(folder)
            return {
                "backend_mode": "standalone",
                "songs_dir": str(folder.resolve()),
                "count": len(songs),
                "songs": [{"name": p.stem, "filename": p.name, "path": str(p.resolve())} for p in songs],
            }

        raise ValueError(f"Unknown action '{action}'.")


def create_mcp_server(backend: SixthSenseBackend | None = None) -> MCPServer:
    """Create and configure the SixthSense MCPServer with all 10 musical tools."""
    be = backend or SixthSenseBackend()
    atexit.register(be.close)

    server = MCPServer(
        name="SixthSense",
        instructions=_SERVER_INSTRUCTIONS,
    )

    @server.tool()
    def get_status() -> dict[str, Any]:
        """Inspect connected USB-MIDI ports, audio mics, active view, settings, Teleprompter position, and playback state."""
        return be.dispatch("status")

    @server.tool()
    def configure_rig(
        midi_port: str | None = None,
        channel: int | None = None,
        voice: str | None = None,
        style: str | None = None,
        mode: str | None = None,
        one_man_band: bool | None = None,
        gate: float | None = None,
        feedback_guard: bool | None = None,
        voice_leading: bool | None = None,
        humanize: bool | None = None,
        sustain_pedal: bool | None = None,
        dynamic_energy: bool | None = None,
    ) -> dict[str, Any]:
        """Update hardware or musical settings (MIDI port, channel 1-16, voice, style, One Man Band, DSP toggles).

        Voices: keep, piano, bright_piano, electric_piano, harpsichord, organ, acoustic_bass, strings, pad.
        Styles: sustained, ballad, arpeggio, bass, reggae_skank, blues_shuffle, alberti, coldplay_pulse.
        """
        payload = {
            k: v
            for k, v in {
                "midi_port": midi_port,
                "channel": channel,
                "voice": voice,
                "style": style,
                "mode": mode,
                "one_man_band": one_man_band,
                "gate": gate,
                "feedback_guard": feedback_guard,
                "voice_leading": voice_leading,
                "humanize": humanize,
                "sustain_pedal": sustain_pedal,
                "dynamic_energy": dynamic_energy,
            }.items()
            if v is not None
        }
        return be.dispatch("configure", payload)

    @server.tool()
    def play_chord(
        chord: str,
        duration_beats: float = 4.0,
        bpm: float = 90.0,
        voice: str | None = None,
        velocity: int = 80,
        sustain: bool = True,
        wait: bool = False,
    ) -> dict[str, Any]:
        """Play a single voiced chord (e.g. 'C', 'Am', 'F#m', 'Bb', 'E7') with smooth roll and sustain."""
        timeout = (duration_beats * 60.0 / max(40.0, bpm)) + 5.0 if wait else 10.0
        return be.dispatch(
            "play_chord",
            {
                "chord": chord,
                "duration_beats": duration_beats,
                "bpm": bpm,
                "voice": voice,
                "velocity": velocity,
                "sustain": sustain,
                "wait": wait,
            },
            timeout=timeout,
        )

    @server.tool()
    def play_progression(
        chords: str,
        bpm: float = 90.0,
        style: str = "ballad",
        bars_per_chord: float = 1.0,
        one_man_band: bool = False,
        voice: str | None = None,
        loop: bool = False,
        title: str | None = None,
        wait: bool = False,
    ) -> dict[str, Any]:
        """Play a chord progression (e.g. 'C G Am F | C G F C') using SixthSense's voice-led piano or full One Man Band.

        Set loop=True for a continuous backing track the user can jam guitar over.
        Set wait=True (with loop=False) to block until finished (great for multi-round call-and-response!).
        """
        slots = parse_chart(chords)
        est_sec = (len(slots) * bars_per_chord * 4.0 * 60.0 / max(40.0, bpm)) + 5.0
        timeout = max(15.0, est_sec) if (wait and not loop) else 15.0
        return be.dispatch(
            "play_progression",
            {
                "chords": chords,
                "bpm": bpm,
                "style": style,
                "bars_per_chord": bars_per_chord,
                "one_man_band": one_man_band,
                "voice": voice,
                "loop": loop,
                "title": title,
                "wait": wait,
            },
            timeout=timeout,
        )

    @server.tool()
    def play_arrangement(
        notes: list[Any] | None = None,
        bpm: float = 100.0,
        title: str = "AI Composition",
        loop: bool = False,
        voice: str | None = None,
        channel_voices: dict[str, str | int] | None = None,
        sustain_events: list[dict[str, Any]] | None = None,
        sections: dict[str, Any] | None = None,
        order: list[str] | None = None,
        append: bool = False,
        wait: bool = False,
    ) -> dict[str, Any]:
        """Play a polyphonic multi-track arrangement (melody + left hand + optional Ch 2 bass + Ch 10 drums).

        Each entry in `notes` (or inside `sections`) accepts EITHER:
          - Compact array (recommended for long songs!): ['C4', start_beat, duration_beats, velocity?, channel?]
          - Dict: {'note': 'C4', 'start_beat': 0.0, 'duration_beats': 1.0, 'velocity': 80, 'channel': 1}
        Optional `sections` + `order`: define repeating parts once, e.g.
          sections={'verse': {'beats': 16, 'notes': [...]}, 'chorus': [...]}, order=['verse', 'chorus', 'verse', 'chorus'].
        Optional `append=True`: seamlessly stitches this chunk onto the end of the currently loaded/playing arrangement
          with zero gap—and [Space] replays the entire stitched song!
        Optional `sustain_events`: [{'beat': 0.0, 'down': True}, {'beat': 4.0, 'down': False}].
        Set wait=True (with loop=False) to wait until playback completes before your next tool call.
        """
        timeout = 180.0 if (wait and not loop) else 20.0
        return be.dispatch(
            "play_arrangement",
            {
                "notes": notes,
                "bpm": bpm,
                "title": title,
                "loop": loop,
                "voice": voice,
                "channel_voices": channel_voices,
                "sustain_events": sustain_events,
                "sections": sections,
                "order": order,
                "append": append,
                "wait": wait,
            },
            timeout=timeout,
        )

    @server.tool()
    def play_midi_file(
        path: str,
        title: str | None = None,
        tempo_scale: float = 1.0,
        loop: bool = False,
        wait: bool = False,
    ) -> dict[str, Any]:
        """Play a full standard .mid file (unlimited notes / full 3-5 minute songs) directly on USB-MIDI.

        Use `tempo_scale` (e.g. 0.75 for slower practice, 1.0 normal) and `loop=True` to repeat.
        Pressing [Space] in AI Studio replays the entire MIDI file!
        """
        timeout = 300.0 if (wait and not loop) else 20.0
        return be.dispatch(
            "play_midi_file",
            {
                "path": path,
                "title": title,
                "tempo_scale": tempo_scale,
                "loop": loop,
                "wait": wait,
            },
            timeout=timeout,
        )

    @server.tool()
    def stop_playback() -> dict[str, Any]:
        """Immediately stop any running AI song/loop and silence all MIDI channels (All Notes Off CC 123)."""
        return be.dispatch("stop")

    @server.tool()
    def listen_to_guitar(seconds: float = 6.0, gate: float | None = None) -> dict[str, Any]:
        """Listen to the user's guitar mic for N seconds (1-30s) and return detected chords, riff notes, BPM, key hint, and loudness."""
        dur = max(1.0, min(30.0, float(seconds)))
        return be.dispatch("listen_to_guitar", {"seconds": dur, "gate": gate}, timeout=dur + 8.0)

    @server.tool()
    def load_teleprompter_song(
        chart: str = "",
        title: str = "AI Song Chart",
        preset: str | None = None,
        bpm: float | None = None,
        style: str | None = None,
        one_man_band: bool | None = None,
        loop_song: bool = True,
    ) -> dict[str, Any]:
        """Load a chord chart (or preset: let_it_be, knockin, zombie, wagon_wheel, rising_sun, blues_e) into Song-Sheet Teleprompter and switch UI view."""
        return be.dispatch(
            "load_teleprompter",
            {
                "chart": chart,
                "title": title,
                "preset": preset,
                "bpm": bpm,
                "style": style,
                "one_man_band": one_man_band,
                "loop_song": loop_song,
            },
        )

    @server.tool()
    def control_teleprompter(action: str, bar_index: int = 0) -> dict[str, Any]:
        """Control the Song-Sheet Teleprompter or switch UI views.

        action: 'next', 'prev', 'restart', 'jump_to' (uses 0-based bar_index), 'free_jam', 'teleprompter', or 'ai_studio'.
        """
        return be.dispatch("control_teleprompter", {"action": action, "bar_index": bar_index})

    @server.tool()
    def export_midi(
        output_path: str,
        bpm: float = 90.0,
        notes: list[dict[str, Any]] | None = None,
        chords: str | None = None,
        bars_per_chord: float = 1.0,
        channel: int = 1,
    ) -> dict[str, Any]:
        """Save an AI-composed arrangement (`notes`) or chord progression (`chords`) as a standard .mid file."""
        return be.dispatch(
            "export_midi",
            {
                "output_path": output_path,
                "bpm": bpm,
                "notes": notes,
                "chords": chords,
                "bars_per_chord": bars_per_chord,
                "channel": channel,
            },
        )

    @server.tool()
    def list_saved_songs() -> dict[str, Any]:
        """List all saved .mid songs in the user's local songs/ library so you can inspect or replay them with play_midi_file."""
        return be.dispatch("list_saved_songs")

    return server


def run_mcp_stdio(
    bridge_port: int = DEFAULT_BRIDGE_PORT,
    midi_port: str | None = None,
    channel: int = 0,
    voice: str = "piano",
    audio_device: int | str | None = None,
    dry_run: bool = False,
) -> None:
    """Launch the SixthSense MCP server over stdio."""
    backend = SixthSenseBackend(
        bridge_port=bridge_port,
        midi_port=midi_port,
        channel=channel,
        voice=voice,
        audio_device=audio_device,
        dry_run=dry_run,
    )
    server = create_mcp_server(backend)
    try:
        server.run(transport="stdio")
    finally:
        backend.close()


def _parse_mcp_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="sixthsense-mcp",
        description="SixthSense MCP Server (stdio) — connect AI models to your USB-MIDI keyboard and guitar.",
    )
    parser.add_argument("--bridge-port", type=int, default=DEFAULT_BRIDGE_PORT, help="Localhost UI bridge port (default: 8765; 0 = standalone only).")
    parser.add_argument("--midi-port", type=str, default=None, help="Fallback MIDI port name for standalone mode.")
    parser.add_argument("--channel", type=int, default=1, help="Fallback MIDI channel 1-16 for standalone mode.")
    parser.add_argument("--voice", choices=tuple(VOICES.keys()), default="piano", help="Fallback voice for standalone mode.")
    parser.add_argument("--audio-device", type=str, default=None, help="Fallback audio device index/name for standalone mode.")
    parser.add_argument("--dry-run", action="store_true", help="Force dry-run MIDI in standalone mode.")
    return parser.parse_args()


def main() -> None:
    args = _parse_mcp_args()
    audio_dev: int | str | None = args.audio_device
    if audio_dev is not None and audio_dev.isdigit():
        audio_dev = int(audio_dev)
    run_mcp_stdio(
        bridge_port=args.bridge_port,
        midi_port=args.midi_port,
        channel=max(0, min(15, args.channel - 1)),
        voice=args.voice,
        audio_device=audio_dev,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    main()
