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
    this._visualReleaseTimers = new Map();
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

  setChannel(ch) {
    const next = Math.max(0, Math.min(15, Number(ch) | 0));
    if (next === this.channel) return;
    this.allNotesOff();
    this.channel = next;
  }

  setVoice(program) {
    if (program === "keep" || program === null || program === undefined || Number.isNaN(Number(program))) {
      return;
    }
    if (this.midiPort) {
      this.midiPort.send([0xc0 | this.channel, Number(program) & 0x7f]);
    }
  }

  _clearVisualTimer(note) {
    const tid = this._visualReleaseTimers.get(note);
    if (tid !== undefined) {
      clearTimeout(tid);
      this._visualReleaseTimers.delete(note);
    }
  }

  /**
   * Schedule a note on at `offsetSec` seconds in the future using hardware-accurate timestamps:
   * - Web MIDI: MIDIOutput.send(bytes, performance.now() + offsetSec * 1000)
   * - Browser Synth: audioCtx.currentTime + offsetSec
   */
  noteOn(note, velocity = 80, offsetSec = 0) {
    const off = Math.max(0, offsetSec);
    this._clearVisualTimer(note);
    if (this.activeNotes.has(note)) {
      this.noteOff(note, off);
    }
    this.activeNotes.add(note);

    if (this.midiPort) {
      const ts = performance.now() + off * 1000;
      this.midiPort.send([0x90 | this.channel, note & 0x7f, velocity & 0x7f], ts);
      return;
    }

    if (!this._audioCtx || !this._synthBus) return;
    const when = this._audioCtx.currentTime + off;
    const freq = 440 * Math.pow(2, (note - 69) / 12);
    const osc = this._audioCtx.createOscillator();
    const gain = this._audioCtx.createGain();
    osc.type = "triangle";
    osc.frequency.setValueAtTime(freq, when);

    const amp = (velocity / 127) * 0.14;
    gain.gain.setValueAtTime(0.001, when);
    gain.gain.exponentialRampToValueAtTime(amp, when + 0.018);
    gain.gain.exponentialRampToValueAtTime(amp * 0.55, when + 0.35);

    osc.connect(gain);
    gain.connect(this._synthBus);
    osc.onended = () => {
      osc.disconnect();
      gain.disconnect();
    };
    osc.start(when);
    this.synthVoices.set(note, { osc, gain });
  }

  noteOff(note, offsetSec = 0) {
    const off = Math.max(0, offsetSec);
    this._clearVisualTimer(note);
    if (off <= 0.008) {
      this.activeNotes.delete(note);
    } else {
      const tid = setTimeout(() => {
        this.activeNotes.delete(note);
        this._visualReleaseTimers.delete(note);
      }, off * 1000);
      this._visualReleaseTimers.set(note, tid);
    }

    if (this.midiPort) {
      const ts = performance.now() + off * 1000;
      this.midiPort.send([0x80 | this.channel, note & 0x7f, 0], ts);
      return;
    }

    const voice = this.synthVoices.get(note);
    if (voice && this._audioCtx) {
      const when = this._audioCtx.currentTime + off;
      voice.gain.gain.cancelScheduledValues(when);
      voice.gain.gain.setValueAtTime(Math.max(0.001, voice.gain.gain.value), when);
      voice.gain.gain.exponentialRampToValueAtTime(0.0001, when + 0.08);
      try {
        voice.osc.stop(when + 0.09);
      } catch {
        // Already stopped
      }
      this.synthVoices.delete(note);
    }
  }

  playNotes(notes, velocity = 80, offsetSec = 0) {
    for (const n of notes) this.noteOn(n, velocity, offsetSec);
  }

  releaseActiveNotes(offsetSec = 0) {
    for (const n of [...this.activeNotes]) this.noteOff(n, offsetSec);
  }

  allNotesOff() {
    for (const tid of this._visualReleaseTimers.values()) clearTimeout(tid);
    this._visualReleaseTimers.clear();
    for (const n of [...this.activeNotes]) this.noteOff(n, 0);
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
    this.lookaheadSec = 0.055; // Short 55ms lookahead for tight grooves + instant chord changes
    this.feedbackGuard = false;

    this.currentChord = null;
    this.currentRoot = null;
    this.currentQuality = null;
    this.currentBass = null;
    this.currentVoicing = null;
    this.currentBpm = this.defaultBpm;
    this.lastSoundTime = 0;
    this.lastGuitarActivityTime = 0;
    this.nextStepTime = 0;
    this.lastTriggerTime = -10;
    this.stepIndex = 0;
  }

  reset(output = null) {
    if (output) output.allNotesOff();
    this.currentChord = null;
    this.currentRoot = null;
    this.currentQuality = null;
    this.currentBass = null;
    this.currentVoicing = null;
    this.nextStepTime = 0;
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

  /**
   * Process chord/strum updates from the analysis loop.
   */
  update(detection, output, nowSec) {
    if (!detection.chordName || detection.root === null) {
      if (this.currentChord && nowSec - this.lastSoundTime > this.silenceTimeout) {
        this.reset(output);
      }
      return;
    }

    this.lastSoundTime = nowSec;
    this.currentBpm = detection.bpm || this.defaultBpm;
    const beatSec = 60 / this.currentBpm;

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
      this.triggerStep(output, true, 0, beatSec);
      this.nextStepTime = nowSec + this.subdivisionSec(beatSec);
      this.lastTriggerTime = nowSec;
      this.lastGuitarActivityTime = nowSec;
      return;
    }

    if (detection.strumDetected) {
      this.lastGuitarActivityTime = nowSec;
      if (this.style === "ballad") {
        this.stepIndex += 1;
        this.triggerStep(output, false, 0, beatSec);
        this.nextStepTime = nowSec + this.subdivisionSec(beatSec);
        this.lastTriggerTime = nowSec;
      }
    } else if (this.feedbackGuard && nowSec - this.lastGuitarActivityTime > 2.4) {
      this.reset(output);
    }
  }

  /**
   * Decoupled lookahead scheduler tick (runs independently on a 20ms interval).
   * Schedules rhythmic steps with exact sub-millisecond offsets via audioCtx.currentTime / MIDI timestamps.
   */
  scheduleTick(output, nowSec) {
    if (!this.currentChord || this.style === "sustained") return;
    const beatSec = 60 / (this.currentBpm || this.defaultBpm);

    // Guard against huge catch-up bursts after tab sleep.
    if (this.nextStepTime < nowSec - 0.25) {
      this.nextStepTime = nowSec;
    }

    while (this.nextStepTime <= nowSec + this.lookaheadSec) {
      const offsetSec = Math.max(0, this.nextStepTime - nowSec);
      this.stepIndex += 1;
      this.triggerStep(output, false, offsetSec, beatSec);
      this.lastTriggerTime = this.nextStepTime;
      this.nextStepTime += this.subdivisionSec(beatSec);
    }
  }

  triggerStep(output, isNewChord, offsetSec, beatSec) {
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

    if (this.style === "sustained") {
      if (isNewChord) {
        output.releaseActiveNotes(offsetSec);
        output.noteOn(bass, 75, offsetSec);
        output.playNotes(chord, 70, offsetSec);
      }
      return;
    }

    if (this.style === "ballad") {
      output.releaseActiveNotes(offsetSec);
      if (this.stepIndex % 4 === 0) {
        output.noteOn(bass, 82, offsetSec);
        output.playNotes(chord, 72, offsetSec);
      } else {
        output.playNotes(chord, 58, offsetSec);
      }
      return;
    }

    if (this.style === "arpeggio") {
      const pattern = [bass, ...chord, chord[0] + 12];
      const note = pattern[this.stepIndex % pattern.length];
      output.releaseActiveNotes(offsetSec);
      output.noteOn(note, 76, offsetSec);
      return;
    }

    if (this.style === "bass") {
      const fifth = bass + 7;
      const note = this.stepIndex % 2 === 0 ? bass : fifth;
      output.releaseActiveNotes(offsetSec);
      output.noteOn(note, 85, offsetSec);
      return;
    }

    if (this.style === "reggae_skank") {
      output.releaseActiveNotes(offsetSec);
      if (this.stepIndex % 2 === 1) {
        const dur = Math.min(0.14, beatSec * 0.22);
        output.playNotes(chord, 82, offsetSec);
        for (const n of chord) output.noteOff(n, offsetSec + dur);
      } else if (this.stepIndex % 4 === 0) {
        const dur = Math.min(0.2, beatSec * 0.35);
        output.noteOn(bass, 78, offsetSec);
        output.noteOff(bass, offsetSec + dur);
      }
      return;
    }

    if (this.style === "blues_shuffle") {
      output.releaseActiveNotes(offsetSec);
      const step = this.stepIndex % 4;
      if (step === 0 || step === 1) {
        output.playNotes([bass, bass + 7], step === 0 ? 82 : 68, offsetSec);
      } else {
        output.playNotes([bass, bass + 9], step === 2 ? 80 : 68, offsetSec);
      }
      if (step === 0 || step === 3) {
        output.playNotes(chord.slice(0, 3), step === 0 ? 66 : 58, offsetSec);
      }
      return;
    }

    if (this.style === "alberti") {
      const c0 = chord[0];
      const c1 = chord[1] ?? c0 + 4;
      const c2 = chord[2] ?? c0 + 7;
      const pattern = [c0, c2, c1, c2];
      output.releaseActiveNotes(offsetSec);
      if (this.stepIndex % 4 === 0) output.noteOn(bass, 76, offsetSec);
      output.noteOn(pattern[this.stepIndex % 4], 72, offsetSec);
      return;
    }

    if (this.style === "coldplay_pulse") {
      output.releaseActiveNotes(offsetSec);
      const step = this.stepIndex % 8;
      const vel = step === 0 || step === 4 ? 84 : step % 2 === 0 ? 68 : 60;
      if (step === 0 || step === 4) output.noteOn(bass, 82, offsetSec);
      output.playNotes(chord, vel, offsetSec);
    }
  }
}
