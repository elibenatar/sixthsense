# SixthSense Web (`gh-pages`)

**Live App:** https://elibenatar.github.io/sixthsense/

This branch hosts the zero-build, static **Web Audio + Web MIDI** edition of **SixthSense**—a real-time guitar-to-piano accompaniment engine that runs directly in your browser (desktop or Android) with no installation or compilation required.

*(Looking for the Python desktop app and Windows `.exe` releases? Switch to the [`main`](https://github.com/elibenatar/sixthsense/tree/main) branch.)*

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
