import { NOTE_NAMES } from "./analyzer.js?v=054";

const SUSTAIN_STYLES = new Set(["sustained", "ballad", "arpeggio", "alberti", "coldplay_pulse"]);
const ENERGY_TIERS = ["verse", "build", "chorus"];

export class WebEnergyTracker {
  constructor(verseMax = 0.032, chorusMin = 0.075) {
    this.verseMax = verseMax;
    this.chorusMin = chorusMin;
    this.holdUpSec = 0.55;
    this.holdDownSec = 1.25;
    this.tier = "build";
    this.smoothedRms = 0;
    this.lastTime = null;
    this.candidate = null;
    this.candidateSince = 0;
    this._minPlayingRms = null;
    this._maxPlayingRms = null;
    this._activeSec = 0;
  }

  reset() {
    this.tier = "build";
    this.smoothedRms = 0;
    this.lastTime = null;
    this.candidate = null;
    this.candidateSince = 0;
    this._minPlayingRms = null;
    this._maxPlayingRms = null;
    this._activeSec = 0;
  }

  _effectiveThresholds() {
    if (
      this._activeSec >= 1.2 &&
      this._minPlayingRms !== null &&
      this._maxPlayingRms !== null &&
      this._maxPlayingRms >= this._minPlayingRms * 1.6
    ) {
      const span = this._maxPlayingRms - this._minPlayingRms;
      const effVerse = Math.max(0.005, this._minPlayingRms + span * 0.3);
      const effChorus = Math.max(effVerse * 1.45, this._minPlayingRms + span * 0.68);
      return [effVerse, effChorus];
    }
    return [this.verseMax, this.chorusMin];
  }

  update(rms, nowSec) {
    const dt = this.lastTime === null ? 0.03 : Math.max(0.005, Math.min(0.2, nowSec - this.lastTime));
    this.lastTime = nowSec;
    if (rms <= 0.003) return this.tier;

    this._activeSec += dt;

    const tau = rms > this.smoothedRms ? 0.35 : 0.9;
    const alpha = 1 - Math.exp(-dt / tau);
    this.smoothedRms = this.smoothedRms === 0 ? rms : (1 - alpha) * this.smoothedRms + alpha * rms;

    // Auto-adapt Verse/Chorus thresholds to the player's actual mic loudness range.
    if (this._minPlayingRms === null || this.smoothedRms < this._minPlayingRms) {
      this._minPlayingRms = this.smoothedRms;
    } else {
      const relaxMin = 1 - Math.exp(-dt / 18);
      this._minPlayingRms += (this.smoothedRms - this._minPlayingRms) * relaxMin;
    }

    if (this._maxPlayingRms === null || this.smoothedRms > this._maxPlayingRms) {
      this._maxPlayingRms = this.smoothedRms;
    } else {
      const relaxMax = 1 - Math.exp(-dt / 18);
      this._maxPlayingRms += (this.smoothedRms - this._maxPlayingRms) * relaxMax;
    }

    const [effVerse, effChorus] = this._effectiveThresholds();

    let target = this.tier;
    if (this.tier === "verse") {
      if (this.smoothedRms >= effChorus) target = "chorus";
      else if (this.smoothedRms >= effVerse * 1.25) target = "build";
    } else if (this.tier === "chorus") {
      if (this.smoothedRms <= effVerse) target = "verse";
      else if (this.smoothedRms <= effChorus * 0.85) target = "build";
    } else {
      if (this.smoothedRms >= effChorus) target = "chorus";
      else if (this.smoothedRms <= effVerse) target = "verse";
    }

    if (target === this.tier) {
      this.candidate = null;
      return this.tier;
    }
    if (target !== this.candidate) {
      this.candidate = target;
      this.candidateSince = nowSec;
      return this.tier;
    }

    const rampUp = ENERGY_TIERS.indexOf(target) > ENERGY_TIERS.indexOf(this.tier);
    const reqHold = rampUp ? this.holdUpSec : this.holdDownSec;
    if (nowSec - this.candidateSince >= reqHold) {
      this.tier = target;
      this.candidate = null;
    }
    return this.tier;
  }
}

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
    this._drumBus = null;
    this._noiseBuffer = null;
    this.midiPort = null;
    this.channel = 0;
    this._channelNotes = new Map(); // ch -> Set<note>
    this._channelSustain = new Map(); // ch -> bool
    this._touchedChannels = new Set([0]);
    this.synthVoices = new Map(); // `${ch}:${note}` -> { osc, gain }
    this._sustainedSynthVoices = new Map(); // ch -> Set<voiceObj>
    this._visualReleaseTimers = new Map(); // `${ch}:${note}` -> timerId
    if (audioCtx) this.setAudioContext(audioCtx);
  }

  get activeNotes() {
    const out = new Set();
    for (const [ch, notes] of this._channelNotes.entries()) {
      if (ch === 9) continue; // Exclude Ch 10 drums from piano keyboard highlight
      for (const n of notes) out.add(n);
    }
    return out;
  }

  get sustainDown() {
    return Boolean(this._channelSustain.get(this.channel));
  }

  _resolveCh(ch) {
    const c = ch === null || ch === undefined ? this.channel : Math.max(0, Math.min(15, Number(ch) | 0));
    this._touchedChannels.add(c);
    return c;
  }

  setAudioContext(audioCtx) {
    this._audioCtx = audioCtx;
    this._synthBus = null;
    this._drumBus = null;
    this._noiseBuffer = null;
    if (!audioCtx) return;

    // Shared limiter + master gain for both synth keys/bass and synthesized drums.
    const comp = audioCtx.createDynamicsCompressor();
    comp.threshold.value = -14;
    comp.knee.value = 18;
    comp.ratio.value = 6;
    comp.attack.value = 0.004;
    comp.release.value = 0.12;

    const master = audioCtx.createGain();
    master.gain.value = 0.85;
    comp.connect(master);
    master.connect(audioCtx.destination);

    const filter = audioCtx.createBiquadFilter();
    filter.type = "lowpass";
    filter.frequency.value = 3200;
    filter.connect(comp);

    this._synthBus = filter;
    this._drumBus = comp;

    // Pre-generate 0.5s white noise buffer for snare, hi-hat, and crash drums.
    const len = Math.floor(audioCtx.sampleRate * 0.5);
    const buf = audioCtx.createBuffer(1, len, audioCtx.sampleRate);
    const data = buf.getChannelData(0);
    for (let i = 0; i < len; i++) data[i] = Math.random() * 2 - 1;
    this._noiseBuffer = buf;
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
    this._touchedChannels.add(next);
  }

  setVoice(program, channel = null) {
    if (program === "keep" || program === null || program === undefined || Number.isNaN(Number(program))) {
      return;
    }
    const ch = this._resolveCh(channel);
    if (this.midiPort) {
      this.midiPort.send([0xc0 | ch, Number(program) & 0x7f]);
    }
  }

  setSustain(down, offsetSec = 0, channel = null) {
    const ch = this._resolveCh(channel);
    const off = Math.max(0, offsetSec);
    const next = Boolean(down);
    this._channelSustain.set(ch, next);

    if (this.midiPort) {
      const ts = performance.now() + off * 1000;
      this.midiPort.send([0xb0 | ch, 64, next ? 127 : 0], ts);
      return;
    }

    const sustained = this._sustainedSynthVoices.get(ch);
    if (!next && this._audioCtx && sustained && sustained.size > 0) {
      const when = this._audioCtx.currentTime + off;
      for (const voice of sustained) {
        try {
          voice.gain.gain.cancelScheduledValues(when);
          voice.gain.gain.setValueAtTime(Math.max(0.001, voice.gain.gain.value), when);
          voice.gain.gain.exponentialRampToValueAtTime(0.0001, when + 0.09);
          voice.osc.stop(when + 0.1);
        } catch {
          // Already stopped
        }
      }
      sustained.clear();
    }
  }

  _clearVisualTimer(key) {
    const tid = this._visualReleaseTimers.get(key);
    if (tid !== undefined) {
      clearTimeout(tid);
      this._visualReleaseTimers.delete(key);
    }
  }

  _playSynthDrum(note, velocity, when) {
    if (!this._audioCtx || !this._drumBus) return;
    const ctx = this._audioCtx;
    const velGain = (velocity / 127) * 0.42;

    if (note === 36) {
      // Punchy Kick Drum
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(135, when);
      osc.frequency.exponentialRampToValueAtTime(42, when + 0.11);
      gain.gain.setValueAtTime(velGain * 1.15, when);
      gain.gain.exponentialRampToValueAtTime(0.001, when + 0.22);
      osc.connect(gain);
      gain.connect(this._drumBus);
      osc.onended = () => {
        osc.disconnect();
        gain.disconnect();
      };
      osc.start(when);
      osc.stop(when + 0.23);
      return;
    }

    if (note === 38 && this._noiseBuffer) {
      // Snare Drum (bandpass noise + body tone)
      const noise = ctx.createBufferSource();
      noise.buffer = this._noiseBuffer;
      const bp = ctx.createBiquadFilter();
      bp.type = "bandpass";
      bp.frequency.value = 1800;
      const nGain = ctx.createGain();
      nGain.gain.setValueAtTime(velGain * 0.7, when);
      nGain.gain.exponentialRampToValueAtTime(0.001, when + 0.14);
      noise.connect(bp);
      bp.connect(nGain);
      nGain.connect(this._drumBus);
      noise.onended = () => {
        noise.disconnect();
        bp.disconnect();
        nGain.disconnect();
      };
      noise.start(when);
      noise.stop(when + 0.15);

      const body = ctx.createOscillator();
      const bGain = ctx.createGain();
      body.type = "triangle";
      body.frequency.setValueAtTime(185, when);
      body.frequency.exponentialRampToValueAtTime(110, when + 0.06);
      bGain.gain.setValueAtTime(velGain * 0.45, when);
      bGain.gain.exponentialRampToValueAtTime(0.001, when + 0.09);
      body.connect(bGain);
      bGain.connect(this._drumBus);
      body.onended = () => {
        body.disconnect();
        bGain.disconnect();
      };
      body.start(when);
      body.stop(when + 0.1);
      return;
    }

    if (this._noiseBuffer) {
      // Hi-Hat (42 closed, 46 open) or Crash (49)
      const isCrash = note === 49;
      const isOpen = note === 46;
      const dur = isCrash ? 0.45 : isOpen ? 0.19 : 0.04;
      const noise = ctx.createBufferSource();
      noise.buffer = this._noiseBuffer;
      const hp = ctx.createBiquadFilter();
      hp.type = "highpass";
      hp.frequency.value = isCrash ? 4500 : 7200;
      const gain = ctx.createGain();
      gain.gain.setValueAtTime(velGain * (isCrash ? 0.42 : 0.28), when);
      gain.gain.exponentialRampToValueAtTime(0.001, when + dur);
      noise.connect(hp);
      hp.connect(gain);
      gain.connect(this._drumBus);
      noise.onended = () => {
        noise.disconnect();
        hp.disconnect();
        gain.disconnect();
      };
      noise.start(when);
      noise.stop(when + dur + 0.01);
    }
  }

  noteOn(note, velocity = 80, offsetSec = 0, channel = null) {
    const ch = this._resolveCh(channel);
    const off = Math.max(0, offsetSec);
    const key = `${ch}:${note}`;
    this._clearVisualTimer(key);

    let set = this._channelNotes.get(ch);
    if (!set) {
      set = new Set();
      this._channelNotes.set(ch, set);
    }
    if (set.has(note)) {
      this.noteOff(note, off, ch);
    }
    set.add(note);

    if (this.midiPort) {
      const ts = performance.now() + off * 1000;
      this.midiPort.send([0x90 | ch, note & 0x7f, velocity & 0x7f], ts);
      return;
    }

    if (!this._audioCtx || !this._synthBus) return;
    const when = this._audioCtx.currentTime + off;

    // Built-in Web Audio Drum Kit on Channel 10 (index 9)!
    if (ch === 9) {
      this._playSynthDrum(note, velocity, when);
      return;
    }

    const freq = 440 * Math.pow(2, (note - 69) / 12);
    const osc = this._audioCtx.createOscillator();
    const gain = this._audioCtx.createGain();
    const isBassChannel = ch !== this.channel;
    osc.type = isBassChannel ? "sine" : "triangle";
    osc.frequency.setValueAtTime(freq, when);

    const amp = (velocity / 127) * (isBassChannel ? 0.24 : 0.14);
    gain.gain.setValueAtTime(0.001, when);
    gain.gain.exponentialRampToValueAtTime(amp, when + 0.016);
    gain.gain.exponentialRampToValueAtTime(amp * (isBassChannel ? 0.45 : 0.55), when + 0.35);

    osc.connect(gain);
    gain.connect(this._synthBus);
    const voiceObj = { osc, gain };
    osc.onended = () => {
      const sust = this._sustainedSynthVoices.get(ch);
      if (sust) sust.delete(voiceObj);
      osc.disconnect();
      gain.disconnect();
    };
    osc.start(when);
    this.synthVoices.set(key, voiceObj);
  }

  noteOff(note, offsetSec = 0, channel = null) {
    const ch = this._resolveCh(channel);
    const off = Math.max(0, offsetSec);
    const key = `${ch}:${note}`;
    this._clearVisualTimer(key);

    const set = this._channelNotes.get(ch);
    if (set) {
      if (off <= 0.008) {
        set.delete(note);
      } else {
        const tid = setTimeout(() => {
          set.delete(note);
          this._visualReleaseTimers.delete(key);
        }, off * 1000);
        this._visualReleaseTimers.set(key, tid);
      }
    }

    if (this.midiPort) {
      const ts = performance.now() + off * 1000;
      this.midiPort.send([0x80 | ch, note & 0x7f, 0], ts);
      return;
    }

    if (ch === 9) return; // Synthesized drums are one-shot envelopes

    const voice = this.synthVoices.get(key);
    if (voice && this._audioCtx) {
      const when = this._audioCtx.currentTime + off;
      this.synthVoices.delete(key);
      if (this._channelSustain.get(ch)) {
        let sust = this._sustainedSynthVoices.get(ch);
        if (!sust) {
          sust = new Set();
          this._sustainedSynthVoices.set(ch, sust);
        }
        sust.add(voice);
        voice.gain.gain.cancelScheduledValues(when);
        voice.gain.gain.setValueAtTime(Math.max(0.001, voice.gain.gain.value), when);
        voice.gain.gain.exponentialRampToValueAtTime(0.0001, when + 0.95);
        try {
          voice.osc.stop(when + 0.98);
        } catch {
          // Already stopped
        }
      } else {
        voice.gain.gain.cancelScheduledValues(when);
        voice.gain.gain.setValueAtTime(Math.max(0.001, voice.gain.gain.value), when);
        voice.gain.gain.exponentialRampToValueAtTime(0.0001, when + 0.08);
        try {
          voice.osc.stop(when + 0.09);
        } catch {
          // Already stopped
        }
      }
    }
  }

  playNotes(notes, velocity = 80, offsetSec = 0, velocities = null, rollSec = 0, channel = null) {
    for (let i = 0; i < notes.length; i++) {
      const vel = velocities ? velocities[i] : velocity;
      this.noteOn(notes[i], vel, offsetSec + i * rollSec, channel);
    }
  }

  releaseActiveNotes(offsetSec = 0, channel = null) {
    if (channel !== null && channel !== undefined) {
      const ch = this._resolveCh(channel);
      const set = this._channelNotes.get(ch);
      if (set) {
        for (const n of [...set]) this.noteOff(n, offsetSec, ch);
      }
      return;
    }
    for (const [ch, set] of this._channelNotes.entries()) {
      for (const n of [...set]) this.noteOff(n, offsetSec, ch);
    }
  }

  allNotesOff() {
    for (const tid of this._visualReleaseTimers.values()) clearTimeout(tid);
    this._visualReleaseTimers.clear();
    for (const ch of [...this._touchedChannels]) {
      this.setSustain(false, 0, ch);
      this.releaseActiveNotes(0, ch);
      if (this.midiPort) {
        this.midiPort.send([0xb0 | ch, 123, 0]);
      }
    }
  }
}

export class WebAccompanist {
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
    this.defaultBpm = 90;
    this.silenceTimeout = 1.4;
    this.lookaheadSec = 0.055;
    this.feedbackGuard = true;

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

  _humanVel(base, spread = 5) {
    if (!this.humanize) return Math.max(1, Math.min(127, base));
    const delta = Math.round((Math.random() * 2 - 1) * spread);
    return Math.max(20, Math.min(120, base + delta));
  }

  _chordVelocities(notes, base) {
    if (!this.humanize || notes.length === 0) {
      return notes.map(() => Math.max(1, Math.min(127, base)));
    }
    const last = notes.length - 1;
    return notes.map((_, i) => {
      const bias = i === last ? 5 : i > 0 ? -2 : 0;
      return this._humanVel(base + bias, 5);
    });
  }

  _chordRollSec(tight = false) {
    if (!this.humanize) return 0;
    return tight ? 0.002 + Math.random() * 0.003 : 0.007 + Math.random() * 0.006;
  }

  _microJitterSec() {
    return this.humanize ? Math.random() * 0.006 : 0;
  }

  get effectiveStyle() {
    if (!this.dynamicEnergy) return this.style;
    if (this.energy.tier === "verse") return "sustained";
    if (this.energy.tier === "chorus") return "coldplay_pulse";
    return this.style;
  }

  _velScale() {
    if (!this.dynamicEnergy) return 1.0;
    if (this.energy.tier === "verse") return 0.78;
    if (this.energy.tier === "chorus") return 1.18;
    return 1.0;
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
    this.energy.reset();
    this._appliedEnergyVoice = null;
  }

  subdivisionSec(beatSec) {
    const eff = this.effectiveStyle;
    if (["arpeggio", "reggae_skank", "alberti", "coldplay_pulse"].includes(eff)) {
      return beatSec / 2;
    }
    if (eff === "blues_shuffle") {
      return beatSec * (this.stepIndex % 2 === 0 ? 0.6 : 0.4);
    }
    return beatSec;
  }

  update(detection, output, nowSec) {
    if (!detection.chordName || detection.root === null) {
      if (this.currentChord && nowSec - this.lastSoundTime > this.silenceTimeout) {
        this.reset(output);
      }
      return;
    }

    this.lastSoundTime = nowSec;
    const prevTier = this.energy.tier;
    if (this.dynamicEnergy) this.energy.update(detection.rms, nowSec);
    const tierChanged = this.dynamicEnergy && this.energy.tier !== prevTier;

    this.currentBpm = detection.bpm || this.defaultBpm;
    const beatSec = 60 / this.currentBpm;

    if (detection.chordName !== this.currentChord || tierChanged) {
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
      }
      if (this.dynamicEnergy && this.baseVoice !== "keep") {
        const targetVoice = this.energy.tier === "verse" ? "48" : this.baseVoice;
        if (targetVoice !== this._appliedEnergyVoice) {
          output.setVoice(targetVoice);
          this._appliedEnergyVoice = targetVoice;
        }
      }
      this.stepIndex = 0;
      this.triggerStep(output, true, 0, beatSec);
      this.nextStepTime = nowSec + this.subdivisionSec(beatSec);
      this.lastTriggerTime = nowSec;
      this.lastGuitarActivityTime = nowSec;
      return;
    }

    if (detection.strumDetected) {
      this.lastGuitarActivityTime = nowSec;
      if (this.effectiveStyle === "ballad") {
        this.stepIndex += 1;
        this.triggerStep(output, false, 0, beatSec);
        this.nextStepTime = nowSec + this.subdivisionSec(beatSec);
        this.lastTriggerTime = nowSec;
      }
    } else if (this.feedbackGuard && nowSec - this.lastGuitarActivityTime > 2.4) {
      this.reset(output);
    }
  }

  scheduleTick(output, nowSec) {
    if (!this.currentChord || this.effectiveStyle === "sustained") return;
    const beatSec = 60 / (this.currentBpm || this.defaultBpm);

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
    const chord = [...this.currentVoicing];
    const eff = this.effectiveStyle;
    const scale = this._velScale();
    const sv = (v) => Math.max(20, Math.min(124, Math.round(v * scale)));

    if (this.dynamicEnergy && this.energy.tier === "chorus" && chord.length > 0) {
      const topOct = chord[0] + 12;
      if (topOct <= 84 && !chord.includes(topOct)) chord.push(topOct);
    }

    const useSustain = this.sustainPedal && SUSTAIN_STYLES.has(eff);
    if (!useSustain) {
      if (output.sustainDown) output.setSustain(false, offsetSec);
    } else if (isNewChord) {
      output.setSustain(false, offsetSec);
    }

    const jitter = isNewChord ? 0 : this._microJitterSec();
    const t0 = offsetSec + jitter;

    if (eff === "sustained") {
      if (isNewChord) {
        output.releaseActiveNotes(t0);
        const all = [bass, ...chord];
        const vels = [this._humanVel(sv(75)), ...this._chordVelocities(chord, sv(70))];
        output.playNotes(all, sv(70), t0, vels, this._chordRollSec());
        if (useSustain) output.setSustain(true, t0 + 0.025);
      }
      return;
    }

    if (eff === "ballad") {
      output.releaseActiveNotes(t0);
      if (this.stepIndex % 4 === 0) {
        const all = [bass, ...chord];
        const vels = [this._humanVel(sv(82)), ...this._chordVelocities(chord, sv(72))];
        output.playNotes(all, sv(72), t0, vels, this._chordRollSec());
      } else {
        const vels = this._chordVelocities(chord, sv(58));
        output.playNotes(chord, sv(58), t0, vels, this._chordRollSec());
      }
      if (useSustain) output.setSustain(true, t0 + 0.025);
      return;
    }

    if (eff === "arpeggio") {
      const pattern = [bass, ...chord, chord[0] + 12];
      const idx = this.stepIndex % pattern.length;
      const note = pattern[idx];
      output.releaseActiveNotes(t0);
      output.noteOn(note, this._humanVel(sv(idx === 0 ? 80 : 72)), t0);
      if (useSustain) output.setSustain(true, t0 + 0.02);
      return;
    }

    if (eff === "bass") {
      const fifth = bass + 7;
      const isRoot = this.stepIndex % 2 === 0;
      output.releaseActiveNotes(t0);
      output.noteOn(isRoot ? bass : fifth, this._humanVel(sv(isRoot ? 85 : 77)), t0);
      return;
    }

    if (eff === "reggae_skank") {
      output.releaseActiveNotes(t0);
      if (this.stepIndex % 2 === 1) {
        const dur = Math.min(0.14, beatSec * 0.22);
        const vels = this._chordVelocities(chord, sv(82));
        const roll = this._chordRollSec(true);
        output.playNotes(chord, sv(82), t0, vels, roll);
        for (const n of chord) output.noteOff(n, t0 + dur);
      } else if (this.stepIndex % 4 === 0) {
        const dur = Math.min(0.2, beatSec * 0.35);
        output.noteOn(bass, this._humanVel(sv(78)), t0);
        output.noteOff(bass, t0 + dur);
      }
      return;
    }

    if (eff === "blues_shuffle") {
      output.releaseActiveNotes(t0);
      const step = this.stepIndex % 4;
      if (step === 0 || step === 1) {
        output.playNotes([bass, bass + 7], this._humanVel(sv(step === 0 ? 82 : 68)), t0);
      } else {
        output.playNotes([bass, bass + 9], this._humanVel(sv(step === 2 ? 80 : 68)), t0);
      }
      if (step === 0 || step === 3) {
        const rh = chord.slice(0, 3);
        const vels = this._chordVelocities(rh, sv(step === 0 ? 66 : 58));
        output.playNotes(rh, sv(62), t0, vels, this._chordRollSec(true));
      }
      return;
    }

    if (eff === "alberti") {
      const c0 = chord[0];
      const c1 = chord[1] ?? c0 + 4;
      const c2 = chord[2] ?? c0 + 7;
      const pattern = [c0, c2, c1, c2];
      output.releaseActiveNotes(t0);
      if (this.stepIndex % 4 === 0) output.noteOn(bass, this._humanVel(sv(76)), t0);
      output.noteOn(pattern[this.stepIndex % 4], this._humanVel(sv(70)), t0);
      if (useSustain) output.setSustain(true, t0 + 0.02);
      return;
    }

    if (eff === "coldplay_pulse") {
      output.releaseActiveNotes(t0);
      const step = this.stepIndex % 8;
      const baseVel = step === 0 || step === 4 ? 84 : step % 2 === 0 ? 68 : 60;
      const roll = this._chordRollSec(true);
      if (step === 0 || step === 4) {
        const all = [bass, ...chord];
        const vels = [this._humanVel(sv(82)), ...this._chordVelocities(chord, sv(baseVel))];
        output.playNotes(all, sv(baseVel), t0, vels, roll);
      } else {
        const vels = this._chordVelocities(chord, sv(baseVel));
        output.playNotes(chord, sv(baseVel), t0, vels, roll);
      }
      if (useSustain) output.setSustain(true, t0 + 0.02);
    }
  }
}
