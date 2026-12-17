"""Main CLI entry point for SixthSense."""

from __future__ import annotations

import argparse
import time

from rich.console import Console
from rich.live import Live

from src.accompanist import STYLES, Accompanist, build_voicing
from src.analyzer import TRACKING_MODES, AudioAnalyzer, ChordDetection
from src.audio_in import LiveAudioStream, WavAudioStream, list_audio_inputs
from src.dashboard import render_dashboard
from src.midi_out import VOICES, MidiOutput, find_casio_port, list_midi_outputs
from src.riff_trader import TRADE_MODES, ChordLooper, RiffTrader

ALL_MODES = (*TRACKING_MODES, *TRADE_MODES, "teach_loop")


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
    parser.add_argument("--voice", choices=tuple(VOICES.keys()), default="piano", help="MIDI instrument voice.")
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
        "--simple-ui",
        action="store_true",
        help="Use the lightweight non-interactive Rich display instead of the clickable Textual Studio UI.",
    )
    parser.add_argument("--no-ui", action="store_true", help="Disable terminal UI and print plain logs.")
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
            midi.all_notes_off()
            midi.note_on(bass, velocity=80)
            midi.play_notes(chord, velocity=74)
            console.print(f"  Playing {name} -> notes {[bass] + chord}")
            time.sleep(0.8)
        midi.all_notes_off()
    console.print("[green]MIDI test complete.[/green]")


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

    # Default live mode launches the mouse-clickable Textual Studio UI.
    if not args.wav and not args.no_ui and not args.simple_ui:
        from src.tui import SixthSenseTUI

        app = SixthSenseTUI(
            audio_device=audio_device,
            midi_port=args.midi_port,
            channel=channel_idx,
            style=args.style,
            mode=args.mode,
            voice=args.voice,
            gate=args.gate,
            feedback_guard=args.feedback_guard,
            include_sevenths=args.sevenths,
            voice_leading=not args.no_voice_leading,
            dry_run=args.dry_run,
        )
        app.run()
        return

    analyzer_mode = args.mode if args.mode in TRACKING_MODES else "strum_lock"
    accompanist = Accompanist(style=args.style, voice_leading=not args.no_voice_leading)
    trader = RiffTrader(mode=args.mode) if args.mode in TRADE_MODES else None
    looper = ChordLooper() if args.mode == "teach_loop" else None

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
            initial = ChordDetection(None, None, None, 0.0, 0.0, False, None)

            def step(chunk, sim_time: float | None = None) -> tuple[ChordDetection, str]:
                now = time.monotonic() if sim_time is None else sim_time
                if trader is not None and trader.phase == "responding":
                    # Skip FFT analysis while piano is answering to save CPU and avoid bleed.
                    det = ChordDetection(None, None, None, 0.0, 0.0, False, None)
                    status = trader.update(det, midi, now=now)
                    return det, status

                last_trig = trader.last_trigger_time if trader else accompanist.last_trigger_time
                det = analyzer.process_chunk(
                    chunk,
                    timestamp=now,
                    active_midi_notes=midi.active_notes,
                    last_piano_trigger_time=last_trig,
                )
                if trader is not None:
                    status = trader.update(det, midi, now=now)
                elif looper is not None:
                    status = looper.update(det, accompanist, midi, now=now)
                else:
                    accompanist.update(det, midi, now=now)
                    status = f"Mode: {args.mode}"
                return det, status

            try:
                if args.no_ui:
                    last_log = ""
                    if isinstance(audio, WavAudioStream):
                        sim_t = 0.0
                        for chunk in audio.chunks():
                            sim_t += len(chunk) / audio.sample_rate
                            det, status = step(chunk, sim_time=sim_t if args.fast else None)
                            line = f"Chord: {det.chord_name} | {status}"
                            if line != last_log:
                                print(line)
                                last_log = line
                    else:
                        while True:
                            chunk = audio.read_chunk()
                            if chunk is None:
                                continue
                            det, status = step(chunk)
                            line = f"Chord: {det.chord_name} | {status}"
                            if line != last_log:
                                print(line)
                                last_log = line
                else:
                    with Live(
                        render_dashboard(
                            initial,
                            midi.active_notes,
                            audio.device_name,
                            midi.port_name,
                            args.style,
                            args.voice,
                            status_text=f"Mode: {args.mode}",
                        ),
                        console=console,
                        refresh_per_second=12,
                    ) as live:
                        if isinstance(audio, WavAudioStream):
                            sim_t = 0.0
                            for chunk in audio.chunks():
                                sim_t += len(chunk) / audio.sample_rate
                                det, status = step(chunk, sim_time=sim_t if args.fast else None)
                                live.update(
                                    render_dashboard(
                                        det,
                                        midi.active_notes,
                                        audio.device_name,
                                        midi.port_name,
                                        args.style,
                                        args.voice,
                                        status_text=status,
                                    )
                                )
                        else:
                            while True:
                                chunk = audio.read_chunk()
                                if chunk is None:
                                    continue
                                det, status = step(chunk)
                                live.update(
                                    render_dashboard(
                                        det,
                                        midi.active_notes,
                                        audio.device_name,
                                        midi.port_name,
                                        args.style,
                                        args.voice,
                                        status_text=status,
                                    )
                                )
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
