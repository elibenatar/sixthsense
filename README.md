# SixthSense

**SixthSense** is a real-time guitar-to-piano accompaniment engine written in Python. It listens to your guitar through a microphone or USB audio interface, detects chords, strums, riffs, and tempo in real time, and sends automated piano accompaniment over USB-MIDI to a **Casio Casiotone CT-S100** (or any class-compliant USB-MIDI keyboard).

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
* **Rolling FFT Window:** Incoming chunks feed a `4096`-sample rolling buffer (~93 ms) multiplied by a Hann window, with dB-domain dynamic noise-floor rejection and local peak picking using parabolic frequency interpolation.
* **12-Bin Chromagram + Bass-Root Boost:** Spectral peaks in the guitar range (`75 Hz – 1400 Hz`) are mapped to the 12 pitch classes (`C` through `B`), with time-normalized smoothing, an out-of-chord penalty, and bass-root weighting (`75 – 230 Hz`).
* **Tracking Modes & Anti-Flicker:** Supports `strum_lock` (locks between strums), `individual` (blocks strum jumps for fingerpicking), and `continuous`—with post-strum settle delay, hysteresis stickiness, and optional `--feedback-guard` for open speakers.
* **Monophonic Pitch & Tempo Tracking:** Extracts fundamental pitch for Call-and-Response **Trade Riffs**, and estimates live BPM from recent strum intervals (`60–170 BPM`).

### 3. Accompaniment Engine, Trade Riffs & Looper (`src/accompanist.py`, `src/riff_trader.py`)
Translates detected chords into **voice-led**, **humanized** piano inversions (with subtle chord micro-roll, top-voice emphasis, velocity variation, and smart syncopated **MIDI Sustain Pedal `CC 64`** that clears cleanly on every chord change) across **8 styles**:

| Style | Behavior |
| :--- | :--- |
| `sustained` | Plays and holds the bass root + chord voicing until the chord changes. |
| `ballad` | Plays bass + chord on beat 1 and gentle chord pulses on subsequent beats/strums. |
| `arpeggio` | Cycles through `[bass, ...voicing, top+octave]` on eighth-note subdivisions. |
| `bass` | Alternates root and fifth bass notes in time with the beat. |
| `reggae_skank` | Crisp staccato off-beat chord chops with deep bass hits on beat 1. |
| `blues_shuffle` | Swung 60/40 boogie (`Root+5th → Root+6th`) with honky-tonk chord stabs. |
| `alberti` | Rolling `Root → 5th → 3rd → 5th` pop/classical eighth-note pattern. |
| `coldplay_pulse` | Driving eighth-note chord pulses with dynamic accents on beats 1 and 3. |

**Interactive Jam Modes (`--mode`, Teleprompter & AI Studio):**
* **AI Studio & MCP Bandmate (`[I]` in UI, `--ai-studio`, `--mcp`):** Connect any MCP-compatible AI client (Antigravity, Claude Desktop, Cursor) to your USB-MIDI keyboard and guitar! The AI can invent and loop chord progressions, perform two-handed polyphonic songs, listen to your guitar for a few seconds and immediately back you up, push custom charts into Teleprompter, or export `.mid` files.
* **Song-Sheet Teleprompter (`[T]` in UI, or `--preset` / `--song` / `--song-file`):** Press **`[T]`** anytime from the main dashboard (no CLI flags required!) to open the dedicated music-stand view (`PREVIOUS | CURRENT CHORD | NEXT UP ->`). Cycle built-in starter songs with **`[A]`**, type/paste a custom chord chart live with **`[W]`**, and toggle Solo Piano / One Man Band with **`[O]`**. SixthSense listens to your guitar **only** to decide whether you are still on the current bar or have moved to the next chord—so it advances bar-by-bar at your exact speed and **never plays a wrong chord**.
* **One Man Band (`one_man_band`):** Drives 3 instruments simultaneously on your keyboard — **Keys/Chords** (Ch 1), **Acoustic Bass** (Ch 2), and **Drums** (Ch 10: kick on 1 & 3, snare on 2 & 4, hi-hat on 8ths, plus reggae one-drop / blues shuffle / rock variations synced to your style!).
* **Call-and-Response Trade Riffs (`trade_mirror`, `trade_harmony`, `trade_answer`):** Play a short guitar riff and pause (~0.45s)—SixthSense hands off to the piano to echo it back, harmonize it a 3rd above, or answer with a minor-pentatonic phrase.
* **Teach & Solo Looper (`teach_loop`):** Strum 4 chords to teach the progression + tempo, then solo freely on guitar while the keyboard loops your backing track.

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

# Start the dedicated Song-Sheet Smart Teleprompter with a built-in song or custom chart
python -m src.main --preset let_it_be
python -m src.main --song "C G Am F | C G F C" --mode one_man_band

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
| `--channel 1..16` | `1` | MIDI channel (`1–16`). |
| `--style STYLE` | `ballad` | Accompaniment style: `sustained`, `ballad`, `arpeggio`, `bass`, `reggae_skank`, `blues_shuffle`, `alberti`, `coldplay_pulse`. |
| `--mode MODE` | `strum_lock` | Jam/tracking mode: `strum_lock`, `individual`, `continuous`, `one_man_band`, `trade_mirror`, `trade_harmony`, `trade_answer`, `teach_loop`. |
| `--voice VOICE` | `piano` | MIDI voice: `keep` (preserve keyboard panel voice), `piano`, `bright_piano`, `electric_piano`, `harpsichord`, `organ`, `strings`, `pad`. |
| `--gate FLOAT` | `0.004` | Mic noise gate RMS threshold. |
| `--feedback-guard` | `False` | Enable open-speaker feedback guard (attack blanking + softened-on-strum self-note attenuation). |
| `--sevenths` | `False` | Include dominant 7th chords (default: Major/Minor triads only). |
| `--no-voice-leading` | `False` | Disable smooth chord inversion voice leading. |
| `--no-humanize` | `False` | Disable chord micro-roll and velocity humanization. |
| `--no-sustain` | `False` | Disable automatic MIDI Sustain Pedal (`CC 64`). |
| `--dynamic-energy` | `False` | Enable Dynamic Energy Following (soft Verse strings -> normal Build -> loud Chorus `coldplay_pulse` + octaves). |
| `--preset KEY` | `None` | Launch dedicated **Song-Sheet Teleprompter** with a starter song (`let_it_be`, `knockin`, `zombie`, `wagon_wheel`, `rising_sun`, `blues_e`). |
| `--song CHART` | `None` | Launch dedicated **Song-Sheet Teleprompter** with an inline chord chart (e.g. `"C G Am F | C G F C"`). |
| `--song-file PATH` | `None` | Launch dedicated **Song-Sheet Teleprompter** from a `.txt` chord-chart file. |
| `--ai-studio` | `False` | Launch directly into the **AI Studio** (MCP Bridge & Sequencer) view. |
| `--mcp` | `False` | Run SixthSense as an **MCP Server over stdio** for AI clients. |
| `--bridge-port PORT` | `8765` | Localhost port for the live UI ↔ MCP bridge (`0` disables bridge). |
| `--songs-dir PATH` | `./songs` | Folder for saved AI `.mid` songs (defaults next to `sixthsense.exe` when compiled). |
| `--dry-run` | `False` | Run without opening a physical MIDI output port. |
| `--no-ui` | `False` | Print plain text updates instead of the Rich terminal dashboard. |

### Live Keyboard Shortcuts (While Running — Zero CLI Required)
Press single keys anytime in the terminal (or double-clicked `sixthsense.exe`) without restarting:
* **Free Jam:** `[T]` Open Teleprompter · `[I]` Open AI Studio · `[M]` Mode · `[S]` Style · `[V]` Voice · `[C]` MIDI Channel · `[P]` MIDI Port · `[G]` Mic Gate · `[E]` Dynamic Energy · `[F]` Feedback Guard · `[L]` Voice Leading · `[H]` Humanize · `[U]` Sustain CC64 · `[7]` +7ths · `[K]` Lock Loop · `[R]` Reset · `[Q]` Quit
* **Song-Sheet Teleprompter:** `[T]` Back to Free Jam · `[I]` Open AI Studio · `[A]` Cycle Song Presets · `[W]` Write/Paste Custom Chart · `[N]` Next Bar · `[B]` Prev Bar · `[O]` Solo Piano / One Man Band · `[X]` Loop Song · `[S]` Style · `[V]` Voice · `[P]` MIDI Port · `[C]` Channel · `[G]` Mic Gate · `[E]` Dynamic Energy · `[F]` Feedback Guard · `[L]` Voice Leading · `[H]` Humanize · `[U]` Sustain CC64 · `[R]` Restart Song · `[Q]` Quit
* **AI Studio (MCP):** `[Space]` Play/Replay or Stop AI · `[L]` Loop Track · `[S]` Save Track (`songs/*.mid`) · `[N]`/`[B]` Next/Prev Saved Song · `[V]` Voice · `[P]` MIDI Port · `[C]` Channel · `[T]` Teleprompter · `[I]` Back to Free Jam · `[Q]` Quit

---

## MCP Server Setup (AI Bandmate Mode)

SixthSense includes a built-in **Model Context Protocol (MCP)** server with **12 musical tools** (`get_status`, `configure_rig`, `play_chord`, `play_progression`, `play_arrangement`, `play_midi_file`, `stop_playback`, `listen_to_guitar`, `load_teleprompter_song`, `control_teleprompter`, `export_midi`, `list_saved_songs`).

* **Saved Song Library (`songs/`):** Press **`[S]`** inside AI Studio whenever you love an AI composition to save it as a standard `.mid` file in your local `songs/` folder (you can also drop downloaded `.mid` files right into `songs/`!). Browse saved tracks offline with **`[N]`/`[B]`** and hit **`[Space]`** to play, or ask any AI to check `list_saved_songs`.

* **Full-Length Song Support:** `play_midi_file` plays any `.mid` file (unlimited notes / full 3–5 minute pieces) directly on your keyboard, and `play_arrangement` supports compact array notes (`["E4", 0.0, 0.5, 82]`), reusable `sections` + `order` repeats, and live `append=True` stitching with zero gaps between chunks—all replayable with **`[Space]`** in AI Studio!

* **Attached Mode (Recommended):** Keep `sixthsense.exe` (or `python -m src.main`) open—the MCP server automatically detects the live localhost bridge (`http://127.0.0.1:8765`), avoiding Windows USB-MIDI port conflicts while showing AI playback live in **AI Studio** and pushing charts straight to **Teleprompter**.
* **Standalone Mode:** If `sixthsense.exe` isn't open, the MCP server connects directly to your USB-MIDI keyboard and microphone on demand.

Add this entry to your MCP client config (Antigravity, Claude Desktop, Cursor, etc.):

```json
{
  "mcpServers": {
    "sixthsense": {
      "command": "C:\\path\\to\\sixthsense.exe",
      "args": ["--mcp"]
    }
  }
}
```

Or run directly from your Python virtual environment:

```json
{
  "mcpServers": {
    "sixthsense": {
      "command": "C:\\path\\to\\casiotone-accompanist\\.venv\\Scripts\\python.exe",
      "args": ["-m", "src.mcp_server"]
    }
  }
}
```

---

## Running Tests

```powershell
python -m unittest discover -s tests -v
```

Tests verify MIDI helpers, chord detection, feedback guard, time-based hysteresis, strum-lock/individual modes, smooth voice leading, humanization, sustain CC 64, One Man Band, Dynamic Energy Following, Song-Sheet Smart Teleprompter tracking, Background MIDI Sequencer, `.mid` export, Localhost MCP Bridge, and MCP Server (both Standalone and Attached modes).
