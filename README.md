# SixthSense

**SixthSense** is a real-time guitar-to-piano accompaniment engine in Python. It listens to your guitar over a microphone or audio interface, detects chords, strums, and tempo in real time, and drives automated piano accompaniment over USB-MIDI (built for the **Casio Casiotone CT-S100**, and compatible with any class-compliant USB-MIDI keyboard).

## Features
- **Live Audio-to-Chord & Strum Detection:** Real-time chromagram chord matching + onset/BPM tracking (`src/analyzer.py`).
- **Multiple Accompaniment Styles:** `sustained`, `ballad`, `arpeggio`, and `bass` (`src/accompanist.py`).
- **Safe USB-MIDI Output:** Auto-detects `CASIO USB-MIDI`, supports voice switching, and cleans up all notes on exit (`src/midi_out.py`).
- **Terminal Studio Dashboard:** Live chord, confidence, input level meter, BPM, and sounding notes via `rich` (`src/dashboard.py`).
- **Offline `.wav` & Dry-Run Modes:** Test and tune chord detection on recorded `.wav` clips without plugging in hardware.

## Quick Start

```powershell
# Activate the virtual environment
.\.venv\Scripts\Activate.ps1

# List available audio inputs and MIDI outputs
python -m src.main --list-devices

# Test your CT-S100 connection (plays a short C-G-Am-F progression)
python -m src.main --test-midi

# Start live guitar accompaniment
python -m src.main --style ballad --voice piano

# Test offline with a .wav recording (no MIDI hardware needed with --dry-run)
python -m src.main --wav path\to\guitar.wav --dry-run
```
