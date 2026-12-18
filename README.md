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
* **Strum & Tempo Detection:** Computes RMS over a sample-rate-derived ~22 ms slice (`Math.round(sampleRate * 0.022)`, accurate across 44.1 kHz / 48 kHz / 96 kHz) against a time-normalized RMS baseline (`tau = 120 ms`) so strum detection feels identical on 120 Hz phones and 60 Hz laptops. Median inter-strum intervals estimate live BPM (`60–170 BPM`).
* **Sanitized Peak-Picked dB Chromagram:** Filters out `-Infinity`/`NaN` bins before estimating the dynamic spectral noise floor (`75 – 1400 Hz`) and clamps neighbor bins during parabolic frequency interpolation, mapping peaks into 12 pitch classes (`C`–`B`) with a bass-root boost (`75 – 230 Hz`).
* **Chord Scoring, Settle Window & Feedback Guard:** Scores against Major/Minor (and optional Dominant 7th) templates with an out-of-chord penalty, hysteresis stickiness, and a widened `65–115 ms` best-confidence `Strum-Lock` window (so the fresh chord dominates the 4096-sample Blackman FFT). When Feedback Guard is enabled, self-note attenuation softens from `-45%` to `-20%` right after a fresh guitar onset so shared chord tones (`G → Em`, `G → C`) stay clear. After `1.2s` of silence, locked state clears automatically.
* **Fundamental Pitch Extraction:** Finds the lowest strong spectral peak (`80 – 1100 Hz`) for single-note **Trade Riffs** tracking.

### 3. Decoupled Lookahead Scheduler, Voice Leading & Interactive Modes (`accompanist.js`, `riff_trader.js`)
* **Hardware-Synced Lookahead Clock:** Note playback is decoupled from the ~35 Hz analysis/UI loop via an independent `20 ms` scheduler (`55 ms` lookahead) driven by **`audioCtx.currentTime`** as the single master clock. Browser Synth notes schedule directly on `audioCtx.currentTime`, while Web MIDI timestamps convert freshly each tick (`performance.now() + (targetAudioTime - audioCtx.currentTime) * 1000`) so grooves stay tight with zero long-session drift.
* **Smooth Voice Leading, Humanization & Smart Sustain (`CC 64`):** Picks the closest chord inversion around Middle C–E5 with bass wrapped into `G#2–G3`, adds subtle bottom-to-top chord micro-rolling and top-voice velocity dynamics, and drives syncopated MIDI Sustain Pedal (`CC 64`) that clears cleanly on every chord change (plus matching `~0.95s` piano resonance on the Browser Synth) across 8 piano styles (`ballad`, `sustained`, `arpeggio`, `bass`, `reggae_skank`, `blues_shuffle`, `alberti`, `coldplay_pulse`).
* **Trade Riffs:** Records your monophonic guitar riff until you pause (`~0.45s`), skips FFT analysis while the piano answers back on the lookahead clock, and hands back to you when finished.
* **Teach & Solo Looper:** Records 4 chords + BPM while you play, then automatically loops the backing track on the lookahead clock so you can solo freely.

### 4. Web MIDI & Browser Synth Output (`accompanist.js`)
* **Web MIDI (`navigator.requestMIDIAccess()`):** Lists all connected USB-MIDI outputs (auto-selecting Casio if present, and supporting any controller such as Roland FP-10), lets you pick any **MIDI Channel (1–16)** and choose **Keep Keyboard Voice (No PC)** to preserve your keyboard's onboard panel voice, and sends clean timestamped `note_on` / `note_off` messages (reserving CC 123 strictly for Stop/Reset).
* **Browser Synth:** Schedules polyphonic triangle-wave voices on `audioCtx.currentTime` through a shared `3200 Hz` low-pass filter and `DynamicsCompressorNode` limiter so chords sound warm and never clip on phone or laptop speakers.

---

## Features

* **Two Dedicated Views (Top Tab Bar):** Switch cleanly between **Free Jam** (real-time open chord detection, One Man Band, Trade Riffs, 4-Chord Looper) and **Song-Sheet Teleprompter** (a distraction-free bar-by-bar music-stand view that tracks your position through a loaded chord chart and never plays a wrong chord).
* **Reactive One-Click Vibe Presets:** Pick from 5 curated Free Jam vibes (*Lush Strings Pad*, *Warm Electric Piano*, *4-Chord Jam Looper*, *Full Backing Band*, *Trade Riffs*) or 3 Teleprompter quick-vibes (*Lush Strings*, *Piano Ballad*, *Full Backing Band*)—all existing dropdowns and toggles update reactively in real time (and flip cleanly to `Custom` whenever you tweak any knob manually).
* **Any USB-MIDI Keyboard + Built-In Synth:** Enumerates all connected Web MIDI ports with selectable **MIDI Channel (1–16)** and **Keep Keyboard Voice** support, or plays directly through your speakers/headphones using the built-in **Browser Synth**.
* **Raw Low-Latency Audio Pipeline:** Disables browser voice filtering (`echoCancellation`, `noiseSuppression`, `autoGainControl`) and runs a `4096`-sample FFT with dB noise-floor rejection, parabolic peak picking, bass-root weighting, and frame-rate-independent smoothing (smooth on both 60 Hz laptops and 120 Hz phones).
* **Smooth Voice Leading:** Automatically picks the closest chord inversion around Middle C–E5 for natural piano transitions (toggleable on/off).
* **Live Visual Studio:** Real-time detected chord/note readout, confidence bar, strum indicator, BPM estimate, 12-note pitch spectrum (`C`–`B`), and interactive piano keyboard (`G2 – G5`).
* **Dynamic Energy Following (Verse ↔ Chorus):** Optional loudness-envelope tracker with hysteresis—soft playing drops into gentle sustained strings (`VERSE`), medium strumming plays your chosen groove (`BUILD`), and digging in loud automatically ramps up to `coldplay_pulse` + right-hand octave doubling + higher velocity (`CHORUS`).
* **Open-Speaker Feedback Guard:** Optional piano-attack blanking (`160 ms`), `-45%` self-note attenuation, and auto-release for jamming with open speakers + a room mic.

---

## Song-Sheet Teleprompter Mode (`📜 Song-Sheet Teleprompter` Tab)

Load a chord chart—either from **19 built-in beginner-friendly starter songs** (from 2-chord *A Horse With No Name* and 3-chord *Riptide* / *Shake It Off* / *Three Little Birds* / *Sweet Home Alabama* / *Bad Moon Rising* to classics like *Let It Be*, *All Too Well*, *Jolene*, *Stand By Me*, *Wish You Were Here*, *Country Roads*, *Wonderwall*, *Brown Eyed Girl*, *Zombie*, and *12-Bar Blues in E*) or by pasting any custom progression (`C G Am F | C G F C`, optional `[Verse]`/`[Chorus]` section labels)—and play at your own pace:

* **Zero Wrong Chords:** Instead of guessing across all 36 chords, SixthSense compares your guitar's live chromagram strictly against **Current Chord vs. Next Chord** in the chart, advancing smoothly bar-by-bar as soon as you switch.
* **Music-Stand Spotlight & Clickable Chart Grid:** Displays `Previous | CURRENT CHORD | Next Up ->` in large stage-readable tiles, a live **Next Chord Match** meter, manual `◀ Prev` / `Next ▶` / `↺ Restart` transport buttons, and click-to-jump chord tiles.
* **Solo Piano or One Man Band:** Choose between **Solo Piano** accompaniment or the full **One Man Band** (Keys + Bass + Drums) while following your song sheet, with optional **Loop Song** repeat.

---

## Jam & Tracking Modes (`🎸 Free Jam` Tab)

| Category | Mode | Description |
| :--- | :--- | :--- |
| **Chord Accompaniment** | `Strum-Lock` *(Default)* | Samples across `65–115 ms` after each strum (picking the highest-confidence chord), then locks steady until your next strum. |
| **Chord Accompaniment** | `Individual Notes` | Blocks strum triggers and uses a longer smoothing window for fingerpicking and arpeggios. |
| **Chord Accompaniment** | `Continuous Chords` | Continuously updates chords with time-based hold and hysteresis. |
| **Full Backing Band** | `One Man Band` | Drives 3 instruments at once synced to your guitar: **Keys** (Ch 1), **Acoustic Bass** (Ch 2), and **Drums** (Ch 10 — kick/snare/hi-hat/crash, plus built-in Web Audio drums & bass when using Browser Synth). |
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
* `song_sheet.js` — Chord-chart parser (`parseChart`), 19 built-in starter songs, and `WebSongTeleprompter` current-vs-next tracker.
