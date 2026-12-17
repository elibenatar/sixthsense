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
    parser.add_argument("--style", choices=STYLES, default="ballad", help="Piano accompaniment style.")
    parser.add_argument(
        "--mode",
        choices=TRACKING_MODES,
        default="strum_lock",
        help="Chord tracking mode: strum_lock (lock until next strum), individual (fingerpicking/no strums), continuous.",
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


def _run_midi_test(console: Console, midi_port: str | None, voice: str, dry_run: bool) -> None:
    progression = [("C", 0, "maj"), ("G", 7, "maj"), ("A", 9, "min"), ("F", 5, "maj")]
    with MidiOutput(port_name=midi_port, dry_run=dry_run) as midi:
        midi.set_voice(voice)
        console.print(f"[bold]Testing MIDI output:[/bold] {midi.port_name} (voice={voice})")
        for name, root, quality in progression:
            bass, chord = build_voicing(root, quality)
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

    if args.test_midi:
        _run_midi_test(console, args.midi_port, args.voice, args.dry_run)
        return

    audio_device: int | str | None = args.audio_device
    if audio_device is not None and audio_device.isdigit():
        audio_device = int(audio_device)

    analyzer = AudioAnalyzer(
        sample_rate=44100,
        noise_floor=args.gate,
        feedback_guard=args.feedback_guard,
        include_sevenths=args.sevenths,
        tracking_mode=args.mode,
    )
    accompanist = Accompanist(style=args.style)

    with MidiOutput(port_name=args.midi_port, dry_run=args.dry_run) as midi:
        midi.set_voice(args.voice)

        if args.wav:
            stream_ctx = WavAudioStream(args.wav, sample_rate=44100, realtime=not args.fast)
        else:
            stream_ctx = LiveAudioStream(device=audio_device, sample_rate=44100)

        with stream_ctx as audio:
            initial = ChordDetection(None, None, None, 0.0, 0.0, False, None)

            def step(chunk, sim_time: float | None = None) -> ChordDetection:
                det = analyzer.process_chunk(
                    chunk,
                    timestamp=sim_time,
                    active_midi_notes=midi.active_notes,
                    last_piano_trigger_time=accompanist.last_trigger_time,
                )
                accompanist.update(det, midi, now=sim_time)
                return det

            try:
                if args.no_ui:
                    last_chord = None
                    if isinstance(audio, WavAudioStream):
                        sim_t = 0.0
                        for chunk in audio.chunks():
                            sim_t += len(chunk) / audio.sample_rate
                            det = step(chunk, sim_time=sim_t if args.fast else None)
                            if det.chord_name != last_chord:
                                print(f"Chord: {det.chord_name} (conf={det.confidence:.2f}, bpm={det.bpm})")
                                last_chord = det.chord_name
                    else:
                        while True:
                            chunk = audio.read_chunk()
                            if chunk is None:
                                continue
                            det = step(chunk)
                            if det.chord_name != last_chord:
                                print(f"Chord: {det.chord_name} (conf={det.confidence:.2f}, bpm={det.bpm})")
                                last_chord = det.chord_name
                else:
                    with Live(
                        render_dashboard(
                            initial, midi.active_notes, audio.device_name, midi.port_name, args.style, args.voice
                        ),
                        console=console,
                        refresh_per_second=12,
                    ) as live:
                        if isinstance(audio, WavAudioStream):
                            sim_t = 0.0
                            for chunk in audio.chunks():
                                sim_t += len(chunk) / audio.sample_rate
                                det = step(chunk, sim_time=sim_t if args.fast else None)
                                live.update(
                                    render_dashboard(
                                        det,
                                        midi.active_notes,
                                        audio.device_name,
                                        midi.port_name,
                                        args.style,
                                        args.voice,
                                    )
                                )
                        else:
                            while True:
                                chunk = audio.read_chunk()
                                if chunk is None:
                                    continue
                                det = step(chunk)
                                live.update(
                                    render_dashboard(
                                        det,
                                        midi.active_notes,
                                        audio.device_name,
                                        midi.port_name,
                                        args.style,
                                        args.voice,
                                    )
                                )
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
