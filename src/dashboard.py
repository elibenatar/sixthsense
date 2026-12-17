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


def render_dashboard(
    detection: ChordDetection,
    active_notes: set[int],
    audio_name: str,
    midi_name: str,
    style: str,
    voice: str,
    status_text: str = "",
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
    level_norm = min(1.0, detection.rms / 0.20)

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
    meta.add_row(Text(f"MIDI Out    : {midi_name}", style="dim"))
    meta.add_row(Text(f"Mode        : style={style} | voice={voice}", style="dim"))
    meta.add_row(Text("Press Ctrl+C to stop cleanly", style="italic dim"))

    outer = Table.grid(expand=True)
    outer.add_row(grid)
    outer.add_row(meta)

    return Panel(
        Align.left(outer),
        title="[bold bright_white]SixthSense[/bold bright_white] [dim]Guitar -> Piano[/dim]",
        border_style="bright_blue",
        padding=(1, 2),
    )
