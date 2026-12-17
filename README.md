# SixthSense Web (`gh-pages`)

**Live App:** https://elibenatar.github.io/sixthsense/

This branch hosts the zero-build, static **Web Audio + Web MIDI** edition of **SixthSense**—a real-time guitar-to-piano accompaniment engine that runs directly in your browser (desktop or Android) with no installation or compilation required.

*(Looking for the Python desktop app and Windows `.exe` releases? Switch to the [`main`](https://github.com/elibenatar/sixthsense/tree/main) branch.)*

---

## How It Works

SixthSense Web runs 100% locally inside your browser tab at ~35 Hz (~28 ms ticks) with zero backend server:

```mermaid
flowchart LR
    A["Guitar Audio<br/>(Mic / Interface)"] --> B["Web Audio API<br/>(Raw Mic + 4096 FFT)"]
    B --> C["Analyzer<br/>analyzer.js"]
    C -->|"Chord / Pitch / Strum / BPM"| D["Accompanist / Trader / Looper<br/>accompanist.js & riff_trader.js"]
    D -->|"Note On / Note Off"| E["Web MIDI API<br/>(CASIO USB-MIDI)"]
    D -->|"Fallback Synth"| F["Browser Synth<br/>(Low-Pass + Limiter)"]
    C --> G["Live Studio UI<br/>(Chroma Bars & Piano Keys)"]
    D --> G
```

### 1. Raw Mic Capture (`app.js`)
* Captures audio via `navigator.mediaDevices.getUserMedia()` with `echoCancellation`, `noiseSuppression`, and `autoGainControl` explicitly **disabled**—preventing phones (like Pixel/Android) from filtering out sustained guitar chords as background noise or adding voice-DSP lag.
* Uses an `AudioContext({ latencyHint: "interactive" })` wired to a `4096`-sample `AnalyserNode` (`smoothingTimeConstant = 0`).

### 2. Real-Time DSP Analysis (`analyzer.js`)
* **Strum & Tempo Detection:** Computes RMS over the most recent ~21 ms of audio against a time-normalized RMS baseline (`tau = 120 ms`) so strum detection feels identical on 120 Hz phones and 60 Hz laptops. Median inter-strum intervals estimate live BPM (`60–170 BPM`).
* **Peak-Picked dB Chromagram:** Computes a dynamic spectral noise floor across `75 – 1400 Hz`, finds local spectral peaks with parabolic frequency interpolation, maps peaks into 12 pitch classes (`C`–`B`), and adds a bass-root boost (`75 – 230 Hz`).
* **Chord Scoring & Stability:** Scores against Major/Minor (and optional Dominant 7th) templates with an out-of-chord penalty, hysteresis stickiness, post-strum settle delay (`45 ms`), and `Strum-Lock` / `Individual` / `Continuous` tracking modes. After `1.2s` of silence, locked state clears automatically.
* **Fundamental Pitch Extraction:** Finds the lowest strong spectral peak (`80 – 1100 Hz`) for single-note **Trade Riffs** tracking.

### 3. Accompaniment, Voice Leading & Interactive Modes (`accompanist.js`, `riff_trader.js`)
* **Smooth Voice Leading:** Picks the closest chord inversion around Middle C–E5 with bass wrapped into `G#2–G3`, then schedules rhythmic steps across 8 piano styles (`ballad`, `sustained`, `arpeggio`, `bass`, `reggae_skank`, `blues_shuffle`, `alberti`, `coldplay_pulse`).
* **Trade Riffs:** Records your monophonic guitar riff until you pause (`~0.45s`), skips FFT analysis while the piano answers back (zero feedback + lower battery use), and hands back to you when finished.
* **Teach & Solo Looper:** Records 4 chords + BPM while you play, then automatically loops the backing track so you can solo freely.

### 4. Web MIDI & Browser Synth Output (`accompanist.js`)
* **Web MIDI (`navigator.requestMIDIAccess()`):** Sends clean `note_on` / `note_off` messages directly to `CASIO USB-MIDI` (preserving natural piano sustain/reverb tails between beats), reserving MIDI **All Notes Off (CC 123)** strictly for Stop/Reset.
* **Browser Synth:** Routes polyphonic triangle-wave voices through a shared `3200 Hz` low-pass filter and `DynamicsCompressorNode` limiter so chords sound warm and never clip on phone or laptop speakers.

---

## Features

* **Direct USB-MIDI + Built-In Synth:** Auto-detects class-compliant USB-MIDI keyboards like the **Casio Casiotone CT-S100 (`CASIO USB-MIDI`)**, or plays through your device speakers/headphones with the built-in **Browser Synth**.
* **Raw Low-Latency Audio Pipeline:** Disables browser voice filtering (`echoCancellation`, `noiseSuppression`, `autoGainControl`) and runs a `4096`-sample FFT with dB noise-floor rejection, parabolic peak picking, bass-root weighting, and frame-rate-independent smoothing (smooth on both 60 Hz laptops and 120 Hz phones).
* **Smooth Voice Leading:** Automatically picks the closest chord inversion around Middle C–E5 for natural piano transitions (toggleable on/off).
* **Live Visual Studio:** Real-time detected chord/note readout, confidence bar, strum indicator, BPM estimate, 12-note pitch spectrum (`C`–`B`), and interactive piano keyboard (`G2 – G5`).
* **Open-Speaker Feedback Guard:** Optional piano-attack blanking (`160 ms`), `-45%` self-note attenuation, and auto-release for jamming with open speakers + a room mic.

---

## Jam & Tracking Modes

| Category | Mode | Description |
| :--- | :--- | :--- |
| **Chord Accompaniment** | `Strum-Lock` *(Default)* | Samples cleanly after each strum (`45 ms` settle), then locks the chord steady until your next strum. |
| **Chord Accompaniment** | `Individual Notes` | Blocks strum triggers and uses a longer smoothing window for fingerpicking and arpeggios. |
| **Chord Accompaniment** | `Continuous Chords` | Continuously updates chords with time-based hold and hysteresis. |
| **Trade Riffs** | `Mirror Echo` | Play a short guitar riff and pause (`~0.45s`)—the piano echoes your exact riff back. |
| **Trade Riffs** | `Harmony (+3rd)` | Answers your riff harmonized a diatonic 3rd above. |
| **Trade Riffs** | `Pentatonic Answer` | Detects your riff's key and plays a 5-note minor-pentatonic response phrase back. |
| **Looper** | `Teach & Solo (4-Chord Looper)` | Strum 4 chords (or click **Lock Loop Now**) to loop your progression while you solo freely on guitar. |

## Piano Styles (8 Total)

* **`ballad`** — Full bass + chord on beat 1, softer chord pulses on beats 2–4.
* **`sustained`** — Holds bass + chord like an organ or string pad until chord change.
* **`arpeggio`** — Rolling eighth-note broken chords.
* **`bass`** — Alternating root and fifth bassline.
* **`reggae_skank`** — Crisp staccato off-beat chord chops + beat-1 bass.
* **`blues_shuffle`** — Swung 60/40 boogie (`Root+5th → Root+6th`) with honky-tonk stabs.
* **`alberti`** — Classic rolling `Root → 5th → 3rd → 5th` pop/classical pattern.
* **`coldplay_pulse`** — Driving eighth-note chord pulses with dynamic accents.

---

## Browser & Hardware Tips

* **Web MIDI Support:** Use **Chrome** or **Edge** (Windows, macOS, or Android via USB OTG) to drive a physical USB-MIDI keyboard. Safari does not support Web MIDI, though Browser Synth works in modern browsers.
* **Headphones vs. Open Speakers:** Keep **Open-Speaker Feedback Guard** **Off** when wearing headphones or using a direct guitar interface; turn it **On** when using room speakers + a mic.
* **Sensitivity:** Adjust the **Mic Gate / Sensitivity** slider if your guitar is quiet or the room is noisy.

---

## Files in This Branch

* `index.html` — App layout and controls.
* `styles.css` — Dark studio theme, meters, chroma bars, and visual piano keyboard.
* `app.js` — Device enumeration, Web Audio/Web MIDI wiring, and UI update loop.
* `analyzer.js` — Real-time chromagram chord matcher, fundamental pitch extractor, strum/BPM tracker, and Feedback Guard.
* `accompanist.js` — Voice-led chord voicing generator, 8 accompaniment styles, and Web MIDI / Web Audio synth output.
* `riff_trader.js` — Call-and-Response `WebRiffTrader` and 4-chord `WebChordLooper`.
