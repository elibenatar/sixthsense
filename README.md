# SixthSense Web (`sixthsense-web`)

**Live App:** https://elibenatar.github.io/sixthsense/

**SixthSense Web** is a zero-build, static **Web Audio + Web MIDI** guitar-to-piano accompaniment studio that runs 100% locally in your browser (desktop or Android) with no installation, backend server, or compilation required.

> **Branch Note:** As of `v0.5.0`, SixthSense Web (`sixthsense-web`) and the Python desktop edition ([`main`](https://github.com/elibenatar/sixthsense/tree/main)) intentionally focus on each platform's strengths—**SixthSense Web** prioritizes effortless browser jamming, one-click Vibe Presets, inline help popovers, and a 19-song Smart Teleprompter.

---

## Quick Start (Sound Good in 10 Seconds)

1. Open **https://elibenatar.github.io/sixthsense/** in **Chrome** or **Edge** (required for USB-MIDI keyboards; Browser Synth works in modern desktop/mobile browsers).
2. Leave **MIDI Output** on **Browser Synth** (speakers/headphones) or select your plugged-in USB-MIDI keyboard (e.g. Casio CT-S100, Roland FP-10).
3. **Easiest Free Jam:** Keep the default **Lush Strings Pad** Vibe Preset, click **Start Listening**, and strum open chords at any pace—warm strings float underneath with zero tempo clash.
4. **Easiest Full Song:** Switch to the **Song-Sheet Teleprompter** tab, pick a song (like *A Horse With No Name* for 2 chords, *Riptide* / *Shake It Off* for 3 chords, or *Let It Be* / *All Too Well*), click **Start Listening**, and strum along at your own speed with **zero wrong chords**.

*(Tap or hover any circular **`i`** button next to a control for a plain-English explanation of what it does.)*

---

## Reactive One-Click Vibe Presets

Both tabs start with **One-Click Vibe Presets** that reactively update all underlying dropdowns and toggles in real time—without ever altering your Mic, MIDI Port, MIDI Channel, Mic Gate, or Feedback Guard. Tweak any individual control afterward and the badge switches cleanly to **`Custom`**.

### Free Jam Presets (`Free Jam` Tab)

| Preset | Mode · Style · Voice | Best For |
| :--- | :--- | :--- |
| **Lush Strings Pad** *(Default)* | `Strum-Lock` · `Sustained` · `Strings` | Most forgiving—zero tempo clash behind open-chord strumming. |
| **Warm Electric Piano** | `Strum-Lock` · `Ballad` · `Electric Piano` | Smooth Rhodes chord pulses for acoustic pop, folk, and ballads. |
| **4-Chord Jam Looper** | `Teach & Solo` · `Ballad` · `Acoustic Piano` | Teach 4 chords once, click **Lock Loop Now**, and solo over steady time. |
| **Full Backing Band** | `One Man Band` · `Coldplay Pulse` · `Acoustic Piano` | 3-piece groove (Keys Ch 1 + Bass Ch 2 + Drums Ch 10) for steady 4/4 strumming. |
| **Trade Riffs** | `Pentatonic Answer` · `Ballad` · `Electric Piano` | Play a short guitar lick, pause ~0.5s, and let the keyboard answer back. |

### Teleprompter Quick-Vibes (`Song-Sheet Teleprompter` Tab)
* **Lush Strings** *(Default)* — Solo Piano · `Sustained` · `Strings`
* **Piano Ballad** — Solo Piano · `Ballad` · `Electric Piano`
* **Full Backing Band** — One Man Band (Keys + Bass + Drums) · `Ballad` · `Acoustic Piano`

---

## Song-Sheet Teleprompter (19 Built-In Beginner Songs)

Instead of guessing across all 36 chords, the **Song-Sheet Teleprompter** compares your guitar's live chromagram strictly against **Current Chord vs. Next Chord** in the loaded chart—advancing bar-by-bar at your exact pace so it **never plays a wrong chord**.

* **Music-Stand Spotlight & Click-to-Jump:** Large `Previous | CURRENT CHORD | Next Up ->` tiles, live **Next Chord Match** bar, manual `◀ Prev` / `Next ▶` / `↺ Restart` transport buttons, **Loop Song**, and click-to-jump chord bars.
* **Silence & False-Start Guard:** Requires genuine gated chroma energy before triggering Bar 1 or advancing repeated bars (e.g. `Am Am`), so room hiss or stray bumps won't ghost-advance the song.
* **Built-In Capo Auto-Transpose:** Songs that use a capo in their original key (*Riptide* Capo 1; *Stand By Me*, *Wagon Wheel*, *Country Roads*, *Wonderwall* Capo 2; *Jolene* Capo 4) are labeled right in the dropdown and automatically shift both listening and piano output so you can clip your capo on and play the easy chord shapes—or flip **Capo** to `No Capo (Open)` to play without a capo!
* **Custom Chart Editor:** Paste any chord progression (`C G Am F | C G F C`, optional `[Verse]`/`[Chorus]` tags, sharps/flats/minors/7ths) and click **Load Chart**.

### Built-In Starter Library (Zero Barre Chords)
* **Super Easy (2–3 Chords):**
  * *A Horse With No Name* — America (`Em, D`)
  * *Riptide* — Vance Joy (`Am, G, C`)
  * *Sweet Home Alabama* — Lynyrd Skynyrd (`D, C, G`)
  * *Three Little Birds* — Bob Marley (`A, D, E` — showcases `reggae_skank`)
  * *Bad Moon Rising* — Creedence Clearwater Revival (`D, A, G`)
  * *Shake It Off* — Taylor Swift (`Am, C, G` — original key, no capo)
* **4-Chord Classics:**
  * *Let It Be* — The Beatles
  * *Stand By Me* — Ben E. King
  * *Knockin' on Heaven's Door* — Bob Dylan
  * *Zombie* — The Cranberries
  * *Wagon Wheel* — Old Crow Medicine Show
  * *Wish You Were Here* — Pink Floyd
  * *Take Me Home, Country Roads* — John Denver
  * *Brown Eyed Girl* — Van Morrison
  * *Jolene* — Dolly Parton
  * *All Too Well* — Taylor Swift *(original key, no capo)*
* **Rock, Folk & Blues:**
  * *Wonderwall (Open Chords)* — Oasis
  * *House of the Rising Sun* — The Animals
  * *12-Bar Blues in E* — Standard

---

## Free Jam Modes & Piano Styles

### Jam & Tracking Modes

| Category | Mode | Description |
| :--- | :--- | :--- |
| **Chord Accompaniment** | `Strum-Lock` *(Default)* | Samples across `65–115 ms` after each strum (picking the highest-confidence chord), then locks steady until your next strum. |
| **Chord Accompaniment** | `Individual Notes` | Blocks strum triggers and uses a longer smoothing window for fingerpicking and arpeggios. |
| **Chord Accompaniment** | `Continuous Chords` | Continuously updates chords with time-based hold and hysteresis. |
| **Full Backing Band** | `One Man Band` | Drives 3 instruments simultaneously synced to your guitar: **Keys** (Ch 1), **Acoustic Bass** (Ch 2), and **Drums** (Ch 10 — kick/snare/hi-hat/crash, plus synthesized Web Audio bass & drums when using Browser Synth). |
| **Trade Riffs** | `Mirror Echo` | Play a short guitar riff and pause (`~0.45s`)—the piano echoes your exact riff back. |
| **Trade Riffs** | `Harmony (+3rd)` | Answers your riff harmonized a diatonic 3rd above. |
| **Trade Riffs** | `Pentatonic Answer` | Detects your riff's key and plays a 5-note minor-pentatonic response phrase back. |
| **Looper** | `Teach & Solo (4-Chord Looper)` | Strum 4 chords (or click **Lock Loop Now**) to loop your progression while you solo freely on guitar. |

### Piano Styles (8 Total)
* **`sustained`** — Holds bass + chord like strings or a warm pad until chord change.
* **`ballad`** — Full bass + chord on beat 1, softer chord pulses on beats 2–4.
* **`arpeggio`** — Rolling eighth-note broken chords.
* **`bass`** — Alternating root and fifth bassline.
* **`reggae_skank`** — Crisp staccato off-beat chord chops + beat-1 bass.
* **`blues_shuffle`** — Swung 60/40 boogie (`Root+5th → Root+6th`) with honky-tonk stabs.
* **`alberti`** — Classic rolling `Root → 5th → 3rd → 5th` pop/classical pattern.
* **`coldplay_pulse`** — Driving eighth-note chord pulses with dynamic accents.

---

## How It Works

SixthSense Web runs 100% locally inside your browser tab at ~35 Hz (~28 ms DSP/UI ticks) with an independent 50 Hz lookahead playback clock:

```mermaid
flowchart LR
    A["Guitar Audio<br/>(Mic / Interface)"] --> B["Web Audio API<br/>(Raw Mic + 4096 FFT)"]
    B --> C["Analyzer<br/>analyzer.js"]
    C -->|"Chord / Chroma / Pitch / BPM"| D["Accompanist / Band / Trader / Teleprompter<br/>accompanist.js · band.js · riff_trader.js · song_sheet.js"]
    D -->|"Timestamped MIDI"| E["Web MIDI API<br/>(Any USB-MIDI Keyboard)"]
    D -->|"Fallback Synth"| F["Browser Synth<br/>(Keys + Bass + Drums)"]
    C --> G["Live Studio UI<br/>(Presets, Chroma, Teleprompter, Piano Keys)"]
    D --> G
```

1. **Raw Low-Latency Mic Capture (`app.js`):** Explicitly disables `echoCancellation`, `noiseSuppression`, and `autoGainControl` so phones and laptops don't filter out sustained guitar chords or add voice-DSP delay.
2. **Real-Time DSP Analysis (`analyzer.js`):**
   * Sample-rate-derived ~22 ms RMS window (`44.1 / 48 / 96 kHz` accurate) against a time-normalized baseline (`tau = 120 ms`) for identical strum feel on 60 Hz laptops and 120 Hz phones.
   * Sanitized dB-domain spectral peak picking (`-Infinity`/`NaN` filtered, parabolic peak interpolation) mapped into a 12-bin chromagram with bass-root boost (`75–230 Hz`).
   * BPM outlier rejection (`0.65×–1.45×` median inliers) and smooth clamping (`±12 BPM` max per strum) to keep rhythmic grooves locked in the pocket.
   * **Open-Speaker Feedback Guard** (enabled by default for mobile/speakers): `160 ms` piano-attack blanking + self-note attenuation softened from `-45%` to `-20%` right after a fresh guitar strum so shared chord tones (`G → Em`, `G → C`) remain crisp.
3. **Decoupled Lookahead Clock & Musical Engine (`accompanist.js`, `band.js`, `riff_trader.js`, `song_sheet.js`):**
   * `20 ms` scheduler (`55 ms` lookahead) anchored on **`audioCtx.currentTime`**, with freshly converted Web MIDI timestamps (`performance.now() + (targetAudioTime - audioCtx.currentTime) * 1000`) for zero long-session drift.
   * Smooth voice leading (closest inversions around C4–E5), chord micro-roll & top-voice velocity humanization, smart syncopated Sustain Pedal (`MIDI CC 64` + Browser Synth resonance), and **self-calibrating Dynamic Energy** (`Verse ↔ Build ↔ Chorus`) that adapts to your mic's loudness range.
4. **Web MIDI & Browser Synth Output (`accompanist.js`):**
   * Supports any USB-MIDI keyboard (auto-selecting Casio if connected), selectable **MIDI Channel (1–16)**, and **Keep Keyboard Voice (No PC)** to preserve your keyboard's front-panel tone.
   * Built-in polyphonic Browser Synth (Keys + Bass + synthesized Kick/Snare/Hi-Hat/Crash for One Man Band) routed through a `3200 Hz` low-pass filter and `DynamicsCompressorNode` limiter.

---

## Browser & Hardware Tips

* **Web MIDI Support:** Use **Chrome** or **Edge** (Windows, macOS, or Android via USB OTG) to drive a physical USB-MIDI keyboard. **Safari / iOS does not support Web MIDI** (you can still try Browser Synth, though Chrome/Edge gives the best audio and MIDI experience).
* **Headphones vs. Open Speakers:** **Open-Speaker Feedback Guard** defaults **On** for phone/laptop speakers. If you're wearing headphones connected to your keyboard or using a direct guitar interface, uncheck it for maximum chord sensitivity.
* **Sensitivity:** Slide **Mic Noise Gate** left for quiet acoustic playing, or right to reject background room noise. The **Tracking & Audio Tuning** panel stays open by default and can be collapsed anytime with a live summary pill in its header.

---

## Files in This Branch

* `index.html` — Two-tab Studio UI (`Free Jam` | `Song-Sheet Teleprompter`), Vibe Presets, inline `i` triggers, and live visual meters.
* `styles.css` — Dark studio theme, preset cards, viewport-clamped info popovers, teleprompter tiles, chroma bars, and visual piano keyboard (`G2 – G5`).
* `app.js` — Device enumeration, reactive preset binding, popover controller, Web Audio/Web MIDI wiring, and decoupled scheduler/UI loops.
* `analyzer.js` — Real-time chromagram chord matcher, fundamental pitch extractor, outlier-smoothed BPM tracker, and Feedback Guard.
* `accompanist.js` — Smooth voice-leading voicing engine, adaptive `WebEnergyTracker`, 8 piano styles, and Web MIDI / Browser Synth output.
* `band.js` — Multi-channel `WebOneManBand` engine (Keys Ch 1 + Acoustic Bass Ch 2 + Drum Kit Ch 10 + synthesized Web Audio bass/drums).
* `riff_trader.js` — Call-and-Response `WebRiffTrader` and 4-chord `WebChordLooper`.
* `song_sheet.js` — Chord-chart parser (`parseChart`), 19 beginner-friendly starter songs, and `WebSongTeleprompter` current-vs-next tracker.
