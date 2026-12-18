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
        _control_cell("T", "Teleprompter", "Open Song-Sheet", "bold bright_cyan"),
    )
    controls.add_row(
        _control_cell("R", "Reset", "All Notes Off", "dim"),
        _control_cell("Q", "Quit", "Exit cleanly", "dim"),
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
    info.add_row(chart_line)
    info.add_row(
        Text.assemble(
            ("Progress : ", "dim"),
            _meter_bar(progress, width=22, filled_style="cyan"),
            (f"  Bar {max(0, idx + 1)}/{len(slots)}  |  Next Match: {next_pct}%  |  {teleprompter.bpm:.0f} BPM", "dim"),
        )
    )
    if status_text:
        info.add_row(Text(f"Status   : {status_text}", style="bold yellow"))
    info.add_row(Text(f"Notes    : {notes_str}", style="bold green"))
    info.add_row(Text(f"Audio In : {audio_name}", style="dim"))
    info.add_row(Text(""))
    info.add_row(Text("Teleprompter Controls (press key to toggle / cycle)", style="bold white"))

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
        _control_cell("R", "Restart", "Back to Bar 1", "dim"),
    )
    keys.add_row(
        _control_cell("Q", "Quit", "Exit cleanly", "dim"),
        Text(""),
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
