"""Automated unit tests for SixthSense."""

from __future__ import annotations

import unittest
import numpy as np

from src.accompanist import STYLES, Accompanist, build_voicing
from src.analyzer import AudioAnalyzer, ChordDetection
from src.band import DRUM_CH, KICK, SNARE, OneManBand
from src.midi_out import MidiOutput, find_casio_port, midi_to_note_name
from src.riff_trader import TRADE_MODES, ChordLooper, RiffTrader
from src.song_sheet import PRESET_SONGS, SongTeleprompter, parse_chart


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

    def test_feedback_guard_blanks_piano_attack_and_allows_chord_change(self) -> None:
        sr = 44100
        block = 2048
        analyzer = AudioAnalyzer(sample_rate=sr, feedback_guard=True)

        # Within 160ms of a piano trigger, a sudden loudness spike should NOT register as a strum.
        loud_g = _synthesize_chord([43, 47, 50, 55], duration_s=0.1, sr=sr)
        det_blanked = analyzer.process_chunk(
            loud_g[:block],
            timestamp=1.05,
            active_midi_notes={43, 67, 71, 74},
            last_piano_trigger_time=1.00,
        )
        self.assertFalse(det_blanked.strum_detected)

        # Even if piano is holding G (43, 67, 71, 74), a mixed G(soft)+C(guitar) should detect C.
        analyzer.tracking_mode = "continuous"
        guitar_c = _synthesize_chord([48, 52, 55, 60], duration_s=0.35, sr=sr)
        bleed_g = _synthesize_chord([43, 67, 71, 74], duration_s=0.35, sr=sr) * 0.65
        mixed = (guitar_c + bleed_g).astype(np.float32)
        det = None
        for i in range(0, len(mixed) - block + 1, block):
            det = analyzer.process_chunk(
                mixed[i : i + block],
                timestamp=2.0 + i / sr,
                active_midi_notes={43, 67, 71, 74},
                last_piano_trigger_time=1.0,
            )
        self.assertIsNotNone(det)
        self.assertEqual(det.chord_name, "C")

    def test_time_based_hold_prevents_brief_glitch_flicker(self) -> None:
        sr = 44100
        block = 2048
        analyzer = AudioAnalyzer(sample_rate=sr, hold_sec=0.15)
        g_audio = _synthesize_chord([43, 47, 50, 55], duration_s=0.35, sr=sr)
        em_audio = _synthesize_chord([40, 47, 52, 55, 59], duration_s=0.05, sr=sr)

        t = 1.0
        det = None
        for i in range(0, len(g_audio) - block + 1, block):
            det = analyzer.process_chunk(g_audio[i : i + block], timestamp=t)
            t += block / sr
        self.assertIsNotNone(det)
        self.assertEqual(det.chord_name, "G")

        # A single 46ms blip of Em should NOT flip the locked G chord.
        det_blip = analyzer.process_chunk(em_audio[:block], timestamp=t)
        self.assertEqual(det_blip.chord_name, "G")

    def test_strum_lock_and_individual_modes(self) -> None:
        sr = 44100
        block = 2048

        # Strum-lock: once locked on G, quiet transition to Em without a strum stays locked on G.
        sl = AudioAnalyzer(sample_rate=sr, tracking_mode="strum_lock")
        g_audio = _synthesize_chord([43, 47, 50, 55], duration_s=0.35, sr=sr)
        quiet_em = _synthesize_chord([40, 47, 52, 55, 59], duration_s=0.35, sr=sr) * 0.4
        t = 1.0
        det = None
        for i in range(0, len(g_audio) - block + 1, block):
            det = sl.process_chunk(g_audio[i : i + block], timestamp=t)
            t += block / sr
        self.assertEqual(det.chord_name, "G")

        for i in range(0, len(quiet_em) - block + 1, block):
            det = sl.process_chunk(quiet_em[i : i + block], timestamp=t)
            t += block / sr
        self.assertEqual(det.chord_name, "G")

        # Individual mode: never fires strum_detected even on sudden loudness jump.
        ind = AudioAnalyzer(sample_rate=sr, tracking_mode="individual")
        det_ind = ind.process_chunk(g_audio[:block], timestamp=1.0)
        self.assertFalse(det_ind.strum_detected)

    def test_voice_leading_reduces_hand_movement(self) -> None:
        _, c_chord = build_voicing(0, "maj", prev_chord=None, voice_leading=True)  # [60, 64, 67]
        _, g_raw = build_voicing(7, "maj", prev_chord=c_chord, voice_leading=False)  # [67, 71, 74]
        _, g_led = build_voicing(7, "maj", prev_chord=c_chord, voice_leading=True)  # [59, 62, 67]

        raw_move = sum(min(abs(n - p) for p in c_chord) for n in g_raw)
        led_move = sum(min(abs(n - p) for p in c_chord) for n in g_led)
        self.assertLess(led_move, raw_move)

    def test_all_trade_riffs_modes_handoff_and_respond(self) -> None:
        for mode in TRADE_MODES:
            trader = RiffTrader(mode=mode, pause_handoff_sec=0.3, min_note_sec=0.05)
            with MidiOutput(dry_run=True) as midi:
                # Play 2 notes (E4=64, G4=67), then pause.
                trader.update(ChordDetection(None, None, None, 0.0, 0.1, False, None, detected_midi=64), midi, now=1.0)
                trader.update(ChordDetection(None, None, None, 0.0, 0.1, False, None, detected_midi=64), midi, now=1.15)
                trader.update(ChordDetection(None, None, None, 0.0, 0.1, False, None, detected_midi=67), midi, now=1.2)
                trader.update(ChordDetection(None, None, None, 0.0, 0.1, False, None, detected_midi=67), midi, now=1.35)

                # Silence for 0.4s triggers handoff.
                trader.update(ChordDetection(None, None, None, 0.0, 0.0, False, None, detected_midi=None), midi, now=1.4)
                trader.update(ChordDetection(None, None, None, 0.0, 0.0, False, None, detected_midi=None), midi, now=1.85)
                self.assertEqual(trader.phase, "responding", f"{mode} failed to hand off")

                # Advance one tick so piano plays its response notes.
                trader.update(ChordDetection(None, None, None, 0.0, 0.0, False, None, detected_midi=None), midi, now=1.86)
                self.assertTrue(len(midi.active_notes) > 0, f"{mode} played no response notes")

    def test_chord_looper_teaches_and_loops(self) -> None:
        looper = ChordLooper(loop_bars=4, beats_per_bar=4)
        accompanist = Accompanist(style="ballad")
        with MidiOutput(dry_run=True) as midi:
            chords = [("G", 7, "maj"), ("D", 2, "maj"), ("Em", 4, "min"), ("C", 0, "maj")]
            t = 1.0
            for name, root, qual in chords:
                looper.update(
                    ChordDetection(name, root, qual, 0.9, 0.1, True, 120.0),
                    accompanist,
                    midi,
                    now=t,
                )
                t += 1.0
            self.assertEqual(looper.phase, "looping")
            self.assertEqual(len(looper.progression), 4)
            # Even with silent guitar input, looper continues driving accompaniment.
            status = looper.update(
                ChordDetection(None, None, None, 0.0, 0.0, False, None),
                accompanist,
                midi,
                now=t + 2.5,
            )
            self.assertIn("LOOPING", status)
            self.assertTrue(len(midi.active_notes) > 0)

    def test_strum_lock_resets_after_sustained_silence(self) -> None:
        sr = 44100
        block = 1024
        analyzer = AudioAnalyzer(sample_rate=sr, tracking_mode="strum_lock", silence_reset_sec=0.5)
        g_audio = _synthesize_chord([43, 47, 50, 55], duration_s=0.35, sr=sr)
        soft_c = _synthesize_chord([48, 52, 55, 60], duration_s=0.35, sr=sr) * 0.25

        t = 10.0
        det = None
        for i in range(0, len(g_audio) - block + 1, block):
            det = analyzer.process_chunk(g_audio[i : i + block], timestamp=t)
            t += block / sr
        self.assertEqual(det.chord_name, "G")

        # Sustained silence > 0.5s should clear the old locked chord.
        silence = np.zeros(block, dtype=np.float32)
        analyzer.process_chunk(silence, timestamp=t)
        analyzer.process_chunk(silence, timestamp=t + 0.6)
        t += 0.7

        # Now a new chord locks cleanly as C instead of staying stuck on G.
        for i in range(0, len(soft_c) - block + 1, block):
            det = analyzer.process_chunk(soft_c[i : i + block], timestamp=t)
            t += block / sr
        self.assertEqual(det.chord_name, "C")

    def test_feedback_guard_recovers_after_blanking_window_with_monotonic_clock(self) -> None:
        sr = 44100
        block = 1024
        analyzer = AudioAnalyzer(sample_rate=sr, feedback_guard=True)
        g_audio = _synthesize_chord([43, 47, 50, 55], duration_s=0.1, sr=sr)

        # Simulate realistic monotonic clock values (e.g. 50000s uptime).
        trigger_t = 50000.0
        det_blocked = analyzer.process_chunk(
            g_audio[:block],
            timestamp=trigger_t + 0.05,
            active_midi_notes={43, 67, 71, 74},
            last_piano_trigger_time=trigger_t,
        )
        self.assertFalse(det_blocked.strum_detected)

        # After 0.25s silence + new loud strum past blanking window, strum_detected fires again.
        analyzer.process_chunk(np.zeros(block, dtype=np.float32), timestamp=trigger_t + 0.25)
        analyzer.process_chunk(np.zeros(block, dtype=np.float32), timestamp=trigger_t + 0.45)
        det_ok = analyzer.process_chunk(
            g_audio[:block],
            timestamp=trigger_t + 0.60,
            active_midi_notes=set(),
            last_piano_trigger_time=trigger_t,
        )
        self.assertTrue(det_ok.strum_detected)

    def test_midi_channel_and_keep_voice(self) -> None:
        with MidiOutput(dry_run=True, channel=3) as midi:
            self.assertEqual(midi.channel, 3)
            midi.set_voice("keep")  # Should not raise
            midi.note_on(60)
            midi.set_channel(0)
            self.assertEqual(midi.channel, 0)
            self.assertEqual(len(midi.active_notes), 0)

    def test_live_keyboard_controls_cycle_settings(self) -> None:
        from src.main import LiveControlState

        with MidiOutput(dry_run=True, channel=0) as midi:
            analyzer = AudioAnalyzer(sample_rate=44100, tracking_mode="strum_lock")
            accompanist = Accompanist(style="ballad")
            band = OneManBand(style="ballad")
            trader = RiffTrader(mode="trade_mirror")
            looper = ChordLooper()
            ctrl = LiveControlState(
                mode="strum_lock",
                style="ballad",
                voice="piano",
                channel=0,
                gate=0.004,
                feedback_guard=False,
                voice_leading=True,
                include_sevenths=False,
                midi=midi,
                analyzer=analyzer,
                accompanist=accompanist,
                band=band,
                trader=trader,
                looper=looper,
            )
            ctrl.handle_key("s")
            self.assertEqual(ctrl.style, "arpeggio")
            self.assertEqual(accompanist.style, "arpeggio")
            ctrl.handle_key("m")
            self.assertEqual(ctrl.mode, "individual")
            self.assertEqual(analyzer.tracking_mode, "individual")
            ctrl.handle_key("c")
            self.assertEqual(ctrl.channel, 1)
            self.assertEqual(midi.channel, 1)
            ctrl.handle_key("f")
            self.assertTrue(analyzer.feedback_guard)
            ctrl.handle_key("l")
            self.assertFalse(accompanist.voice_leading)
            ctrl.handle_key("7")
            self.assertTrue(analyzer.include_sevenths)
            ctrl.handle_key("h")
            self.assertFalse(accompanist.humanize)
            ctrl.handle_key("u")
            self.assertFalse(accompanist.sustain_pedal)
            ctrl.handle_key("e")
            self.assertTrue(accompanist.dynamic_energy)
            self.assertTrue(band.dynamic_energy)
            ctrl.handle_key("q")
            self.assertTrue(ctrl.should_quit)

    def test_sustain_pedal_and_humanization(self) -> None:
        with MidiOutput(dry_run=True) as midi:
            acc = Accompanist(style="ballad", humanize=True, sustain_pedal=True)
            det_c = ChordDetection("C", 0, "maj", 0.9, 0.1, True, 90.0)
            acc.update(det_c, midi, now=1.0)
            self.assertTrue(midi.sustain_down)

            # Switching to crisp reggae_skank lifts sustain pedal automatically.
            acc.style = "reggae_skank"
            acc.update(ChordDetection("G", 7, "maj", 0.9, 0.1, True, 90.0), midi, now=2.0)
            self.assertFalse(midi.sustain_down)

            # all_notes_off always clears sustain pedal.
            acc.style = "arpeggio"
            acc.update(det_c, midi, now=3.0)
            self.assertTrue(midi.sustain_down)
            midi.all_notes_off()
            self.assertFalse(midi.sustain_down)

            # Humanized chord velocities stay within safe musical bounds.
            vels = acc._chord_velocities([60, 64, 67], 72)
            self.assertEqual(len(vels), 3)
            self.assertTrue(all(20 <= v <= 120 for v in vels))

    def test_one_man_band_drives_keys_bass_and_drums_and_cleans_up(self) -> None:
        with MidiOutput(dry_run=True, channel=0) as midi:
            band = OneManBand(style="ballad", default_bpm=120.0)
            det = ChordDetection("G", 7, "maj", 0.9, 0.1, True, 120.0)

            # Beat 1 (step 0): Keys (Ch 1), Acoustic Bass (Ch 2), and Kick+Hat+Crash (Ch 10).
            status = band.update(det, midi, now=1.0)
            self.assertIn("ONE MAN BAND", status)
            self.assertTrue(len(midi.active_notes_for(0)) >= 3)
            self.assertTrue(len(midi.active_notes_for(1)) == 1)
            self.assertIn(KICK, midi.active_notes_for(DRUM_CH))

            # Advance two eighth-notes (beat 2 = step 2): Snare hits on Ch 10.
            band.update(det, midi, now=1.26)
            band.update(det, midi, now=1.52)
            self.assertIn(SNARE, midi.active_notes_for(DRUM_CH))

            # Reset silences all channels cleanly (Keys, Bass, and Drums).
            band.reset(midi)
            self.assertEqual(len(midi.active_notes_for(0)), 0)
            self.assertEqual(len(midi.active_notes_for(1)), 0)
            self.assertEqual(len(midi.active_notes_for(DRUM_CH)), 0)

        # If user puts primary Keys on Ch 2 (index 1), Bass shifts to Ch 3 (index 2).
        with MidiOutput(dry_run=True, channel=1) as midi_ch2:
            self.assertEqual(OneManBand.bass_channel(midi_ch2), 2)

    def test_dynamic_energy_following_verse_and_chorus_octaves(self) -> None:
        with MidiOutput(dry_run=True, channel=0) as midi:
            acc = Accompanist(style="ballad", dynamic_energy=True, base_voice="piano")
            acc.energy.hold_up_sec = 0.2
            acc.energy.hold_down_sec = 0.2

            # Soft RMS (~0.015) settles into VERSE -> effective style 'sustained'.
            t = 1.0
            for _ in range(15):
                acc.update(ChordDetection("C", 0, "maj", 0.9, 0.015, False, 90.0), midi, now=t)
                t += 0.05
            self.assertEqual(acc.energy_tier, "verse")
            self.assertEqual(acc.effective_style, "sustained")

            # Loud RMS (~0.14) ramps up into CHORUS -> effective style 'coldplay_pulse' + octave doubling (C5=72).
            for _ in range(15):
                acc.update(ChordDetection("C", 0, "maj", 0.9, 0.14, True, 90.0), midi, now=t)
                t += 0.05
            self.assertEqual(acc.energy_tier, "chorus")
            self.assertEqual(acc.effective_style, "coldplay_pulse")
            self.assertIn(72, midi.active_notes)  # Octave C5 added above C4-E4-G4

    def test_song_sheet_parser_and_smart_teleprompter_sync(self) -> None:
        slots = parse_chart("[Verse] C G Am F | Bb F#m E7")
        self.assertEqual([s.label for s in slots], ["C", "G", "Am", "F", "Bb", "F#m", "E7"])
        self.assertEqual(slots[4].root, 10)  # Bb -> A# (10)
        self.assertEqual(slots[5].root, 6)   # F#m -> F# (6)
        self.assertEqual(slots[5].quality, "min")
        self.assertEqual(slots[6].quality, "7")

        # Every built-in preset parses cleanly.
        for key, preset in PRESET_SONGS.items():
            self.assertGreaterEqual(len(parse_chart(preset.chart)), 4, f"Preset {key} failed to parse")

        # Binary current-vs-next tracking: starts on C, ignores wrong out-of-song F#m, advances cleanly to G!
        tp = SongTeleprompter(parse_chart("C G Am F"), title="Let It Be", bpm=80.0, min_hold_sec=0.3)
        c_chroma = (1.0, 0.0, 0.0, 0.0, 0.9, 0.0, 0.0, 0.9, 0.0, 0.0, 0.0, 0.0)
        g_chroma = (0.0, 0.0, 0.9, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.9)
        fsharp_min_chroma = (0.0, 0.9, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.9, 0.0, 0.0)

        det_start, _ = tp.update(ChordDetection("C", 0, "maj", 0.9, 0.1, True, 80.0, chroma=c_chroma), now=1.0)
        self.assertEqual(tp.index, 0)
        self.assertEqual(det_start.chord_name, "C")

        # Random out-of-song F#m noise must NEVER play F#m — stays locked on C!
        det_noise, _ = tp.update(ChordDetection("F#m", 6, "min", 0.9, 0.1, True, 80.0, chroma=fsharp_min_chroma), now=1.6)
        self.assertEqual(tp.index, 0)
        self.assertEqual(det_noise.chord_name, "C")

        # Playing G cleanly advances to slot 1 ('G')!
        tp.update(ChordDetection("G", 7, "maj", 0.9, 0.1, False, 80.0, chroma=g_chroma), now=1.8)
        det_g, _ = tp.update(ChordDetection("G", 7, "maj", 0.9, 0.1, False, 80.0, chroma=g_chroma), now=1.9)
        self.assertEqual(tp.index, 1)
        self.assertEqual(det_g.chord_name, "G")

        # Manual step & restart work cleanly.
        tp.step_next(now=2.0)
        self.assertEqual(tp.index, 2)
        tp.step_prev(now=2.1)
        self.assertEqual(tp.index, 1)
        tp.restart(now=2.2)
        self.assertEqual(tp.index, -1)

    def test_in_ui_teleprompter_toggle_and_hotkeys(self) -> None:
        from src.dashboard import render_dashboard, render_teleprompter
        from src.main import LiveControlState

        midi = MidiOutput(dry_run=True)
        analyzer = AudioAnalyzer(sample_rate=44100, tracking_mode="strum_lock")
        acc = Accompanist(style="ballad")
        band = OneManBand(style="ballad")
        trader = RiffTrader()
        looper = ChordLooper()

        ctrl = LiveControlState(
            mode="strum_lock",
            style="ballad",
            voice="piano",
            channel=0,
            gate=0.004,
            feedback_guard=False,
            voice_leading=True,
            include_sevenths=False,
            midi=midi,
            analyzer=analyzer,
            accompanist=acc,
            band=band,
            trader=trader,
            looper=looper,
        )
        self.assertEqual(ctrl.view, "jam")
        self.assertEqual(analyzer.tracking_mode, "strum_lock")

        # Press [T] to enter Teleprompter without any CLI flags!
        ctrl.handle_key("t", now=1.0)
        self.assertEqual(ctrl.view, "teleprompter")
        self.assertEqual(analyzer.tracking_mode, "continuous")
        self.assertEqual(ctrl.preset_key, "let_it_be")

        # Press [A] to cycle starter songs -> Knockin' on Heaven's Door
        ctrl.handle_key("a", now=1.2)
        self.assertEqual(ctrl.preset_key, "knockin")
        self.assertIn("Knockin'", ctrl.teleprompter.title)

        # Press [O] Ensemble, [X] Loop Song, [N] Next, [B] Prev, [S] Style, [E] Dyn Energy
        ctrl.handle_key("o", now=1.3)
        self.assertTrue(ctrl.tp_use_band)
        ctrl.handle_key("x", now=1.4)
        self.assertFalse(ctrl.teleprompter.loop_song)
        ctrl.handle_key("n", now=1.5)
        self.assertEqual(ctrl.teleprompter.index, 0)
        ctrl.handle_key("n", now=1.6)
        self.assertEqual(ctrl.teleprompter.index, 1)
        ctrl.handle_key("b", now=1.7)
        self.assertEqual(ctrl.teleprompter.index, 0)
        ctrl.handle_key("e", now=1.8)
        self.assertTrue(ctrl.dynamic_energy)

        # Press [W] triggers inline custom chart prompt, and load_custom_chart parses it cleanly
        ctrl.handle_key("w", now=1.9)
        self.assertTrue(ctrl.prompt_custom_chart)
        self.assertTrue(ctrl.load_custom_chart("Em C G D", now=2.0))
        self.assertEqual([s.label for s in ctrl.teleprompter.slots], ["Em", "C", "G", "D"])

        # Both Rich UI panels render cleanly with all controls
        dummy = ChordDetection("Em", 4, "min", 0.9, 0.05, False, 84.0)
        p_tp = render_teleprompter(
            ctrl.teleprompter,
            dummy,
            set(),
            "Mic",
            "Dry Run",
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
        )
        p_jam = render_dashboard(dummy, set(), "Mic", "Dry Run", ctrl.style, ctrl.voice)
        self.assertIsNotNone(p_tp)
        self.assertIsNotNone(p_jam)

        # Press [T] again to return cleanly to Free Jam and restore tracking_mode
        ctrl.handle_key("t", now=2.5)
        self.assertEqual(ctrl.view, "jam")
        self.assertEqual(analyzer.tracking_mode, "strum_lock")

    def test_backend_cleanups_teleprompter_silence_adaptive_energy_bpm_and_threadsafe_midi(self) -> None:
        import threading

        # 1. Teleprompter must NOT false-start on stray bump (empty chroma) or ghost-advance repeated bars during silence.
        tp = SongTeleprompter(parse_chart("Am Am C G"), title="Test Repeat", bpm=120.0)
        zero_chroma = (0.0,) * 12
        am_chroma = (1.0, 0.0, 0.0, 0.0, 0.9, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0)  # A(9), C(0), E(4)
        tp.update(ChordDetection(None, None, None, 0.0, 0.002, True, 120.0, chroma=zero_chroma), now=1.0)
        self.assertEqual(tp.index, -1)  # Still waiting for real Am!

        tp.update(ChordDetection("Am", 9, "min", 0.9, 0.08, True, 120.0, chroma=am_chroma), now=1.5)
        self.assertEqual(tp.index, 0)
        # Room hiss (rms=0.001, zero chroma) past 1 bar must NOT ghost-advance Am -> Am!
        tp.update(ChordDetection(None, None, None, 0.0, 0.001, False, 120.0, chroma=zero_chroma), now=5.0)
        self.assertEqual(tp.index, 0)

        # 2. Adaptive EnergyTracker works on a quiet laptop mic (0.008 soft -> 0.028 loud hits CHORUS!).
        from src.accompanist import EnergyTracker

        quiet_tracker = EnergyTracker()
        quiet_tracker.hold_up_sec = 0.2
        quiet_tracker.hold_down_sec = 0.2
        t = 1.0
        for _ in range(30):
            quiet_tracker.update(0.008, t)
            t += 0.05
        self.assertEqual(quiet_tracker.tier, "verse")
        for _ in range(30):
            quiet_tracker.update(0.028, t)
            t += 0.05
        self.assertEqual(quiet_tracker.tier, "chorus")

        # 3. BPM outlier rejection & smoothing ignores a stray double-scrape.
        analyzer = AudioAnalyzer(sample_rate=44100)
        for ts in (1.0, 1.75, 2.50, 3.25):  # 80 BPM
            analyzer._strum_times.append(ts)
            analyzer._estimate_bpm(update_smoothing=True)
        stable_bpm = analyzer._estimate_bpm()
        self.assertIsNotNone(stable_bpm)
        assert stable_bpm is not None
        self.assertAlmostEqual(stable_bpm, 80.0, delta=2.0)
        # Stray fast scrape (+0.26s) must not double the BPM!
        analyzer._strum_times.append(3.51)
        after_outlier = analyzer._estimate_bpm(update_smoothing=True)
        self.assertIsNotNone(after_outlier)
        assert after_outlier is not None
        self.assertLess(abs(after_outlier - 80.0), 15.0)

        # 4. Thread-safe MidiOutput handles concurrent access cleanly.
        with MidiOutput(dry_run=True) as midi:
            errors: list[Exception] = []

            def worker(base: int) -> None:
                try:
                    for i in range(40):
                        midi.note_on(base + (i % 5), velocity=70)
                        midi.note_off(base + (i % 5))
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=worker, args=(60 + t_i * 5,)) for t_i in range(4)]
            for th in threads:
                th.start()
            for th in threads:
                th.join()
            self.assertEqual(errors, [])
            midi.all_notes_off()
            self.assertEqual(len(midi.active_notes), 0)

    def test_sequencer_midi_export_and_guitar_listen_session(self) -> None:
        import tempfile
        import time
        from pathlib import Path
        import mido
        from src.bridge import GuitarListenSession
        from src.sequencer import BackgroundSequencer, export_midi_file, parse_note_to_midi

        # Note parser supports names, sharps, flats, and ints.
        self.assertEqual(parse_note_to_midi("C4"), 60)
        self.assertEqual(parse_note_to_midi("F#3"), 54)
        self.assertEqual(parse_note_to_midi("Bb4"), 70)
        self.assertEqual(parse_note_to_midi(64), 64)

        with MidiOutput(dry_run=True) as midi:
            seq = BackgroundSequencer(midi)

            res_chord = seq.play_chord("Am", duration_beats=0.5, bpm=200.0, blocking=True)
            self.assertEqual(res_chord["chord"], "Am")
            self.assertFalse(seq.is_playing)

            res_prog = seq.play_progression("C G", bpm=200.0, style="ballad", bars_per_chord=0.25, one_man_band=True)
            self.assertEqual(res_prog["chords"], ["C", "G"])
            time.sleep(0.08)
            seq.stop()
            self.assertFalse(seq.is_playing)
            self.assertEqual(len(midi.active_notes), 0)

            res_arr = seq.play_arrangement(
                notes=[
                    {"note": "E4", "start_beat": 0.0, "duration_beats": 0.25, "velocity": 85},
                    {"note": "G4", "start_beat": 0.25, "duration_beats": 0.25, "velocity": 85},
                ],
                bpm=220.0,
                title="Mini Riff",
            )
            self.assertEqual(res_arr["note_count"], 2)
            time.sleep(0.06)
            seq.stop()
            self.assertEqual(len(midi.active_notes), 0)

        # Export .mid file and confirm mido reads back note_on messages.
        with tempfile.TemporaryDirectory() as tmp:
            mid_path = export_midi_file(Path(tmp) / "test_ai.mid", bpm=100.0, chords="C G Am F", bars_per_chord=1.0)
            self.assertTrue(mid_path.exists())
            parsed = mido.MidiFile(str(mid_path))
            note_ons = [m for m in parsed.tracks[0] if m.type == "note_on"]
            self.assertGreaterEqual(len(note_ons), 12)

        # GuitarListenSession summarizes chords, riff notes, BPM, and energy cleanly.
        sess = GuitarListenSession(duration_sec=1.0, start_time=10.0)
        sess.record(ChordDetection("C", 0, "maj", 0.9, 0.05, True, 92.0, detected_midi=60), now=10.2)
        sess.record(ChordDetection("G", 7, "maj", 0.88, 0.06, True, 92.0, detected_midi=67), now=10.7)
        done = sess.record(ChordDetection("G", 7, "maj", 0.9, 0.06, False, 92.0, detected_midi=67), now=11.1)
        self.assertTrue(done)
        summary = sess.wait_result(timeout=0.5)
        self.assertEqual(summary["chord_progression"], "C -> G")
        self.assertEqual(summary["estimated_bpm"], 92.0)
        self.assertEqual([n["note"] for n in summary["riff_notes"]], ["C4", "G4"])

    def test_local_bridge_and_ai_studio_view(self) -> None:
        import json
        import tempfile
        import urllib.request
        from src.bridge import LocalBridgeServer
        from src.dashboard import render_ai_studio
        from src.main import LiveControlState

        with tempfile.TemporaryDirectory() as tmp_songs, MidiOutput(dry_run=True) as midi:
            analyzer = AudioAnalyzer(sample_rate=44100)
            ctrl = LiveControlState(
                mode="strum_lock",
                style="ballad",
                voice="piano",
                channel=0,
                gate=0.004,
                feedback_guard=False,
                voice_leading=True,
                include_sevenths=False,
                midi=midi,
                analyzer=analyzer,
                accompanist=Accompanist(style="ballad"),
                band=OneManBand(style="ballad"),
                trader=RiffTrader(),
                looper=ChordLooper(),
                songs_dir=tmp_songs,
            )
            bridge = LocalBridgeServer(ctrl.dispatch_bridge, port=0)
            self.assertTrue(bridge.start())
            try:
                # 1. GET /health & /status
                with urllib.request.urlopen(f"{bridge.url}/health", timeout=2.0) as r:
                    self.assertTrue(json.loads(r.read().decode())["ok"])
                with urllib.request.urlopen(f"{bridge.url}/status", timeout=2.0) as r:
                    st = json.loads(r.read().decode())
                    self.assertTrue(st["ok"])
                    self.assertEqual(st["data"]["view"], "jam")

                def post(path: str, payload: dict) -> dict:
                    req = urllib.request.Request(
                        f"{bridge.url}/{path}",
                        data=json.dumps(payload).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=2.0) as resp:
                        return json.loads(resp.read().decode())

                # 2. POST /play_chord flips UI into AI Studio!
                res_play = post("play_chord", {"chord": "Em", "duration_beats": 4.0, "bpm": 120.0})
                self.assertTrue(res_play["ok"])
                self.assertEqual(ctrl.view, "ai_studio")

                # Render AI Studio panel cleanly.
                panel = render_ai_studio(
                    ctrl.sequencer.status(),
                    ChordDetection(None, None, None, 0.0, 0.03, False, None),
                    midi.active_notes,
                    "Mic",
                    midi.port_name,
                    ctrl.voice,
                    channel=ctrl.channel + 1,
                    has_loaded_track=ctrl.sequencer.has_last_playback,
                    bridge_url=bridge.url,
                    last_ai_command=ctrl.last_ai_command,
                )
                self.assertIsNotNone(panel)

                # 3. [Space] stops AI playback, [Space] again replays last loaded track without re-prompting!
                ctrl.handle_key(" ", now=1.5)
                self.assertFalse(ctrl.sequencer.is_playing)
                self.assertTrue(ctrl.sequencer.has_last_playback)
                ctrl.handle_key(" ", now=1.6)
                self.assertTrue(ctrl.sequencer.is_playing)

                # [L] toggles loop ON/OFF; [S] saves track to songs/; [N]/[B] browse saved songs; hidden [G] ignored.
                prev_gate = ctrl.gate
                ctrl.handle_key("g", now=1.65)
                self.assertEqual(ctrl.gate, prev_gate)
                ctrl.handle_key("l", now=1.7)
                self.assertTrue(ctrl.sequencer.status().loop)

                ctrl.handle_key("s", now=1.75)
                self.assertEqual(len(ctrl._saved_songs), 1)
                self.assertTrue(ctrl._saved_songs[0].exists())

                lib_res = post("list_saved_songs", {})
                self.assertTrue(lib_res["ok"])
                self.assertEqual(lib_res["data"]["count"], 1)

                # Browse with [N] loads saved .mid cleanly ready for [Space] playback!
                ctrl.handle_key("n", now=1.8)
                self.assertFalse(ctrl.sequencer.is_playing)
                self.assertTrue(ctrl.sequencer.has_last_playback)
                ctrl.handle_key(" ", now=1.85)
                self.assertTrue(ctrl.sequencer.is_playing)

                # POST /stop halts AI sequencer.
                res_stop = post("stop", {})
                self.assertTrue(res_stop["ok"])
                self.assertFalse(ctrl.sequencer.is_playing)

                # 4. POST /load_teleprompter loads chart and switches UI to Teleprompter!
                res_tp = post("load_teleprompter", {"title": "AI Indie Jam", "chart": "Em C G D", "bpm": 88, "one_man_band": True})
                self.assertTrue(res_tp["ok"])
                self.assertEqual(ctrl.view, "teleprompter")
                self.assertTrue(ctrl.tp_use_band)
                self.assertEqual([s.label for s in ctrl.teleprompter.slots], ["Em", "C", "G", "D"])

                # 5. Hotkey [I] toggles AI Studio <-> Free Jam cleanly.
                ctrl.handle_key("i", now=2.0)
                self.assertEqual(ctrl.view, "ai_studio")
                ctrl.handle_key("i", now=2.1)
                self.assertEqual(ctrl.view, "jam")
            finally:
                ctrl.sequencer.stop()
                bridge.stop()

    def test_mcp_server_registration_standalone_and_attached_modes(self) -> None:
        import tempfile
        from pathlib import Path
        from src.bridge import LocalBridgeServer
        from src.main import LiveControlState
        from src.mcp_server import SixthSenseBackend, create_mcp_server

        # 1. Verify all 10 MCP tools are registered cleanly on MCPServer.
        import asyncio

        standalone_be = SixthSenseBackend(dry_run=True, allow_bridge=False)
        try:
            server = create_mcp_server(standalone_be)
            tool_names = {t.name for t in asyncio.run(server.list_tools())}
            expected = {
                "get_status",
                "configure_rig",
                "play_chord",
                "play_progression",
                "play_arrangement",
                "play_midi_file",
                "stop_playback",
                "listen_to_guitar",
                "load_teleprompter_song",
                "control_teleprompter",
                "export_midi",
                "list_saved_songs",
            }
            self.assertEqual(tool_names, expected)

            # 2. Standalone Mode end-to-end tool dispatch (with wait=True for call-and-response).
            st = standalone_be.dispatch("status")
            self.assertEqual(st["backend_mode"], "standalone")

            cfg = standalone_be.dispatch("configure", {"voice": "electric_piano", "channel": 4, "style": "arpeggio"})
            self.assertEqual(cfg["voice"], "electric_piano")
            self.assertEqual(cfg["channel"], 4)
            self.assertEqual(cfg["style"], "arpeggio")

            c_res = standalone_be.dispatch("play_chord", {"chord": "Em", "duration_beats": 0.25, "bpm": 200.0, "wait": True})
            self.assertEqual(c_res["chord"], "Em")
            self.assertEqual(c_res["backend_mode"], "standalone")

            p_res = standalone_be.dispatch(
                "play_progression",
                {"chords": "Am G", "bpm": 200.0, "bars_per_chord": 0.25, "wait": True},
            )
            self.assertEqual(p_res["chords"], ["Am", "G"])

            a_res = standalone_be.dispatch(
                "play_arrangement",
                {
                    "notes": [{"note": "A4", "start_beat": 0.0, "duration_beats": 0.25}],
                    "bpm": 220.0,
                    "title": "Test Reply",
                    "wait": True,
                },
            )
            self.assertEqual(a_res["note_count"], 1)

            with tempfile.TemporaryDirectory() as tmp:
                mid_file = str(Path(tmp) / "mcp_out.mid")
                exp = standalone_be.dispatch(
                    "export_midi",
                    {"output_path": mid_file, "chords": "C G", "bpm": 220.0, "bars_per_chord": 0.25},
                )
                self.assertTrue(Path(exp["saved_path"]).exists())

                # Play full .mid file directly via play_midi_file MCP tool!
                mf_res = standalone_be.dispatch(
                    "play_midi_file",
                    {"path": mid_file, "title": "Exported Jam", "tempo_scale": 2.0, "wait": True},
                )
                self.assertEqual(mf_res["title"], "Exported Jam")
                self.assertGreaterEqual(mf_res["note_count"], 6)
        finally:
            standalone_be.close()

        # 3. Attached Mode: SixthSenseBackend auto-detects running LocalBridgeServer!
        with MidiOutput(dry_run=True) as midi:
            ctrl = LiveControlState(
                mode="strum_lock",
                style="ballad",
                voice="piano",
                channel=0,
                gate=0.004,
                feedback_guard=False,
                voice_leading=True,
                include_sevenths=False,
                midi=midi,
                analyzer=AudioAnalyzer(sample_rate=44100),
                accompanist=Accompanist(style="ballad"),
                band=OneManBand(style="ballad"),
                trader=RiffTrader(),
                looper=ChordLooper(),
            )
            bridge = LocalBridgeServer(ctrl.dispatch_bridge, port=0)
            self.assertTrue(bridge.start())
            attached_be = SixthSenseBackend(bridge_port=bridge.port, dry_run=True, allow_bridge=True)
            try:
                st_att = attached_be.dispatch("status")
                self.assertEqual(st_att["backend_mode"], "attached_ui")
                self.assertEqual(st_att["view"], "jam")

                attached_be.dispatch("play_chord", {"chord": "G", "duration_beats": 0.25, "bpm": 200.0, "wait": True})
                self.assertEqual(ctrl.view, "ai_studio")

                attached_be.dispatch("load_teleprompter", {"title": "AI Song", "chart": "G D Em C", "bpm": 86})
                self.assertEqual(ctrl.view, "teleprompter")
                self.assertEqual([s.label for s in ctrl.teleprompter.slots], ["G", "D", "Em", "C"])
            finally:
                attached_be.close()
                ctrl.sequencer.stop()
                bridge.stop()

    def test_compact_notes_sections_and_live_append_stitching(self) -> None:
        from src.sequencer import BackgroundSequencer, expand_arrangement_notes

        # 1. Compact array notes + reusable sections/order expand cleanly!
        expanded, total_b = expand_arrangement_notes(
            sections={
                "verse": {"beats": 4, "notes": [["C4", 0.0, 1.0, 80], ["E4", 1.0, 1.0, 82]]},
                "chorus": [["G4", 0.0, 2.0, 90]],
            },
            order=["verse", "chorus", "verse"],
        )
        self.assertEqual(len(expanded), 5)
        self.assertEqual(total_b, 10.0)
        self.assertEqual(expanded[2]["start_beat"], 4.0)  # chorus starts right after 4-beat verse
        self.assertEqual(expanded[3]["start_beat"], 6.0)  # second verse starts right after 2-beat chorus

        # 2. Live append=True stitches Part 2 onto running Part 1 with zero gap and updates replay_last!
        with MidiOutput(dry_run=True) as midi:
            seq = BackgroundSequencer(midi)
            r1 = seq.play_arrangement(
                notes=[["C4", 0.0, 4.0, 80]],
                bpm=120.0,
                title="Long Song",
            )
            self.assertEqual(r1["total_beats"], 4.0)
            r2 = seq.play_arrangement(
                notes=[["G4", 0.0, 4.0, 85]],
                bpm=120.0,
                title="Long Song",
                append=True,
            )
            self.assertTrue(r2["stitched_live"])
            self.assertEqual(r2["note_count"], 2)
            self.assertEqual(r2["total_beats"], 8.0)
            self.assertEqual(seq.status().total_beats, 8.0)
            seq.stop()
            # Replaying via replay_last() plays the FULL stitched 8-beat song!
            replayed = seq.replay_last()
            self.assertIsNotNone(replayed)
            assert replayed is not None
            self.assertEqual(replayed["note_count"], 2)
            self.assertEqual(replayed["total_beats"], 8.0)
            seq.stop()

    def test_quoted_channel_voices_aliases_error_surfacing_and_midi_trim(self) -> None:
        from pathlib import Path
        import tempfile
        import mido
        from rich.console import Console
        from src.dashboard import render_ai_studio
        from src.midi_out import parse_midi_channel, parse_voice_program
        from src.sequencer import BackgroundSequencer, SequencerStatus

        # 1. Resilient channel & voice parsers handle quoted keys, prefixes, GM aliases, and unknown names.
        self.assertEqual(parse_midi_channel('"1"'), 0)
        self.assertEqual(parse_midi_channel("ch2"), 1)
        self.assertEqual(parse_midi_channel("Channel 10"), 9)
        self.assertEqual(parse_voice_program("acoustic_grand_piano"), 0)
        self.assertEqual(parse_voice_program('"4"'), 4)
        self.assertIsNone(parse_voice_program("drums"))
        self.assertEqual(parse_voice_program("made_up_synth_xyz"), 80)
        self.assertIsNone(parse_voice_program("totally_unknown_xyz"))

        # 2. Exact regression for `channel_voices={'"1"': ...}` + `[S]` save_last() never crashes background thread!
        with MidiOutput(dry_run=True) as midi:
            seq = BackgroundSequencer(midi)
            res = seq.play_arrangement(
                notes=[["C4", 0.0, 0.25, 85, '"1"'], ["E4", 0.0, 0.25, 82, "ch2"]],
                bpm=220.0,
                title="Quoted Channels Regression",
                voice="acoustic_grand_piano",
                channel_voices={'"1"': "grand_piano", "ch2": "electric_bass", "10": "drums", "bad": "unknown"},
                wait=True,
            )
            self.assertEqual(res["note_count"], 2)
            st = seq.status()
            self.assertIsNone(st.last_error)
            self.assertEqual(st.current_beat, st.total_beats)

            with tempfile.TemporaryDirectory() as tmp:
                saved = seq.save_last(songs_dir=tmp)
                self.assertTrue(saved.exists())

                # 3. Leading silence (>0.25s) in .mid files is trimmed so playback starts immediately.
                lead_mid = Path(tmp) / "leading_silence.mid"
                mf = mido.MidiFile(ticks_per_beat=480)
                tr = mido.MidiTrack()
                mf.tracks.append(tr)
                tr.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(120), time=0))
                tr.append(mido.Message("note_on", note=60, velocity=80, time=4800))  # 5.0s dead silence!
                tr.append(mido.Message("note_off", note=60, velocity=0, time=240))  # 0.25s note
                tr.append(mido.MetaMessage("end_of_track", time=0))
                mf.save(str(lead_mid))

                trimmed = seq.play_midi_file(lead_mid, wait=True)
                self.assertLess(trimmed["duration_sec"], 1.5)
                self.assertIsNone(seq.status().last_error)
            seq.stop()

        # 4. Fixed-height AI Studio renders errors cleanly without wrapping even with 12 active notes at width=80.
        console = Console(width=80, record=True)
        err_status = SequencerStatus(
            playing=False,
            kind="idle",
            title="Broken Track",
            bpm=100.0,
            loop=False,
            current_beat=0.0,
            total_beats=16.0,
            last_error="RuntimeError: MIDI device unplugged",
        )
        panel_empty = render_ai_studio(
            err_status,
            ChordDetection(None, None, None, 0.0, 0.0, False, None),
            set(),
            "Very Long Wireless Headset Microphone Name (WASAPI)",
            "CASIO USB-MIDI 1",
            "piano",
            last_ai_command="play_arrangement(A Very Long Song Title That Could Otherwise Wrap)",
        )
        panel_full = render_ai_studio(
            err_status,
            ChordDetection(None, None, None, 0.0, 0.0, False, None),
            set(range(48, 66)),  # 18 simultaneous notes!
            "Very Long Wireless Headset Microphone Name (WASAPI)",
            "CASIO USB-MIDI 1",
            "piano",
            last_ai_command="play_arrangement(A Very Long Song Title That Could Otherwise Wrap)",
        )
        lines_empty = len(list(console.render_lines(panel_empty)))
        lines_full = len(list(console.render_lines(panel_full)))
        self.assertEqual(lines_empty, lines_full)
        console.print(panel_full)
        self.assertIn("Playback error:", console.export_text())

    def test_flicker_free_vt100_line_diff_screen(self) -> None:
        import io
        from rich.console import Console
        from src.dashboard import FlickerFreeScreen, render_ai_studio
        from src.sequencer import SequencerStatus

        stream = io.StringIO()
        console = Console(file=io.StringIO(), width=90, height=30)
        size = [90, 30]
        det = ChordDetection(None, None, None, 0.0, 0.0, False, None)

        p1 = render_ai_studio(
            SequencerStatus(True, "arrangement", "Moonlight", 100.0, False, 4.0, 16.0, elapsed_sec=2.4, total_sec=9.6, progress=0.25),
            det,
            {60, 64, 67},
            "USB Mic",
            "CASIO USB-MIDI 1",
            "piano",
        )
        p2 = render_ai_studio(
            SequencerStatus(True, "arrangement", "Moonlight", 100.0, False, 8.0, 16.0, elapsed_sec=4.8, total_sec=9.6, progress=0.50),
            det,
            {62, 65, 69},
            "USB Mic",
            "CASIO USB-MIDI 1",
            "piano",
        )

        with FlickerFreeScreen(p1, console=console, stream=stream, use_vt=True, size_provider=lambda: (size[0], size[1])) as scr:
            self.assertTrue(scr.using_vt)
            init_out = stream.getvalue()
            self.assertIn("\x1b[?1049h", init_out)  # Alternate screen entered
            self.assertIn("\x1b[?25l", init_out)    # Cursor hidden
            self.assertIn("\x1b[?2026h", init_out)  # Synchronized update begin
            self.assertIn("\x1b[?2026l", init_out)  # Synchronized update end

            # Identical frame writes ZERO bytes (no idle redraw flicker!).
            pos_before_noop = stream.tell()
            scr.update(p1, refresh=True)
            self.assertEqual(stream.tell(), pos_before_noop)

            # Updating progress + active notes writes ONLY the changed rows (far fewer than full panel!).
            pos_before_diff = stream.tell()
            scr.update(p2, refresh=True)
            diff_out = stream.getvalue()[pos_before_diff:]
            self.assertIn("\x1b[?2026h", diff_out)
            self.assertNotIn("\x1b[2J", diff_out)  # Never wipes screen between frames!
            # Static title border (row 1) and Quit control row should NOT be re-emitted!
            self.assertNotIn("\x1b[1;1H", diff_out)
            self.assertNotIn("Exit cleanly", diff_out)
            self.assertIn("D4, F4, A4", diff_out)

            # Terminal resize cleanly triggers full repaint at new width.
            size[0] = 100
            pos_before_resize = stream.tell()
            scr.update(p2, refresh=True)
            resize_out = stream.getvalue()[pos_before_resize:]
            self.assertIn("\x1b[2J", resize_out)
            self.assertIn("\x1b[1;1H", resize_out)

        # Exiting restores cursor and leaves alternate screen cleanly.
        final_out = stream.getvalue()
        self.assertTrue(final_out.endswith("\x1b[0m\x1b[?25h\x1b[?1049l"))


if __name__ == "__main__":
    unittest.main()
