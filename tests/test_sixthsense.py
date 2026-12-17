"""Automated unit tests for SixthSense."""

from __future__ import annotations

import unittest
import numpy as np

from src.accompanist import STYLES, Accompanist, build_voicing
from src.analyzer import AudioAnalyzer
from src.midi_out import MidiOutput, find_casio_port, midi_to_note_name


def _synthesize_chord(midi_notes: list[int], duration_s: float = 0.4, sr: int = 44100) -> np.ndarray:
    """Synthesize a clean multi-harmonic chord signal for testing."""
    t = np.linspace(0.0, duration_s, int(sr * duration_s), endpoint=False, dtype=np.float32)
    signal = np.zeros_like(t)
    for note in midi_notes:
        freq = 440.0 * (2.0 ** ((note - 69) / 12.0))
        signal += 0.6 * np.sin(2.0 * np.pi * freq * t)
        signal += 0.25 * np.sin(2.0 * np.pi * (2.0 * freq) * t)
    signal /= max(1.0, float(np.max(np.abs(signal))))
    return (signal * 0.35).astype(np.float32)


class TestSixthSense(unittest.TestCase):
    def test_midi_helpers(self) -> None:
        self.assertEqual(midi_to_note_name(60), "C4")
        self.assertEqual(midi_to_note_name(69), "A4")
        self.assertEqual(
            find_casio_port(["Microsoft GS Wavetable Synth 0", "CASIO USB-MIDI 1"]),
            "CASIO USB-MIDI 1",
        )
        self.assertIsNone(find_casio_port(["Microsoft GS Wavetable Synth 0"]))

    def test_chord_detection_on_synthesized_chords(self) -> None:
        sr = 44100
        block = 2048
        analyzer = AudioAnalyzer(sample_rate=sr)

        cases = [
            ("C", [48, 52, 55, 60]),
            ("G", [43, 47, 50, 55]),
            ("Am", [45, 48, 52, 57]),
            ("F", [41, 45, 48, 53]),
            ("Em", [40, 47, 52, 55, 59]),
            ("D", [50, 57, 62, 66]),
        ]

        for expected, notes in cases:
            analyzer.reset()
            audio = _synthesize_chord(notes, duration_s=0.4, sr=sr)
            detection = None
            for i in range(0, len(audio) - block + 1, block):
                detection = analyzer.process_chunk(audio[i : i + block])
            self.assertIsNotNone(detection)
            self.assertEqual(detection.chord_name, expected, f"Failed on {expected}")
            self.assertGreater(detection.confidence, 0.7)

    def test_silence_returns_none(self) -> None:
        analyzer = AudioAnalyzer(sample_rate=44100)
        silence = np.zeros(2048, dtype=np.float32)
        det = analyzer.process_chunk(silence)
        self.assertIsNone(det.chord_name)
        self.assertEqual(det.confidence, 0.0)

    def test_accompanist_styles_and_silence_cleanup(self) -> None:
        sr = 44100
        block = 2048
        audio = _synthesize_chord([48, 52, 55, 60], duration_s=0.35, sr=sr)

        for style in STYLES:
            analyzer = AudioAnalyzer(sample_rate=sr)
            accompanist = Accompanist(style=style, silence_timeout=0.5)
            with MidiOutput(dry_run=True) as midi:
                det = None
                for i in range(0, len(audio) - block + 1, block):
                    det = analyzer.process_chunk(audio[i : i + block], timestamp=i / sr)
                assert det is not None
                accompanist.update(det, midi, now=1.0)
                self.assertTrue(len(midi.active_notes) > 0, f"No notes played for style={style}")

                silence_det = analyzer.process_chunk(np.zeros(block, dtype=np.float32), timestamp=2.0)
                accompanist.update(silence_det, midi, now=2.0)
                self.assertEqual(len(midi.active_notes), 0, f"Notes not cleared on silence for {style}")

    def test_build_voicing(self) -> None:
        bass, chord = build_voicing(0, "maj")
        self.assertEqual(bass, 48)
        self.assertEqual(chord, [60, 64, 67])


if __name__ == "__main__":
    unittest.main()
