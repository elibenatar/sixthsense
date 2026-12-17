# Casiotone CT-S100 Live Accompanist

A modular Python application that listens to live guitar audio, detects chords and tempo, and sends automated piano accompaniment to a **Casio Casiotone CT-S100** over USB-MIDI.

## Project Structure

- `src/midi_out.py` — USB-MIDI output interface (`CASIO USB-MIDI`) and safe note cleanup.
- `src/audio_in.py` — Live microphone/interface capture and `.wav` file playback for offline testing.
- `src/analyzer.py` — Real-time pitch, chord, and strum/onset detection.
- `src/accompanist.py` — Musical accompaniment engine (voicings, arpeggios, basslines).
- `src/main.py` — Main application loop and CLI entry point.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```
