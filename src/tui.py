"""Interactive mouse-clickable Terminal Studio UI for SixthSense using Textual."""

from __future__ import annotations

import time
from typing import Any

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal
from textual.widgets import Button, Footer, Header, Static

from src.accompanist import STYLES, Accompanist
from src.analyzer import TRACKING_MODES, AudioAnalyzer, ChordDetection
from src.audio_in import LiveAudioStream
from src.midi_out import NOTE_NAMES, VOICES, MidiOutput, find_casio_port, list_midi_outputs, midi_to_note_name
from src.riff_trader import TRADE_MODES, ChordLooper, RiffTrader

ALL_MODES = (*TRACKING_MODES, *TRADE_MODES, "teach_loop")
VOICE_KEYS = tuple(VOICES.keys())
GATE_PRESETS: tuple[tuple[str, float], ...] = (
    ("Very Sensitive", 0.002),
    ("Sensitive", 0.004),
    ("Balanced", 0.008),
    ("Strict", 0.014),
    ("Loud Room", 0.020),
)

_MODE_LABELS: dict[str, str] = {
    "strum_lock": "Strum-Lock",
    "individual": "Individual",
    "continuous": "Continuous",
    "trade_mirror": "Trade: Mirror",
    "trade_harmony": "Trade: +3rd",
    "trade_answer": "Trade: Answer",
    "teach_loop": "Teach & Solo",
}

_BAR_BLOCKS = " ▁▂▃▄▅▆▇█"


def _meter(value: float, width: int = 20) -> str:
    clamped = max(0.0, min(1.0, value))
    filled = int(round(clamped * width))
    return "█" * filled + "░" * (width - filled)


def _chroma_chart(chroma: tuple[float, ...]) -> str:
    bars = []
    labels = []
    for i, name in enumerate(NOTE_NAMES):
        val = chroma[i] if i < len(chroma) else 0.0
        idx = int(round(max(0.0, min(1.0, val)) * (len(_BAR_BLOCKS) - 1)))
        bars.append(f" {_BAR_BLOCKS[idx]} ")
        labels.append(f"{name:<3}")
    return f"{''.join(bars)}\n{''.join(labels)}"


class SixthSenseTUI(App[None]):
    """Mouse-clickable and keyboard-driven PowerShell Studio UI for SixthSense."""

    TITLE = "SixthSense Studio"
    SUB_TITLE = "Live Guitar -> Piano (Click any button to cycle)"

    CSS = """
    Screen {
        background: #0d1117;
        color: #e6edf3;
    }

    #main-wrap {
        padding: 1 2;
        height: auto;
    }

    .group-box {
        background: #12171e;
        border: solid #30363d;
        padding: 0 1;
        margin-bottom: 1;
        height: auto;
    }

    .group-title {
        color: #58a6ff;
        text-style: bold;
        margin-bottom: 0;
    }

    .btn-row {
        height: auto;
        margin-top: 0;
        margin-bottom: 0;
    }

    .cycle-btn {
        margin: 0 1 0 0;
        min-width: 18;
        height: 3;
    }

    #action-row {
        align: center middle;
        height: auto;
        margin: 0 0 1 0;
    }

    #btn-toggle {
        min-width: 24;
        margin-right: 1;
    }

    #btn-lock-loop {
        margin-right: 1;
    }

    #session-banner {
        background: #2b2310;
        border: solid #d29922;
        color: #f2cc60;
        padding: 0 2;
        margin-bottom: 1;
        text-style: bold;
        height: auto;
    }

    #readouts {
        height: auto;
        margin-bottom: 1;
    }

    .readout-card {
        width: 1fr;
        background: #161b22;
        border: solid #30363d;
        padding: 1 2;
        margin-right: 1;
        height: auto;
    }

    #tempo-card {
        margin-right: 0;
    }

    #chord-value {
        color: #39d0d8;
        text-style: bold;
    }

    #bpm-value {
        color: #d2a8ff;
        text-style: bold;
    }

    #notes-value {
        color: #3fb950;
        text-style: bold;
    }

    #chroma-card {
        background: #161b22;
        border: solid #30363d;
        padding: 1 2;
        height: auto;
    }

    #chroma-view {
        color: #39d0d8;
    }
    """

    BINDINGS = [
        Binding("space", "toggle_listen", "Start/Stop"),
        Binding("m", "cycle_mode", "Mode"),
        Binding("s", "cycle_style", "Style"),
        Binding("v", "cycle_voice", "Voice"),
        Binding("c", "cycle_channel", "Channel"),
        Binding("p", "cycle_midi_port", "MIDI Port"),
        Binding("g", "cycle_gate", "Gate"),
        Binding("f", "toggle_feedback", "Feedback"),
        Binding("l", "toggle_voice_leading", "VoiceLead"),
        Binding("7", "toggle_sevenths", "7ths"),
        Binding("k", "lock_loop", "Lock Loop"),
        Binding("r", "reset_session", "Reset"),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(
        self,
        audio_device: int | str | None = None,
        midi_port: str | None = None,
        channel: int = 0,
        style: str = "ballad",
        mode: str = "strum_lock",
        voice: str = "piano",
        gate: float = 0.004,
        feedback_guard: bool = False,
        include_sevenths: bool = False,
        voice_leading: bool = True,
        dry_run: bool = False,
    ) -> None:
        super().__init__()
        self.audio_device = audio_device
        self.dry_run = dry_run

        self._midi_ports: list[str | None] = [None] + list_midi_outputs()
        if dry_run:
            self._port_idx = 0
        else:
            chosen = midi_port or find_casio_port(self._midi_ports[1:])
            if chosen in self._midi_ports:
                self._port_idx = self._midi_ports.index(chosen)
            elif len(self._midi_ports) > 1:
                self._port_idx = 1
            else:
                self._port_idx = 0

        self._channel = max(0, min(15, channel))
        self._mode_idx = ALL_MODES.index(mode) if mode in ALL_MODES else 0
        self._style_idx = STYLES.index(style) if style in STYLES else 1
        self._voice_idx = VOICE_KEYS.index(voice) if voice in VOICE_KEYS else 1

        # Pick nearest gate preset to CLI value.
        self._gate_idx = min(
            range(len(GATE_PRESETS)),
            key=lambda i: abs(GATE_PRESETS[i][1] - gate),
        )
        self._feedback_guard = feedback_guard
        self._include_sevenths = include_sevenths
        self._voice_leading = voice_leading

        self._running = False
        self._midi: MidiOutput | None = None
        self._audio: LiveAudioStream | None = None
        self._analyzer: AudioAnalyzer | None = None
        self._accompanist = Accompanist(style=STYLES[self._style_idx], voice_leading=self._voice_leading)
        self._trader = RiffTrader(mode="trade_mirror")
        self._looper = ChordLooper(loop_bars=4, beats_per_bar=4)
        self._timer: Any = None

    @property
    def current_mode(self) -> str:
        return ALL_MODES[self._mode_idx]

    @property
    def current_style(self) -> str:
        return STYLES[self._style_idx]

    @property
    def current_voice(self) -> str:
        return VOICE_KEYS[self._voice_idx]

    @property
    def current_port(self) -> str | None:
        return self._midi_ports[self._port_idx]

    @property
    def current_gate(self) -> tuple[str, float]:
        return GATE_PRESETS[self._gate_idx]

    def compose(self) -> ComposeResult:
        yield Header()
        with Container(id="main-wrap"):
            with Container(classes="group-box"):
                yield Static("Hardware & Connection", classes="group-title")
                with Horizontal(classes="btn-row"):
                    yield Button(self._port_btn_label(), id="btn-port", classes="cycle-btn")
                    yield Button(f"Channel: {self._channel + 1}", id="btn-channel", classes="cycle-btn")

            with Container(classes="group-box"):
                yield Static("Musical Controls", classes="group-title")
                with Horizontal(classes="btn-row"):
                    yield Button(self._mode_btn_label(), id="btn-mode", classes="cycle-btn")
                    yield Button(f"Style: {self.current_style}", id="btn-style", classes="cycle-btn")
                    yield Button(f"Voice: {self.current_voice}", id="btn-voice", classes="cycle-btn")
                    yield Button(self._chords_btn_label(), id="btn-chords", classes="cycle-btn")

            with Container(classes="group-box"):
                yield Static("Tracking & Audio Tuning", classes="group-title")
                with Horizontal(classes="btn-row"):
                    yield Button(self._gate_btn_label(), id="btn-gate", classes="cycle-btn")
                    yield Button(self._vl_btn_label(), id="btn-vl", classes="cycle-btn")
                    yield Button(self._fg_btn_label(), id="btn-fg", classes="cycle-btn")

            with Horizontal(id="action-row"):
                yield Button("▶ Start Listening", id="btn-toggle", variant="primary")
                yield Button("Lock Loop", id="btn-lock-loop", variant="warning")
                yield Button("Panic / Reset", id="btn-reset", variant="default")

            yield Static("Ready. Click Start Listening (or press Space).", id="session-banner")

            with Horizontal(id="readouts"):
                with Container(classes="readout-card"):
                    yield Static("DETECTED CHORD / NOTE", classes="group-title")
                    yield Static("---", id="chord-value")
                    yield Static(f"Confidence:   0%  {_meter(0.0, 18)}", id="conf-meter")
                with Container(id="tempo-card", classes="readout-card"):
                    yield Static("TEMPO & INPUT", classes="group-title")
                    yield Static("--- BPM", id="bpm-value")
                    yield Static(f"Input Level:      {_meter(0.0, 18)}", id="level-meter")
                    yield Static("Piano Notes: (silent)", id="notes-value")

            with Container(id="chroma-card"):
                yield Static("HEARD NOTES (12-NOTE PITCH SPECTRUM)", classes="group-title")
                yield Static(_chroma_chart((0.0,) * 12), id="chroma-view")
        yield Footer()

    def _port_btn_label(self) -> str:
        port = self.current_port
        short = "Dry Run" if port is None else (port[:18] + "…" if len(port) > 19 else port)
        return f"MIDI: {short}"

    def _mode_btn_label(self) -> str:
        return f"Mode: {_MODE_LABELS[self.current_mode]}"

    def _chords_btn_label(self) -> str:
        return f"Chords: {'+7ths' if self._include_sevenths else 'Basic'}"

    def _gate_btn_label(self) -> str:
        name, val = self.current_gate
        return f"Gate: {name} ({val:.3f})"

    def _vl_btn_label(self) -> str:
        return f"VoiceLead: {'ON' if self._voice_leading else 'OFF'}"

    def _fg_btn_label(self) -> str:
        return f"Feedback: {'ON' if self._feedback_guard else 'OFF'}"

    def on_mount(self) -> None:
        self._sync_lock_button()
        self._timer = self.set_interval(1.0 / 35.0, self._poll_audio)

    def on_unmount(self) -> None:
        self._stop_engine()

    def _sync_lock_button(self) -> None:
        lock_btn = self.query_one("#btn-lock-loop", Button)
        lock_btn.display = self.current_mode == "teach_loop"

    def _start_engine(self) -> None:
        if self._running:
            return
        try:
            port = self.current_port
            self._midi = MidiOutput(port_name=port, channel=self._channel, dry_run=(port is None))
            self._midi.set_voice(self.current_voice)

            self._audio = LiveAudioStream(device=self.audio_device, sample_rate=None, block_size=1024)
            self._audio.__enter__()

            analyzer_mode = self.current_mode if self.current_mode in TRACKING_MODES else "strum_lock"
            self._analyzer = AudioAnalyzer(
                sample_rate=self._audio.sample_rate,
                noise_floor=self.current_gate[1],
                feedback_guard=self._feedback_guard,
                include_sevenths=self._include_sevenths,
                tracking_mode=analyzer_mode,
            )
            self._accompanist = Accompanist(style=self.current_style, voice_leading=self._voice_leading)
            self._trader = RiffTrader(
                mode=self.current_mode if self.current_mode in TRADE_MODES else "trade_mirror"
            )
            self._looper = ChordLooper(loop_bars=4, beats_per_bar=4)
            self._running = True

            btn = self.query_one("#btn-toggle", Button)
            btn.label = "■ Stop Listening"
            btn.variant = "error"
            self.query_one("#session-banner", Static).update(
                f"Listening ({self._audio.sample_rate} Hz · {self._audio.device_name}) -> {self._midi.port_name} Ch {self._channel + 1}"
            )
        except Exception as exc:
            self._stop_engine()
            self.query_one("#session-banner", Static).update(f"Error starting audio/MIDI: {exc}")

    def _stop_engine(self) -> None:
        self._running = False
        if self._audio is not None:
            self._audio.close()
            self._audio = None
        if self._midi is not None:
            self._midi.close()
            self._midi = None
        self._analyzer = None
        try:
            btn = self.query_one("#btn-toggle", Button)
            btn.label = "▶ Start Listening"
            btn.variant = "primary"
            self.query_one("#chord-value", Static).update("---")
            self.query_one("#notes-value", Static).update("Piano Notes: (silent)")
            self.query_one("#chroma-view", Static).update(_chroma_chart((0.0,) * 12))
            self.query_one("#session-banner", Static).update("Stopped.")
        except Exception:
            pass

    def _poll_audio(self) -> None:
        if not self._running or self._audio is None or self._midi is None or self._analyzer is None:
            return

        # Drain queued chunks without blocking the UI thread.
        latest_det: ChordDetection | None = None
        status_msg = ""
        mode = self.current_mode

        for _ in range(4):
            chunk = self._audio.read_chunk(timeout=0.0)
            if chunk is None:
                break
            now = time.monotonic()
            if mode in TRADE_MODES and self._trader.phase == "responding":
                latest_det = ChordDetection(None, None, None, 0.0, 0.0, False, None)
                status_msg = self._trader.update(latest_det, self._midi, now=now)
                continue

            last_trig = (
                self._trader.last_trigger_time if mode in TRADE_MODES else self._accompanist.last_trigger_time
            )
            latest_det = self._analyzer.process_chunk(
                chunk,
                timestamp=now,
                active_midi_notes=self._midi.active_notes,
                last_piano_trigger_time=last_trig,
            )
            if mode in TRADE_MODES:
                self._trader.mode = mode
                status_msg = self._trader.update(latest_det, self._midi, now=now)
            elif mode == "teach_loop":
                status_msg = self._looper.update(latest_det, self._accompanist, self._midi, now=now)
            else:
                self._accompanist.update(latest_det, self._midi, now=now)
                status_msg = f"Mode: {_MODE_LABELS[mode]} | Style: {self.current_style} | Voice: {self.current_voice}"

        # Even if no audio chunk arrived this tick, advance responder/looper/accompanist timers cleanly.
        if latest_det is None:
            now = time.monotonic()
            if mode in TRADE_MODES and self._trader.phase == "responding":
                empty = ChordDetection(None, None, None, 0.0, 0.0, False, None)
                status_msg = self._trader.update(empty, self._midi, now=now)
                self.query_one("#session-banner", Static).update(status_msg)
            return

        if mode in TRADE_MODES:
            chord_str = midi_to_note_name(latest_det.detected_midi) if latest_det.detected_midi is not None else "---"
        else:
            chord_str = latest_det.chord_name or "---"
        if latest_det.strum_detected:
            chord_str += "   * STRUM *"

        conf_pct = int(round(latest_det.confidence * 100))
        bpm_str = f"{latest_det.bpm:.1f} BPM" if latest_det.bpm else "--- BPM"
        level_norm = min(1.0, latest_det.rms / 0.14)
        active = self._midi.active_notes
        notes_str = ", ".join(midi_to_note_name(n) for n in sorted(active)) if active else "(silent)"

        self.query_one("#chord-value", Static).update(chord_str)
        self.query_one("#conf-meter", Static).update(
            f"Confidence: {conf_pct:3d}%  {_meter(latest_det.confidence, 18)}"
        )
        self.query_one("#bpm-value", Static).update(bpm_str)
        self.query_one("#level-meter", Static).update(f"Input Level:      {_meter(level_norm, 18)}")
        self.query_one("#notes-value", Static).update(f"Piano Notes: {notes_str}")
        self.query_one("#chroma-view", Static).update(_chroma_chart(latest_det.chroma))
        if status_msg:
            self.query_one("#session-banner", Static).update(status_msg)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id
        if bid == "btn-toggle":
            self.action_toggle_listen()
        elif bid == "btn-port":
            self.action_cycle_midi_port()
        elif bid == "btn-channel":
            self.action_cycle_channel()
        elif bid == "btn-mode":
            self.action_cycle_mode()
        elif bid == "btn-style":
            self.action_cycle_style()
        elif bid == "btn-voice":
            self.action_cycle_voice()
        elif bid == "btn-chords":
            self.action_toggle_sevenths()
        elif bid == "btn-gate":
            self.action_cycle_gate()
        elif bid == "btn-vl":
            self.action_toggle_voice_leading()
        elif bid == "btn-fg":
            self.action_toggle_feedback()
        elif bid == "btn-lock-loop":
            self.action_lock_loop()
        elif bid == "btn-reset":
            self.action_reset_session()

    def action_toggle_listen(self) -> None:
        if self._running:
            self._stop_engine()
        else:
            self._start_engine()

    def action_cycle_midi_port(self) -> None:
        self._midi_ports = [None] + list_midi_outputs()
        self._port_idx = (self._port_idx + 1) % len(self._midi_ports)
        self.query_one("#btn-port", Button).label = self._port_btn_label()
        if self._midi is not None:
            try:
                self._midi.set_port(self.current_port)
                self._midi.set_voice(self.current_voice)
            except Exception as exc:
                self.query_one("#session-banner", Static).update(f"MIDI port error: {exc}")

    def action_cycle_channel(self) -> None:
        self._channel = (self._channel + 1) % 16
        self.query_one("#btn-channel", Button).label = f"Channel: {self._channel + 1}"
        if self._midi is not None:
            self._midi.set_channel(self._channel)
            self._midi.set_voice(self.current_voice)

    def action_cycle_mode(self) -> None:
        self._mode_idx = (self._mode_idx + 1) % len(ALL_MODES)
        self.query_one("#btn-mode", Button).label = self._mode_btn_label()
        self._sync_lock_button()
        mode = self.current_mode
        if self._midi is not None:
            self._accompanist.reset(self._midi)
            self._trader.reset(self._midi)
            self._looper.reset(self._accompanist, self._midi)
        if self._analyzer is not None:
            self._analyzer.tracking_mode = mode if mode in TRACKING_MODES else "strum_lock"
        if mode in TRADE_MODES:
            self._trader.mode = mode

    def action_cycle_style(self) -> None:
        self._style_idx = (self._style_idx + 1) % len(STYLES)
        self.query_one("#btn-style", Button).label = f"Style: {self.current_style}"
        self._accompanist.style = self.current_style

    def action_cycle_voice(self) -> None:
        self._voice_idx = (self._voice_idx + 1) % len(VOICE_KEYS)
        self.query_one("#btn-voice", Button).label = f"Voice: {self.current_voice}"
        if self._midi is not None:
            self._midi.set_voice(self.current_voice)

    def action_toggle_sevenths(self) -> None:
        self._include_sevenths = not self._include_sevenths
        self.query_one("#btn-chords", Button).label = self._chords_btn_label()
        if self._analyzer is not None:
            self._analyzer.include_sevenths = self._include_sevenths

    def action_cycle_gate(self) -> None:
        self._gate_idx = (self._gate_idx + 1) % len(GATE_PRESETS)
        self.query_one("#btn-gate", Button).label = self._gate_btn_label()
        if self._analyzer is not None:
            self._analyzer.noise_floor = self.current_gate[1]

    def action_toggle_voice_leading(self) -> None:
        self._voice_leading = not self._voice_leading
        self.query_one("#btn-vl", Button).label = self._vl_btn_label()
        self._accompanist.voice_leading = self._voice_leading

    def action_toggle_feedback(self) -> None:
        self._feedback_guard = not self._feedback_guard
        self.query_one("#btn-fg", Button).label = self._fg_btn_label()
        if self._analyzer is not None:
            self._analyzer.feedback_guard = self._feedback_guard

    def action_lock_loop(self) -> None:
        if self.current_mode == "teach_loop" and self._looper.lock_now(time.monotonic()):
            self.query_one("#session-banner", Static).update("LOOP LOCKED — Solo freely!")

    def action_reset_session(self) -> None:
        if self._midi is not None:
            self._accompanist.reset(self._midi)
            self._trader.reset(self._midi)
            self._looper.reset(self._accompanist, self._midi)
            self._midi.all_notes_off()
        if self._analyzer is not None:
            self._analyzer.reset()
        self.query_one("#session-banner", Static).update("Reset complete — all notes silenced.")
