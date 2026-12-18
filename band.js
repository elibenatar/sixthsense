import { WebEnergyTracker, buildVoicing } from "./accompanist.js?v=053";

export const DRUM_CH = 9; // MIDI Channel 10 (0-indexed)
const KICK = 36;
const SNARE = 38;
const HIHAT_CLOSED = 42;
const HIHAT_OPEN = 46;
const CRASH = 49;
const ACOUSTIC_BASS_PROGRAM = 32;

export class WebOneManBand {
  constructor(
    style = "ballad",
    voiceLeading = true,
    humanize = true,
    sustainPedal = true,
    dynamicEnergy = false,
    baseVoice = "0"
  ) {
    this.style = style;
    this.voiceLeading = voiceLeading;
    this.humanize = humanize;
    this.sustainPedal = sustainPedal;
    this.dynamicEnergy = dynamicEnergy;
    this.baseVoice = baseVoice;
    this.energy = new WebEnergyTracker();
    this._appliedEnergyVoice = null;
    this.defaultBpm = 95;
    this.silenceTimeout = 1.8;
    this.lookaheadSec = 0.055;
    this.feedbackGuard = true;

    this.currentChord = null;
    this.currentRoot = null;
    this.currentQuality = null;
    this.currentVoicing = null;
    this.currentBpm = this.defaultBpm;
    this._bassInitialized = false;
    this.lastSoundTime = 0;
    this.lastGuitarActivityTime = 0;
    this.nextStepTime = 0;
    this.lastTriggerTime = -10;
    this.stepIndex = 0;
  }

  static bassChannel(output) {
    return output.channel === 1 ? 2 : 1;
  }

  _vel(base, spread = 5) {
    if (!this.humanize) return Math.max(1, Math.min(127, base));
    return Math.max(20, Math.min(122, base + Math.round((Math.random() * 2 - 1) * spread)));
  }

  _chordVels(notes, base) {
    if (!this.humanize || notes.length === 0) return notes.map(() => Math.max(1, Math.min(127, base)));
    const last = notes.length - 1;
    return notes.map((_, i) => this._vel(base + (i === last ? 5 : i > 0 ? -2 : 0)));
  }

  _rollSec(tight = false) {
    if (!this.humanize) return 0;
    return tight ? 0.002 + Math.random() * 0.003 : 0.006 + Math.random() * 0.005;
  }

  get effectiveStyle() {
    if (!this.dynamicEnergy) return this.style;
    if (this.energy.tier === "verse") return "sustained";
    if (this.energy.tier === "chorus") return "coldplay_pulse";
    return this.style;
  }

  reset(output = null) {
    if (output) output.allNotesOff();
    this.currentChord = null;
    this.currentRoot = null;
    this.currentQuality = null;
    this.currentVoicing = null;
    this._bassInitialized = false;
    this.nextStepTime = 0;
    this.stepIndex = 0;
    this.energy.reset();
    this._appliedEnergyVoice = null;
  }

  subdivisionSec(beatSec) {
    if (this.effectiveStyle === "blues_shuffle") {
      return beatSec * (this.stepIndex % 2 === 0 ? 0.6 : 0.4);
    }
    return beatSec / 2;
  }

  _statusLine(output) {
    if (!this.currentChord) {
      return "ONE MAN BAND — Strum a chord to bring in Keys, Bass & Drums!";
    }
    const keysNum = output.channel + 1;
    const bassNum = WebOneManBand.bassChannel(output) + 1;
    const energyTag = this.dynamicEnergy ? ` · ${this.energy.tier.toUpperCase()}` : "";
    return `ONE MAN BAND (${Math.round(this.currentBpm)} BPM${energyTag}): ${this.currentChord}  [Ch ${keysNum} Keys · Ch ${bassNum} Bass · Ch 10 Drums]`;
  }

  update(detection, output, nowSec) {
    if (!detection.chordName || detection.root === null) {
      if (this.currentChord && nowSec - this.lastSoundTime > this.silenceTimeout) {
        this.reset(output);
      }
      return this._statusLine(output);
    }

    this.lastSoundTime = nowSec;
    const prevTier = this.energy.tier;
    if (this.dynamicEnergy) this.energy.update(detection.rms, nowSec);
    const tierChanged = this.dynamicEnergy && this.energy.tier !== prevTier;

    this.currentBpm = detection.bpm || this.defaultBpm;
    const beatSec = 60 / this.currentBpm;

    if (!this._bassInitialized) {
      output.setVoice(ACOUSTIC_BASS_PROGRAM, WebOneManBand.bassChannel(output));
      this._bassInitialized = true;
    }

    if (detection.chordName !== this.currentChord || tierChanged) {
      if (detection.chordName !== this.currentChord) {
        this.currentChord = detection.chordName;
        this.currentRoot = detection.root;
        this.currentQuality = detection.quality;
        const { chord } = buildVoicing(
          detection.root,
          detection.quality,
          this.currentVoicing,
          this.voiceLeading
        );
        this.currentVoicing = chord;
      }
      if (this.dynamicEnergy && this.baseVoice !== "keep") {
        const targetVoice = this.energy.tier === "verse" ? "48" : this.baseVoice;
        if (targetVoice !== this._appliedEnergyVoice) {
          output.setVoice(targetVoice, output.channel);
          this._appliedEnergyVoice = targetVoice;
        }
      }
      this.stepIndex = 0;
      this.triggerBandStep(output, true, 0, beatSec);
      this.nextStepTime = nowSec + this.subdivisionSec(beatSec);
      this.lastTriggerTime = nowSec;
      this.lastGuitarActivityTime = nowSec;
      return this._statusLine(output);
    }

    if (detection.strumDetected) {
      this.lastGuitarActivityTime = nowSec;
    } else if (this.feedbackGuard && nowSec - this.lastGuitarActivityTime > 2.8) {
      this.reset(output);
    }
    return this._statusLine(output);
  }

  scheduleTick(output, nowSec) {
    if (!this.currentChord) return null;
    const beatSec = 60 / (this.currentBpm || this.defaultBpm);

    if (this.nextStepTime < nowSec - 0.25) {
      this.nextStepTime = nowSec;
    }

    while (this.nextStepTime <= nowSec + this.lookaheadSec) {
      const offsetSec = Math.max(0, this.nextStepTime - nowSec);
      this.stepIndex += 1;
      this.triggerBandStep(output, false, offsetSec, beatSec);
      this.lastTriggerTime = this.nextStepTime;
      this.nextStepTime += this.subdivisionSec(beatSec);
    }
    return this._statusLine(output);
  }

  triggerBandStep(output, isNewChord, offsetSec, beatSec) {
    if (this.currentRoot === null || !this.currentVoicing) return;

    const keysCh = output.channel;
    const bassCh = WebOneManBand.bassChannel(output);
    const step = this.stepIndex % 8;
    const root = this.currentRoot;
    const chord = [...this.currentVoicing];
    const eff = this.effectiveStyle;
    const scale = this.dynamicEnergy
      ? this.energy.tier === "verse"
        ? 0.78
        : this.energy.tier === "chorus"
          ? 1.18
          : 1.0
      : 1.0;
    const sv = (v) => Math.max(20, Math.min(124, Math.round(v * scale)));

    if (this.dynamicEnergy && this.energy.tier === "chorus" && chord.length > 0) {
      const topOct = chord[0] + 12;
      if (topOct <= 84 && !chord.includes(topOct)) chord.push(topOct);
    }

    let bassRoot = 36 + root;
    if (bassRoot < 40) bassRoot += 12;
    const bassFifth = bassRoot + 7 <= 55 ? bassRoot + 7 : bassRoot - 5;

    // ---- 1. DRUMS (Channel 10) ----
    output.releaseActiveNotes(offsetSec, DRUM_CH);
    if (this.dynamicEnergy && this.energy.tier === "verse") {
      output.noteOn(HIHAT_CLOSED, this._vel(sv(step % 2 === 0 ? 54 : 42)), offsetSec, DRUM_CH);
      if (step === 0) output.noteOn(KICK, this._vel(sv(76)), offsetSec, DRUM_CH);
    } else if (eff === "reggae_skank") {
      output.noteOn(step === 6 ? HIHAT_OPEN : HIHAT_CLOSED, this._vel(sv(step % 2 === 0 ? 66 : 50)), offsetSec, DRUM_CH);
      if (step === 4) {
        output.noteOn(KICK, this._vel(sv(96)), offsetSec, DRUM_CH);
        output.noteOn(SNARE, this._vel(sv(86)), offsetSec, DRUM_CH);
      }
    } else if (eff === "coldplay_pulse") {
      output.noteOn(HIHAT_CLOSED, this._vel(sv(step % 2 === 0 ? 72 : 56)), offsetSec, DRUM_CH);
      if (step === 0 || step === 3 || step === 4) {
        output.noteOn(KICK, this._vel(sv(step === 0 || step === 4 ? 98 : 80)), offsetSec, DRUM_CH);
      }
      if (step === 2 || step === 6) {
        output.noteOn(SNARE, this._vel(sv(92)), offsetSec, DRUM_CH);
      }
    } else {
      output.noteOn(HIHAT_CLOSED, this._vel(sv(step % 2 === 0 ? 68 : 52)), offsetSec, DRUM_CH);
      if (step === 0 || step === 4) {
        output.noteOn(KICK, this._vel(sv(step === 0 ? 96 : 88)), offsetSec, DRUM_CH);
      }
      if (step === 2 || step === 6) {
        output.noteOn(SNARE, this._vel(sv(88)), offsetSec, DRUM_CH);
      }
    }

    if (isNewChord && step === 0 && !(this.dynamicEnergy && this.energy.tier === "verse")) {
      output.noteOn(CRASH, this._vel(sv(68)), offsetSec, DRUM_CH);
    }

    // ---- 2. ACOUSTIC BASS (Channel 2) ----
    if (eff === "blues_shuffle") {
      if (step === 0 || step === 2 || step === 4 || step === 6) {
        const third = bassRoot + (this.currentQuality === "min" ? 3 : 4);
        const walk = { 0: bassRoot, 2: third, 4: bassRoot + 7, 6: bassRoot + 9 };
        output.releaseActiveNotes(offsetSec, bassCh);
        output.noteOn(walk[step], this._vel(sv(step === 0 ? 90 : 82)), offsetSec, bassCh);
      }
    } else if (eff === "reggae_skank") {
      if (step === 0 || step === 3 || step === 6) {
        output.releaseActiveNotes(offsetSec, bassCh);
        output.noteOn(step === 6 ? bassFifth : bassRoot, this._vel(sv(step === 0 ? 92 : 78)), offsetSec, bassCh);
      }
    } else if (eff === "coldplay_pulse") {
      output.releaseActiveNotes(offsetSec, bassCh);
      output.noteOn(bassRoot, this._vel(sv(step === 0 || step === 4 ? 90 : 74)), offsetSec, bassCh);
    } else if (step === 0 || step === 4 || step === 7) {
      output.releaseActiveNotes(offsetSec, bassCh);
      const note = step === 4 ? bassFifth : bassRoot;
      const vel = step === 0 ? 92 : step === 4 ? 84 : 72;
      output.noteOn(note, this._vel(sv(vel)), offsetSec, bassCh);
    }

    // ---- 3. KEYS / CHORDS (Primary Channel, default Ch 1) ----
    const useSustain = this.sustainPedal && eff !== "reggae_skank" && eff !== "blues_shuffle";
    if (!useSustain) {
      if (output.sustainDown) output.setSustain(false, offsetSec, keysCh);
    } else if (isNewChord) {
      output.setSustain(false, offsetSec, keysCh);
    }

    if (eff === "reggae_skank") {
      if (step % 2 === 1) {
        const dur = Math.min(0.14, beatSec * 0.22);
        output.releaseActiveNotes(offsetSec, keysCh);
        output.playNotes(chord, sv(80), offsetSec, this._chordVels(chord, sv(80)), this._rollSec(true), keysCh);
        for (const n of chord) output.noteOff(n, offsetSec + dur, keysCh);
      }
    } else if (eff === "blues_shuffle") {
      if (step === 0 || step === 5) {
        const rh = chord.slice(0, 3);
        output.releaseActiveNotes(offsetSec, keysCh);
        output.playNotes(rh, sv(68), offsetSec, this._chordVels(rh, sv(step === 0 ? 72 : 64)), this._rollSec(true), keysCh);
      }
    } else if (eff === "arpeggio") {
      const pattern = [...chord, chord[0] + 12];
      output.releaseActiveNotes(offsetSec, keysCh);
      output.noteOn(pattern[step % pattern.length], this._vel(sv(74)), offsetSec, keysCh);
      if (useSustain) output.setSustain(true, offsetSec + 0.02, keysCh);
    } else if (eff === "alberti") {
      const c0 = chord[0];
      const c1 = chord[1] ?? c0 + 4;
      const c2 = chord[2] ?? c0 + 7;
      const pattern = [c0, c2, c1, c2];
      output.releaseActiveNotes(offsetSec, keysCh);
      output.noteOn(pattern[step % 4], this._vel(sv(72)), offsetSec, keysCh);
      if (useSustain) output.setSustain(true, offsetSec + 0.02, keysCh);
    } else if (eff === "coldplay_pulse") {
      const baseVel = step === 0 || step === 4 ? 80 : step % 2 === 0 ? 66 : 58;
      output.releaseActiveNotes(offsetSec, keysCh);
      output.playNotes(chord, sv(baseVel), offsetSec, this._chordVels(chord, sv(baseVel)), this._rollSec(true), keysCh);
      if (useSustain) output.setSustain(true, offsetSec + 0.02, keysCh);
    } else if (eff === "sustained") {
      if (isNewChord) {
        output.releaseActiveNotes(offsetSec, keysCh);
        output.playNotes(chord, sv(70), offsetSec, this._chordVels(chord, sv(70)), this._rollSec(), keysCh);
        if (useSustain) output.setSustain(true, offsetSec + 0.025, keysCh);
      }
    } else if (step === 0 || step === 4) {
      output.releaseActiveNotes(offsetSec, keysCh);
      output.playNotes(
        chord,
        sv(step === 0 ? 74 : 60),
        offsetSec,
        this._chordVels(chord, sv(step === 0 ? 74 : 60)),
        this._rollSec(),
        keysCh
      );
      if (useSustain) output.setSustain(true, offsetSec + 0.025, keysCh);
    }
  }
}
