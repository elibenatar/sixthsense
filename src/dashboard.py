"""Live terminal studio dashboard for SixthSense using Rich."""

from __future__ import annotations

import ctypes
import io
import shutil
import sys
from typing import Any, TextIO

from rich.align import Align
from rich.console import Console
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from src.analyzer import ChordDetection
from src.midi_out import midi_to_note_name

_ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
_STD_OUTPUT_HANDLE = -11


def enable_windows_vt_mode(stream: TextIO | None = None) -> bool:
    """Enable native VT100/ANSI processing on Windows cmd.exe/conhost so frames render without legacy Win32 flicker."""
    out = stream if stream is not None else sys.stdout
    try:
        if not out.isatty():
            return False
    except Exception:
        return False

    if sys.platform != "win32":
        return True

    try:
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.GetStdHandle(_STD_OUTPUT_HANDLE)
        if handle in (0, -1, None):
            return False
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        if not (mode.value & _ENABLE_VIRTUAL_TERMINAL_PROCESSING):
            if not kernel32.SetConsoleMode(handle, mode.value | _ENABLE_VIRTUAL_TERMINAL_PROCESSING):
                return False
        return True
    except Exception:
        return False


class FlickerFreeScreen:
    """Zero-flicker VT100 line-diffing terminal renderer wrapping Rich renderables.

    Unlike Rich's built-in `Live` (which calls ERASE_IN_LINE across every row before redrawing,
    causing visible blank-frame flashes on Windows cmd.exe), this renderer:
      1. Enables Windows VT100 mode upfront (avoiding slow legacy Win32 console loops).
      2. Renders each Rich Panel into an off-screen ANSI buffer.
      3. Diffs line-by-line against the previous frame and overwrites ONLY changed rows in place
         within a single atomic stdout.write() wrapped in Synchronized Output (?2026h/?2026l).
      4. Writes zero bytes when nothing changed on screen.
    Falls back cleanly to Rich `Live` when VT100 output is unavailable.
    """

    def __init__(
        self,
        renderable: Any,
        *,
        console: Console,
        stream: TextIO | None = None,
        use_vt: bool | None = None,
        size_provider=None,
    ) -> None:
        self._console = console
        self._stream: TextIO = stream if stream is not None else sys.stdout
        self._renderable = renderable
        self._use_vt = enable_windows_vt_mode(self._stream) if use_vt is None else bool(use_vt)
        self._size_provider = size_provider
        self._started = False
        self._prev_lines: list[str] = []
        self._prev_size: tuple[int, int] = (0, 0)
        self._fallback_live: Live | None = None

    @property
    def using_vt(self) -> bool:
        return self._use_vt

    def _terminal_size(self) -> tuple[int, int]:
        if self._size_provider is not None:
            cols, rows = self._size_provider()
            return max(40, int(cols)), max(10, int(rows))
        ts = shutil.get_terminal_size(fallback=(self._console.width or 100, self._console.height or 30))
        return max(40, int(ts.columns)), max(10, int(ts.lines))

    def _render_to_lines(self, renderable: Any, cols: int, rows: int) -> tuple[list[str], str]:
        # Leave 1-column right margin when cols > 40 so cmd.exe never hits bottom-right deferred-wrap/scroll,
        # and trailing \x1b[K never erases the right border character at the final column.
        render_w = cols - 1 if cols > 40 else cols
        eol_seq = "\x1b[0m\x1b[K" if render_w < cols else "\x1b[0m"
        buf = io.StringIO()
        offscreen = Console(
            file=buf,
            force_terminal=True,
            color_system="truecolor",
            legacy_windows=False,
            width=render_w,
            height=rows,
            soft_wrap=False,
        )
        offscreen.print(renderable, end="")
        raw = buf.getvalue()
        lines = raw.splitlines()
        if len(lines) > rows:
            lines = lines[:rows]
        return lines, eol_seq

    def _paint(self, renderable: Any, *, force_full: bool = False) -> bool:
        cols, rows = self._terminal_size()
        new_lines, eol_seq = self._render_to_lines(renderable, cols, rows)
        resized = (cols, rows) != self._prev_size

        chunks: list[str] = []
        if force_full or resized:
            if resized and self._prev_size != (0, 0):
                chunks.append("\x1b[2J")
            for idx, line in enumerate(new_lines):
                chunks.append(f"\x1b[{idx + 1};1H{line}{eol_seq}")
            for idx in range(len(new_lines), len(self._prev_lines)):
                if idx < rows:
                    chunks.append(f"\x1b[{idx + 1};1H\x1b[0m\x1b[K")
        else:
            max_len = max(len(new_lines), len(self._prev_lines))
            for idx in range(max_len):
                old_line = self._prev_lines[idx] if idx < len(self._prev_lines) else None
                new_line = new_lines[idx] if idx < len(new_lines) else None
                if old_line == new_line:
                    continue
                if new_line is None:
                    if idx < rows:
                        chunks.append(f"\x1b[{idx + 1};1H\x1b[0m\x1b[K")
                else:
                    chunks.append(f"\x1b[{idx + 1};1H{new_line}{eol_seq}")

        self._prev_lines = new_lines
        self._prev_size = (cols, rows)
        if not chunks:
            return False

        # Wrap atomic line diff in Synchronized Output (?2026h/?2026l); ignored harmlessly on older conhost.
        payload = "\x1b[?2026h" + "".join(chunks) + "\x1b[?2026l"
        self._stream.write(payload)
        self._stream.flush()
        return True

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        if not self._use_vt:
            self._fallback_live = Live(
                self._renderable,
                console=self._console,
                screen=True,
                auto_refresh=False,
            )
            self._fallback_live.start()
            return
        self._prev_lines = []
        self._prev_size = (0, 0)
        self._stream.write("\x1b[?1049h\x1b[?25l\x1b[2J\x1b[H")
        self._stream.flush()
        self._paint(self._renderable, force_full=True)

    def stop(self) -> None:
        if not self._started:
            return
        self._started = False
        if self._fallback_live is not None:
            self._fallback_live.stop()
            self._fallback_live = None
            return
        self._prev_lines = []
        self._prev_size = (0, 0)
        self._stream.write("\x1b[0m\x1b[?25h\x1b[?1049l")
        self._stream.flush()

    def update(self, renderable: Any, *, refresh: bool = True) -> None:
        self._renderable = renderable
        if not self._started:
            return
        if self._fallback_live is not None:
            self._fallback_live.update(renderable, refresh=refresh)
            return
        if refresh:
            self._paint(renderable)

    def __enter__(self) -> FlickerFreeScreen:
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.stop()


def _meter_bar(value: float, width: int = 24, filled_style: str = "green") -> Text:
    """Render a compact horizontal progress bar."""
    clamped = max(0.0, min(1.0, value))
    filled = int(round(clamped * width))
    empty = width - filled
    bar = Text()
    bar.append("█" * filled, style=filled_style)
    bar.append("░" * empty, style="dim")
    return bar


def _control_cell(key: str, label: str, value: str, value_style: str = "white") -> Text:
    """Format one hotkey + setting slot cleanly on a single non-wrapping line."""
    t = Text(no_wrap=True, overflow="ellipsis")
    t.append(f"[{key}]", style="bold cyan")
    t.append(f" {label:<12}: ", style="dim")
    t.append(value, style=value_style)
    return t


def _single_line(text: str, style: str = "") -> Text:
    """Render a fixed single-line Text cell so dynamic content never wraps and shifts panel height."""
    return Text(text, style=style, no_wrap=True, overflow="ellipsis")


def render_dashboard(
    detection: ChordDetection,
    active_notes: set[int],
    audio_name: str,
    midi_name: str,
    style: str,
    voice: str,
    status_text: str = "",
    mode: str = "strum_lock",
    channel: int = 1,
    gate: float = 0.004,
    feedback_guard: bool = False,
    voice_leading: bool = True,
    include_sevenths: bool = False,
    humanize: bool = True,
    sustain_pedal: bool = True,
    dynamic_energy: bool = False,
    energy_tier: str = "build",
) -> Panel:
    """Build the Rich Panel representing the current SixthSense studio state."""
    grid = Table.grid(expand=True, padding=(0, 1))
    grid.add_column(ratio=1)
    grid.add_column(ratio=1)

    chord_text = detection.chord_name or "---"
    chord_style = "bold bright_cyan" if detection.chord_name else "dim"
    chord_display = Text(f"  {chord_text}  ", style=chord_style)
    if detection.strum_detected:
        chord_display.append("  * STRUM *", style="bold yellow")

    conf_pct = int(round(detection.confidence * 100))
    bpm_str = f"{detection.bpm:.1f} BPM" if detection.bpm else "--- BPM"
    level_norm = min(1.0, detection.rms / 0.14)

    notes_str = (
        ", ".join(midi_to_note_name(n) for n in sorted(active_notes))
        if active_notes
        else "(silent)"
    )

    left = Table.grid(padding=(0, 1))
    left.add_row(Text("Detected Chord", style="bold white"))
    left.add_row(chord_display)
    left.add_row(Text(f"Confidence: {conf_pct}%", style="dim"))
    left.add_row(_meter_bar(detection.confidence, width=22, filled_style="cyan"))

    right = Table.grid(padding=(0, 1))
    right.add_row(Text("Tempo & Input", style="bold white"))
    right.add_row(Text(f"Tempo: {bpm_str}", style="bold magenta"))
    right.add_row(Text("Input Level:", style="dim"))
    right.add_row(_meter_bar(level_norm, width=22, filled_style="green"))

    grid.add_row(left, right)

    meta = Table.grid(expand=True, padding=(0, 1))
    meta.add_row(Text(""))
    meta.add_row(_single_line(f"Session     : {status_text or '---'}", style="bold yellow" if status_text else "dim"))
    meta.add_row(_single_line(f"Piano Notes : {notes_str}", style="bold green"))
    meta.add_row(_single_line(f"Audio In    : {audio_name}", style="dim"))
    meta.add_row(Text(""))
    meta.add_row(_single_line("Controls (press key to toggle / cycle)", style="bold white"))

    short_midi = midi_name if len(midi_name) <= 18 else midi_name[:17] + "…"
    controls = Table.grid(expand=True, padding=(0, 2))
    controls.add_column(ratio=1)
    controls.add_column(ratio=1)
    controls.add_row(
        _control_cell("M", "Mode", mode, "bold bright_white"),
        _control_cell("P", "MIDI Port", short_midi, "white"),
    )
    controls.add_row(
        _control_cell("S", "Style", style, "bold bright_white"),
        _control_cell("C", "Channel", f"Ch {channel}", "white"),
    )
    controls.add_row(
        _control_cell("V", "Voice", voice, "white"),
        _control_cell("G", "Mic Gate", f"{gate:.3f}", "white"),
    )
    controls.add_row(
        _control_cell("7", "Chord Set", "+7ths" if include_sevenths else "Basic", "white"),
        _control_cell("L", "Voice Lead", "ON" if voice_leading else "OFF", "green" if voice_leading else "dim"),
    )
    controls.add_row(
        _control_cell("H", "Humanize", "ON" if humanize else "OFF", "green" if humanize else "dim"),
        _control_cell("U", "Sustain CC64", "ON" if sustain_pedal else "OFF", "green" if sustain_pedal else "dim"),
    )
    energy_val = energy_tier.upper() if dynamic_energy else "OFF"
    energy_style = (
        "bold magenta" if (dynamic_energy and energy_tier == "chorus")
        else ("cyan" if (dynamic_energy and energy_tier == "verse") else ("green" if dynamic_energy else "dim"))
    )
    controls.add_row(
        _control_cell("E", "Dyn Energy", energy_val, energy_style),
        _control_cell("F", "Feedback", "ON" if feedback_guard else "OFF", "yellow" if feedback_guard else "dim"),
    )
    controls.add_row(
        _control_cell("K", "Lock Loop", "Ready" if mode == "teach_loop" else "(Teach & Solo)", "yellow" if mode == "teach_loop" else "dim"),
        _control_cell("T", "Teleprompter", "Open Song-Sheet", "bold bright_cyan"),
    )
    controls.add_row(
        _control_cell("I", "AI Studio", "MCP / Sequencer", "bold magenta"),
        _control_cell("R", "Reset", "All Notes Off", "dim"),
    )
    controls.add_row(
        _control_cell("Q", "Quit", "Exit cleanly", "dim"),
        Text(""),
    )

    outer = Table.grid(expand=True)
    outer.add_row(grid)
    outer.add_row(meta)
    outer.add_row(controls)

    return Panel(
        Align.left(outer),
        title="[bold bright_white]SixthSense[/bold bright_white] [dim]Guitar -> Piano[/dim]",
        border_style="bright_blue",
        padding=(1, 2),
    )


def render_teleprompter(
    teleprompter,
    detection: ChordDetection,
    active_notes: set[int],
    audio_name: str,
    midi_name: str,
    style: str,
    voice: str,
    use_band: bool = False,
    channel: int = 1,
    gate: float = 0.004,
    feedback_guard: bool = False,
    voice_leading: bool = True,
    humanize: bool = True,
    sustain_pedal: bool = True,
    dynamic_energy: bool = False,
    energy_tier: str = "build",
    status_text: str = "",
) -> Panel:
    """Dedicated Music-Stand Teleprompter UI for Song-Sheet Sync mode."""
    slots = teleprompter.slots
    idx = teleprompter.index
    curr_lbl = slots[idx].label if 0 <= idx < len(slots) else "WAIT"
    prev_lbl = slots[idx - 1].label if idx > 0 else "---"
    nxt_slot = teleprompter.next_slot
    next_lbl = nxt_slot.label if nxt_slot is not None else "END"

    # Big 3-column spotlight: Prev | >>> CURRENT <<< | Next Up
    spotlight = Table.grid(expand=True, padding=(0, 2))
    spotlight.add_column(ratio=1, justify="center")
    spotlight.add_column(ratio=2, justify="center")
    spotlight.add_column(ratio=1, justify="center")
    spotlight.add_row(
        Text("PREVIOUS", style="dim"),
        Text("CURRENT CHORD", style="bold bright_cyan"),
        Text("NEXT UP ->", style="bold yellow"),
    )
    spotlight.add_row(
        Text(prev_lbl, style="dim"),
        Text(f"  [ {curr_lbl} ]  ", style="bold black on bright_cyan"),
        Text(next_lbl, style="bold yellow"),
    )

    # Scrolling chart strip showing surrounding bars
    chart_line = Text("Chart : ")
    win_start = max(0, (idx if idx >= 0 else 0) - 3)
    win_end = min(len(slots), win_start + 10)
    for i in range(win_start, win_end):
        lbl = slots[i].label
        if i == idx:
            chart_line.append(f"[{lbl}]", style="bold bright_cyan")
        elif i == idx + 1 or (idx < 0 and i == 0):
            chart_line.append(f" {lbl} ", style="bold yellow")
        elif i < idx:
            chart_line.append(f" {lbl} ", style="dim")
        else:
            chart_line.append(f" {lbl} ", style="white")
        if i + 1 < win_end:
            chart_line.append(" · ", style="dim")

    progress = (idx + 1) / max(1, len(slots)) if idx >= 0 else 0.0
    next_pct = int(round(teleprompter.next_score * 100))
    notes_str = ", ".join(midi_to_note_name(n) for n in sorted(active_notes)) if active_notes else "(silent)"

    info = Table.grid(expand=True, padding=(0, 1))
    info.add_row(Text(""))
    chart_line.no_wrap = True
    chart_line.overflow = "ellipsis"
    info.add_row(chart_line)
    info.add_row(
        Text.assemble(
            ("Progress : ", "dim"),
            _meter_bar(progress, width=22, filled_style="cyan"),
            (f"  Bar {max(0, idx + 1)}/{len(slots)}  |  Next Match: {next_pct}%  |  {teleprompter.bpm:.0f} BPM", "dim"),
        )
    )
    info.add_row(_single_line(f"Status   : {status_text or '---'}", style="bold yellow" if status_text else "dim"))
    info.add_row(_single_line(f"Notes    : {notes_str}", style="bold green"))
    info.add_row(_single_line(f"Audio In : {audio_name}", style="dim"))
    info.add_row(Text(""))
    info.add_row(_single_line("Teleprompter Controls (press key to toggle / cycle)", style="bold white"))

    short_midi = midi_name if len(midi_name) <= 18 else midi_name[:17] + "…"
    short_title = teleprompter.title if len(teleprompter.title) <= 22 else teleprompter.title[:21] + "…"
    energy_val = energy_tier.upper() if dynamic_energy else "OFF"
    energy_style = (
        "bold magenta" if (dynamic_energy and energy_tier == "chorus")
        else ("cyan" if (dynamic_energy and energy_tier == "verse") else ("green" if dynamic_energy else "dim"))
    )

    keys = Table.grid(expand=True, padding=(0, 2))
    keys.add_column(ratio=1)
    keys.add_column(ratio=1)
    keys.add_row(
        _control_cell("A", "Song Preset", short_title, "bold bright_cyan"),
        _control_cell("W", "Custom Chart", "Type / paste chords", "cyan"),
    )
    keys.add_row(
        _control_cell("N", "Next Bar", "Step forward", "cyan"),
        _control_cell("B", "Prev Bar", "Step back", "cyan"),
    )
    keys.add_row(
        _control_cell("O", "Ensemble", "One Man Band" if use_band else "Solo Piano", "bold bright_white"),
        _control_cell("X", "Loop Song", "ON" if teleprompter.loop_song else "OFF", "green" if teleprompter.loop_song else "dim"),
    )
    keys.add_row(
        _control_cell("S", "Style", style, "bold bright_white"),
        _control_cell("P", "MIDI Port", short_midi, "white"),
    )
    keys.add_row(
        _control_cell("V", "Voice", voice, "white"),
        _control_cell("C", "Channel", f"Ch {channel}", "white"),
    )
    keys.add_row(
        _control_cell("G", "Mic Gate", f"{gate:.3f}", "white"),
        _control_cell("L", "Voice Lead", "ON" if voice_leading else "OFF", "green" if voice_leading else "dim"),
    )
    keys.add_row(
        _control_cell("H", "Humanize", "ON" if humanize else "OFF", "green" if humanize else "dim"),
        _control_cell("U", "Sustain CC64", "ON" if sustain_pedal else "OFF", "green" if sustain_pedal else "dim"),
    )
    keys.add_row(
        _control_cell("E", "Dyn Energy", energy_val, energy_style),
        _control_cell("F", "Feedback", "ON" if feedback_guard else "OFF", "yellow" if feedback_guard else "dim"),
    )
    keys.add_row(
        _control_cell("T", "Free Jam", "Exit Teleprompter", "bold bright_white"),
        _control_cell("I", "AI Studio", "MCP / Sequencer", "bold magenta"),
    )
    keys.add_row(
        _control_cell("R", "Restart", "Back to Bar 1", "dim"),
        _control_cell("Q", "Quit", "Exit cleanly", "dim"),
    )

    outer = Table.grid(expand=True)
    outer.add_row(spotlight)
    outer.add_row(info)
    outer.add_row(keys)

    return Panel(
        Align.left(outer),
        title=f"[bold bright_white]SixthSense Teleprompter[/bold bright_white] [dim]· {teleprompter.title}[/dim]",
        border_style="bright_cyan",
        padding=(1, 2),
    )


def _fmt_mmss(seconds: float) -> str:
    """Format seconds as M:SS (e.g. 0:14, 1:32)."""
    total = max(0, int(round(seconds)))
    return f"{total // 60}:{total % 60:02d}"


def render_ai_studio(
    seq_status,
    detection: ChordDetection,
    active_notes: set[int],
    audio_name: str,
    midi_name: str,
    voice: str,
    channel: int = 1,
    has_loaded_track: bool = False,
    saved_count: int = 0,
    saved_label: str = "",
    bridge_url: str | None = None,
    last_ai_command: str = "",
    listen_remaining: float = 0.0,
    listen_total: float = 0.0,
    status_text: str = "",
) -> Panel:
    """Dedicated AI Studio (MCP + Background Sequencer) view."""
    notes_str = ", ".join(midi_to_note_name(n) for n in sorted(active_notes)) if active_notes else "(silent)"
    level_norm = min(1.0, detection.rms / 0.14)

    top = Table.grid(expand=True, padding=(0, 1))
    top.add_column(ratio=2)
    top.add_column(ratio=1)

    left = Table.grid(padding=(0, 1))
    if listen_remaining > 0.0 and listen_total > 0.0:
        frac = max(0.0, min(1.0, (listen_total - listen_remaining) / listen_total))
        left.add_row(Text("AI Guitar Listener", style="bold yellow"))
        left.add_row(Text(f"  LISTENING ({listen_remaining:.1f}s left)...  ", style="bold black on yellow"))
        left.add_row(_meter_bar(frac, width=30, filled_style="yellow"))
    elif seq_status.playing:
        progress = max(0.0, min(1.0, getattr(seq_status, "progress", seq_status.current_beat / max(0.25, seq_status.total_beats))))
        pct = int(round(progress * 100))
        beat_sec = 60.0 / max(40.0, seq_status.bpm)
        elapsed_sec = getattr(seq_status, "elapsed_sec", seq_status.current_beat * beat_sec)
        total_sec = getattr(seq_status, "total_sec", seq_status.total_beats * beat_sec)
        total_bars = max(1, int(round(seq_status.total_beats / 4.0)))
        curr_bar = min(total_bars, int(seq_status.current_beat // 4.0) + 1)
        chord_tag = f"  [{seq_status.current_chord}]" if seq_status.current_chord else ""
        loop_tag = " · LOOP" if seq_status.loop else ""
        left.add_row(Text(f"AI Now Playing ({seq_status.kind.upper()}{loop_tag})", style="bold magenta"))
        left.add_row(Text(f"  {seq_status.title}{chord_tag}  ", style="bold bright_cyan"))
        left.add_row(
            Text.assemble(
                (f"{_fmt_mmss(elapsed_sec)} ", "bold white"),
                _meter_bar(progress, width=30, filled_style="bright_magenta"),
                (f" {_fmt_mmss(total_sec)}  ({pct}%)", "bold white"),
            )
        )
        left.add_row(
            Text(
                f"Bar {curr_bar}/{total_bars} · Beat {seq_status.current_beat:.1f}/{seq_status.total_beats:.1f} · {seq_status.bpm:.0f} BPM",
                style="dim",
            )
        )
    else:
        if seq_status.title and seq_status.total_beats > 0:
            progress = max(0.0, min(1.0, getattr(seq_status, "progress", 0.0)))
            pct = int(round(progress * 100))
            beat_sec = 60.0 / max(40.0, seq_status.bpm)
            elapsed_sec = getattr(seq_status, "elapsed_sec", seq_status.current_beat * beat_sec)
            total_sec = getattr(seq_status, "total_sec", seq_status.total_beats * beat_sec)
            total_bars = max(1, int(round(seq_status.total_beats / 4.0)))
            curr_bar = min(total_bars, int(seq_status.current_beat // 4.0) + 1)
            loop_tag = " · LOOP" if seq_status.loop else ""
            left.add_row(Text(f"AI Studio (READY{loop_tag})", style="bold magenta"))
            left.add_row(Text(f"  {seq_status.title}  ", style="bold bright_cyan"))
            left.add_row(
                Text.assemble(
                    (f"{_fmt_mmss(elapsed_sec)} ", "bold white"),
                    _meter_bar(progress, width=30, filled_style="cyan"),
                    (f" {_fmt_mmss(total_sec)}  ({pct}%)", "bold white"),
                )
            )
            left.add_row(
                Text(
                    f"Bar {curr_bar}/{total_bars} · Beat {seq_status.current_beat:.1f}/{seq_status.total_beats:.1f} · {seq_status.bpm:.0f} BPM",
                    style="dim",
                )
            )
        else:
            left.add_row(Text("AI Studio Status", style="bold magenta"))
            left.add_row(Text("  IDLE — Ready for MCP / AI commands  ", style="bold white"))
            left.add_row(_single_line("Ask your AI to play a song, loop a band, or listen to your guitar!", style="dim"))
            left.add_row(Text(""))

    right = Table.grid(padding=(0, 1))
    right.add_row(Text("MCP Local Bridge", style="bold white"))
    if bridge_url:
        right.add_row(Text(f"LIVE · {bridge_url}", style="bold green"))
    else:
        right.add_row(Text("OFF (bridge disabled)", style="yellow"))
    right.add_row(Text("Guitar Input Level:", style="dim"))
    right.add_row(_meter_bar(level_norm, width=20, filled_style="green"))

    top.add_row(left, right)

    info = Table.grid(expand=True, padding=(0, 1))
    info.add_row(Text(""))
    info.add_row(_single_line(f"Last AI Cmd : {last_ai_command or '(none yet)'}", style="bold cyan" if last_ai_command else "dim"))
    seq_err = getattr(seq_status, "last_error", None)
    if seq_err:
        info.add_row(_single_line(f"Session     : Playback error: {seq_err}", style="bold red"))
    else:
        info.add_row(_single_line(f"Session     : {status_text or '---'}", style="bold yellow" if status_text else "dim"))
    info.add_row(_single_line(f"Piano Notes : {notes_str}", style="bold green"))
    lib_str = (
        f"{saved_count} saved song{'s' if saved_count != 1 else ''} in songs/{f' · {saved_label}' if saved_label else ''}"
        if saved_count > 0
        else "Empty (press [S] to save a loaded track to songs/)"
    )
    info.add_row(_single_line(f"Library     : {lib_str}", style="dim"))
    info.add_row(_single_line(f"Audio In    : {audio_name}", style="dim"))
    info.add_row(Text(""))
    info.add_row(_single_line("AI Studio Controls (press key to toggle / cycle)", style="bold white"))

    short_midi = midi_name if len(midi_name) <= 18 else midi_name[:17] + "…"
    play_label = "Stop AI" if seq_status.playing else "Play / Replay"
    play_desc = (
        "Silence & halt playback"
        if seq_status.playing
        else ("Replay loaded track" if has_loaded_track else "(No track loaded yet)")
    )
    play_style = "bold yellow" if seq_status.playing else ("bold bright_green" if has_loaded_track else "dim")
    save_desc = "Save to songs/*.mid" if has_loaded_track else "(No track loaded)"
    save_style = "bold bright_cyan" if has_loaded_track else "dim"
    nav_style = "cyan" if saved_count > 0 else "dim"

    keys = Table.grid(expand=True, padding=(0, 2))
    keys.add_column(ratio=1)
    keys.add_column(ratio=1)
    keys.add_row(
        _control_cell("Space", play_label, play_desc, play_style),
        _control_cell("L", "Loop Track", "ON" if seq_status.loop else "OFF", "green" if seq_status.loop else "dim"),
    )
    keys.add_row(
        _control_cell("S", "Save Track", save_desc, save_style),
        _control_cell("V", "Voice", voice, "white"),
    )
    keys.add_row(
        _control_cell("N", "Next Saved", f"{saved_count} in songs/" if saved_count else "(none)", nav_style),
        _control_cell("B", "Prev Saved", "Browse songs/" if saved_count else "(none)", nav_style),
    )
    keys.add_row(
        _control_cell("P", "MIDI Port", short_midi, "white"),
        _control_cell("C", "Channel", f"Ch {channel}", "white"),
    )
    keys.add_row(
        _control_cell("T", "Teleprompter", "Open Song-Sheet", "bold bright_cyan"),
        _control_cell("I", "Free Jam", "Exit AI Studio", "bold bright_white"),
    )
    keys.add_row(
        _control_cell("Q", "Quit", "Exit cleanly", "dim"),
        Text(""),
    )

    outer = Table.grid(expand=True)
    outer.add_row(top)
    outer.add_row(info)
    outer.add_row(keys)

    return Panel(
        Align.left(outer),
        title="[bold bright_white]SixthSense AI Studio[/bold bright_white] [dim]· MCP Bridge & Sequencer[/dim]",
        border_style="magenta",
        padding=(1, 2),
    )
