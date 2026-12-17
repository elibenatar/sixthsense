import { NOTE_NAMES } from "./analyzer.js";

export function midiToNoteName(midi) {
  const octave = Math.floor(midi / 12) - 1;
  return `${NOTE_NAMES[((midi % 12) + 12) % 12]}${octave}`;
}

function chordIntervals(quality) {
  if (quality === "min") return [0, 3, 7];
  if (quality === "7") return [0, 4, 7, 10];
  return [0, 4, 7];
}

function candidateInversions(root, quality) {
  const intervals = chordIntervals(quality);
  const base = intervals.map((iv) => 60 + root + iv);
  const candidates = [];

  for (const octShift of [-12, 0, 12]) {
    const shifted = base.map((n) => n + octShift);
    for (let inv = 0; inv < shifted.length; inv++) {
      const voicing = [...shifted];
      for (let k = 0; k < inv; k++) voicing[k] += 12;
      voicing.sort((a, b) => a - b);
      if (voicing[0] >= 55 && voicing[voicing.length - 1] <= 79) {
        candidates.push(voicing);
      }
    }
  }
  if (candidates.length === 0) {
    candidates.push(base.map((n) => (n > 79 ? n - 12 : n)));
  }
  return candidates;
}

export function buildVoicing(root, quality, prevChord = null, voiceLeading = true) {
  let bass = 48 + root;
  if (bass > 55) bass -= 12;

  if (!voiceLeading || !prevChord || prevChord.length === 0) {
    const intervals = chordIntervals(quality);
    const chord = intervals.map((i) => 60 + root + i);
    return { bass, chord };
  }

  const candidates = candidateInversions(root, quality);
  let best = candidates[0];
  let bestCost = Infinity;

  for (const voicing of candidates) {
    let move = 0;
    for (const n of voicing) {
      let minD = Infinity;
      for (const p of prevChord) minD = Math.min(minD, Math.abs(n - p));
      move += minD;
    }
    for (const p of prevChord) {
      let minD = Infinity;
      for (const n of voicing) minD = Math.min(minD, Math.abs(p - n));
      move += minD;
    }
    const center = voicing.reduce((a, b) => a + b, 0) / voicing.length;
    const cost = move + 0.15 * Math.abs(center - 65);
    if (cost < bestCost) {
      bestCost = cost;
      best = voicing;
    }
  }

  return { bass, chord: best };
}

export class WebOutput {
  constructor(audioCtx) {
    this._audioCtx = null;
    this._synthBus = null;
    this.midiPort = null;
    this.channel = 0;
    this.activeNotes = new Set();
    this.synthVoices = new Map();
    if (audioCtx) this.setAudioContext(audioCtx);
  }

  setAudioContext(audioCtx) {
    this._audioCtx = audioCtx;
    this._synthBus = null;
    if (!audioCtx) return;

    // Warm low-pass + limiter bus prevents clipping when 4-5 synth notes play together.
    const filter = audioCtx.createBiquadFilter();
    filter.type = "lowpass";
    filter.frequency.value = 3200;

    const comp = audioCtx.createDynamicsCompressor();
    comp.threshold.value = -14;
    comp.knee.value = 18;
    comp.ratio.value = 6;
    comp.attack.value = 0.005;
    comp.release.value = 0.12;

    const master = audioCtx.createGain();
    master.gain.value = 0.85;

    filter.connect(comp);
    comp.connect(master);
    master.connect(audioCtx.destination);
    this._synthBus = filter;
  }

  setMidiPort(port) {
    this.allNotesOff();
    this.midiPort = port;
  }

  setVoice(program) {
    if (this.midiPort) {
      this.midiPort.send([0xc0 | this.channel, program & 0x7f]);
    }
  }

  noteOn(note, velocity = 80) {
    if (this.activeNotes.has(note)) this.noteOff(note);
    this.activeNotes.add(note);

    if (this.midiPort) {
      this.midiPort.send([0x90 | this.channel, note & 0x7f, velocity & 0x7f]);
      return;
    }

    if (!this._audioCtx || !this._synthBus) return;
    const now = this._audioCtx.currentTime;
    const freq = 440 * Math.pow(2, (note - 69) / 12);
    const osc = this._audioCtx.createOscillator();
    const gain = this._audioCtx.createGain();
    osc.type = "triangle";
    osc.frequency.setValueAtTime(freq, now);

    const amp = (velocity / 127) * 0.14;
    gain.gain.setValueAtTime(0.001, now);
    gain.gain.exponentialRampToValueAtTime(amp, now + 0.018);
    gain.gain.exponentialRampToValueAtTime(amp * 0.55, now + 0.35);

    osc.connect(gain);
    gain.connect(this._synthBus);
    osc.onended = () => {
      osc.disconnect();
      gain.disconnect();
    };
    osc.start(now);
    this.synthVoices.set(note, { osc, gain });
  }

  noteOff(note) {
    this.activeNotes.delete(note);
    if (this.midiPort) {
      this.midiPort.send([0x80 | this.channel, note & 0x7f, 0]);
      return;
    }
    const voice = this.synthVoices.get(note);
    if (voice && this._audioCtx) {
      const now = this._audioCtx.currentTime;
      voice.gain.gain.cancelScheduledValues(now);
      voice.gain.gain.setValueAtTime(Math.max(0.001, voice.gain.gain.value), now);
      voice.gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.08);
      try {
        voice.osc.stop(now + 0.09);
      } catch {
        // Already stopped
      }
      this.synthVoices.delete(note);
    }
  }

  playNotes(notes, velocity = 80) {
    for (const n of notes) this.noteOn(n, velocity);
  }

  releaseActiveNotes() {
    for (const n of [...this.activeNotes]) this.noteOff(n);
  }

  allNotesOff() {
    this.releaseActiveNotes();
    if (this.midiPort) {
      this.midiPort.send([0xb0 | this.channel, 123, 0]);
    }
  }
}

export class WebAccompanist {
  constructor(style = "ballad", voiceLeading = true) {
    this.style = style;
    this.voiceLeading = voiceLeading;
    this.defaultBpm = 90;
    this.silenceTimeout = 1.4;
    this.feedbackGuard = false;

    this.currentChord = null;
    this.currentRoot = null;
    this.currentQuality = null;
    this.currentBass = null;
    this.currentVoicing = null;
    this.lastSoundTime = 0;
    this.lastGuitarActivityTime = 0;
    this.lastStepTime = 0;
    this.lastTriggerTime = -10;
    this.staccatoOffTime = null;
    this.stepIndex = 0;
  }

  reset(output = null) {
    if (output) output.allNotesOff();
    this.currentChord = null;
    this.currentRoot = null;
    this.currentQuality = null;
    this.currentBass = null;
    this.currentVoicing = null;
    this.staccatoOffTime = null;
    this.stepIndex = 0;
  }

  subdivisionSec(beatSec) {
    if (["arpeggio", "reggae_skank", "alberti", "coldplay_pulse"].includes(this.style)) {
      return beatSec / 2;
    }
    if (this.style === "blues_shuffle") {
      return beatSec * (this.stepIndex % 2 === 0 ? 0.6 : 0.4);
    }
    return beatSec;
  }

  update(detection, output, nowSec) {
    if (this.staccatoOffTime !== null && nowSec >= this.staccatoOffTime) {
      output.releaseActiveNotes();
      this.staccatoOffTime = null;
    }

    if (!detection.chordName || detection.root === null) {
      if (this.currentChord && nowSec - this.lastSoundTime > this.silenceTimeout) {
        this.reset(output);
      }
      return;
    }

    this.lastSoundTime = nowSec;
    const bpm = detection.bpm || this.defaultBpm;
    const beatSec = 60 / bpm;

    if (detection.chordName !== this.currentChord) {
      this.currentChord = detection.chordName;
      this.currentRoot = detection.root;
      this.currentQuality = detection.quality;
      const { bass, chord } = buildVoicing(
        detection.root,
        detection.quality,
        this.currentVoicing,
        this.voiceLeading
      );
      this.currentBass = bass;
      this.currentVoicing = chord;
      this.stepIndex = 0;
      this.triggerStep(output, true, nowSec, beatSec);
      this.lastStepTime = nowSec;
      this.lastTriggerTime = nowSec;
      this.lastGuitarActivityTime = nowSec;
      return;
    }

    if (detection.strumDetected) {
      this.lastGuitarActivityTime = nowSec;
    } else if (this.feedbackGuard && nowSec - this.lastGuitarActivityTime > 2.4) {
      this.reset(output);
      return;
    }

    const sub = this.subdivisionSec(beatSec);
    if (detection.strumDetected && (this.style === "sustained" || this.style === "ballad")) {
      this.stepIndex += 1;
      this.triggerStep(output, false, nowSec, beatSec);
      this.lastStepTime = nowSec;
      this.lastTriggerTime = nowSec;
    } else if (this.style !== "sustained" && nowSec - this.lastStepTime >= sub) {
      this.stepIndex += 1;
      this.triggerStep(output, false, nowSec, beatSec);
      this.lastStepTime = nowSec;
      this.lastTriggerTime = nowSec;
    }
  }

  triggerStep(output, isNewChord, nowSec, beatSec) {
    if (this.currentRoot === null) return;
    if (this.currentBass === null || !this.currentVoicing) {
      const { bass, chord } = buildVoicing(
        this.currentRoot,
        this.currentQuality,
        this.currentVoicing,
        this.voiceLeading
      );
      this.currentBass = bass;
      this.currentVoicing = chord;
    }
    const bass = this.currentBass;
    const chord = this.currentVoicing;
    this.staccatoOffTime = null;

    if (this.style === "sustained") {
      if (isNewChord) {
        output.releaseActiveNotes();
        output.noteOn(bass, 75);
        output.playNotes(chord, 70);
      }
      return;
    }

    if (this.style === "ballad") {
      output.releaseActiveNotes();
      if (this.stepIndex % 4 === 0) {
        output.noteOn(bass, 82);
        output.playNotes(chord, 72);
      } else {
        output.playNotes(chord, 58);
      }
      return;
    }

    if (this.style === "arpeggio") {
      const pattern = [bass, ...chord, chord[0] + 12];
      const note = pattern[this.stepIndex % pattern.length];
      output.releaseActiveNotes();
      output.noteOn(note, 76);
      return;
    }

    if (this.style === "bass") {
      const fifth = bass + 7;
      const note = this.stepIndex % 2 === 0 ? bass : fifth;
      output.releaseActiveNotes();
      output.noteOn(note, 85);
      return;
    }

    if (this.style === "reggae_skank") {
      output.releaseActiveNotes();
      if (this.stepIndex % 2 === 1) {
        output.playNotes(chord, 82);
        this.staccatoOffTime = nowSec + Math.min(0.14, beatSec * 0.22);
      } else if (this.stepIndex % 4 === 0) {
        output.noteOn(bass, 78);
        this.staccatoOffTime = nowSec + Math.min(0.2, beatSec * 0.35);
      }
      return;
    }

    if (this.style === "blues_shuffle") {
      output.releaseActiveNotes();
      const step = this.stepIndex % 4;
      if (step === 0 || step === 1) {
        output.playNotes([bass, bass + 7], step === 0 ? 82 : 68);
      } else {
        output.playNotes([bass, bass + 9], step === 2 ? 80 : 68);
      }
      if (step === 0 || step === 3) {
        output.playNotes(chord.slice(0, 3), step === 0 ? 66 : 58);
      }
      return;
    }

    if (this.style === "alberti") {
      const c0 = chord[0];
      const c1 = chord[1] ?? c0 + 4;
      const c2 = chord[2] ?? c0 + 7;
      const pattern = [c0, c2, c1, c2];
      output.releaseActiveNotes();
      if (this.stepIndex % 4 === 0) output.noteOn(bass, 76);
      output.noteOn(pattern[this.stepIndex % 4], 72);
      return;
    }

    if (this.style === "coldplay_pulse") {
      output.releaseActiveNotes();
      const step = this.stepIndex % 8;
      const vel = step === 0 || step === 4 ? 84 : step % 2 === 0 ? 68 : 60;
      if (step === 0 || step === 4) output.noteOn(bass, 82);
      output.playNotes(chord, vel);
    }
  }
}
