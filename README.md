# SixthSense

**SixthSense** is a real-time guitar-to-piano accompaniment engine written in Python. It listens to your guitar through a microphone or USB audio interface, detects chords, strums, and tempo in real time, and sends automated piano accompaniment over USB-MIDI to a **Casio Casiotone CT-S100** (or any class-compliant USB-MIDI keyboard).

![SixthSense Terminal Dashboard](docs/dashboard-preview.svg)

---

## How It Works

SixthSense processes audio in small chunks (`2048` samples at `44.1 kHz`, ~46 ms) through a modular four-stage pipeline:

```mermaid
flowchart LR
    A["Guitar Audio<br/>(Mic / Interface / WAV)"] --> B["Audio Input<br/>src/audio_in.py"]
    B --> C["Analyzer<br/>src/analyzer.py"]
    C -->|"Chord + Strum + BPM"| D["Accompanist<br/>src/accompanist.py"]
    D -->|"MIDI Note On/Off"| E["MIDI Output<br/>src/midi_out.py"]
    E --> F["Casio CT-S100<br/>(CASIO USB-MIDI)"]
    C --> G["Terminal UI<br/>src/dashboard.py"]
    E --> G
```

### 1. Audio Capture (`src/audio_in.py`)
* **Live Mode (`LiveAudioStream`):** Captures mono `float32` audio from your selected microphone or audio interface using `sounddevice`. If the consumer ever falls behind, older frames are dropped so latency stays low.
* **Offline Mode (`WavAudioStream`):** Streams a `.wav` file chunk-by-chunk (at real-time speed or full speed with `--fast`) so you can test and tune chord detection without re-playing your guitar.

### 2. Real-Time DSP Analysis (`src/analyzer.py`)
* **Rolling FFT Window:** Incoming chunks feed an `8192`-sample rolling buffer (~186 ms) multiplied by a Hann window, giving ~5.4 Hz frequency resolution to separate notes down to low guitar E2 (`82.4 Hz`).
* **12-Bin Chromagram:** FFT magnitudes in the guitar range (`75 Hz – 1200 Hz`) are mapped to the 12 pitch classes (`C` through `B`) and smoothed exponentially (faster attack on strums, smooth decay while ringing).
* **Chord Template Matching:** The normalized chromagram is scored against Major, Minor, and Dominant 7th templates across all 12 roots, with root weighting and frame-stability hysteresis so chords don't flicker.
* **Strum & Tempo Tracking:** Sudden RMS energy jumps (with a `160 ms` cooldown) register as strums. Median inter-strum intervals estimate your live BPM (clamped to `60–170 BPM`).

### 3. Accompaniment Engine (`src/accompanist.py`)
Translates the detected chord, strum, and BPM into piano voicings (warm bass root in `G2–G3` + triad/7th in `C4+`) using one of four styles:

| Style | Behavior |
| :--- | :--- |
| `sustained` | Plays and holds the bass root + chord voicing until the chord changes. |
| `ballad` | Plays bass + chord on beat 1 and gentle chord pulses on subsequent beats/strums. |
| `arpeggio` | Cycles through `[bass, root, 3rd, 5th, octave]` on eighth-note subdivisions. |
| `bass` | Alternates root and fifth bass notes in time with the beat. |

If the guitar goes silent for longer than the timeout (`1.4s`), all active piano notes are automatically silenced.

### 4. Safe USB-MIDI Output (`src/midi_out.py`)
* Automatically detects `CASIO USB-MIDI` (or lets you pick any port with `--midi-port`).
* Supports General MIDI voice switching (`piano`, `bright_piano`, `electric_piano`, `harpsichord`, `organ`, `strings`, `pad`).
* Tracks every sounding note and sends `note_off` + MIDI **All Notes Off (CC 123)** on exit (`Ctrl+C`), so notes never get stuck ringing.

---

## Hardware Setup (Casio CT-S100)

1. Connect the **USB Micro-B** port on the back of the CT-S100 to your Windows PC using a **data-capable** USB cable (avoid charging-only cables).
2. Turn the CT-S100 on and ensure none of the built-in Song Bank demos are playing (the keyboard disables USB-MIDI while a built-in song is active).
3. **Avoid speaker feedback:** If you are using a room microphone instead of a direct guitar cable/audio interface, **plug headphones into the CT-S100** so the mic doesn't hear the piano speakers and confuse the chord detector.

---

## Installation & Usage

```powershell
# 1. Create and activate virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install dependencies
pip install -r requirements.txt
```

### Common Commands

```powershell
# List available audio input devices and MIDI output ports
python -m src.main --list-devices

# Verify your CT-S100 connection (plays a C - G - Am - F progression)
python -m src.main --test-midi

# Start live guitar-to-piano accompaniment
python -m src.main --style ballad --voice piano

# Test offline with a .wav recording (no MIDI keyboard needed with --dry-run)
python -m src.main --wav path\to\guitar.wav --dry-run
```

### CLI Options

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--list-devices` | `False` | Print available audio input devices and MIDI output ports. |
| `--test-midi` | `False` | Play a `C – G – Am – F` test progression on MIDI output. |
| `--wav PATH` | `None` | Read guitar audio from a `.wav` file instead of a live mic. |
| `--fast` | `False` | Process `--wav` as fast as possible without real-time sleep. |
| `--audio-device ID` | Default | Audio input device index or name. |
| `--midi-port NAME` | Auto (`Casio`) | MIDI output port name. |
| `--style STYLE` | `ballad` | Accompaniment style: `sustained`, `ballad`, `arpeggio`, `bass`. |
| `--voice VOICE` | `piano` | MIDI voice: `piano`, `bright_piano`, `electric_piano`, `harpsichord`, `organ`, `strings`, `pad`. |
| `--dry-run` | `False` | Run without opening a physical MIDI output port. |
| `--no-ui` | `False` | Print plain text chord updates instead of the Rich terminal dashboard. |

---

## Running Tests

```powershell
python -m unittest discover -s tests -v
```

Tests verify MIDI helper utilities, synthesized chord detection (`C`, `G`, `Am`, `F`), silence handling, and all four accompaniment styles.
