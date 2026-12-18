"""Live terminal studio dashboard for SixthSense using Rich."""

from __future__ import annotations

from rich.align import Align
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from src.analyzer import ChordDetection
from src.midi_out import midi_to_note_name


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
    """Format one hotkey + setting slot cleanly."""
    t = Text()
    t.append(f"[{key}]", style="bold cyan")
    t.append(f" {label:<12}: ", style="dim")
    t.append(value, style=value_style)
    return t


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
    if status_text:
        meta.add_row(Text(f"Session     : {status_text}", style="bold yellow"))
    meta.add_row(Text(f"Piano Notes : {notes_str}", style="bold green"))
    meta.add_row(Text(f"Audio In    : {audio_name}", style="dim"))
    meta.add_row(Text(""))
    meta.add_row(Text("Controls (press key to toggle / cycle)", style="bold white"))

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
