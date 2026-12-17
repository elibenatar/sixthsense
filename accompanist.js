import { NOTE_NAMES } from "./analyzer.js";

export function midiToNoteName(midi) {
  const octave = Math.floor(midi / 12) - 1;
  return `${NOTE_NAMES[midi % 12]}${octave}`;
}

export function buildVoicing(root, quality) {
  let bass = 48 + root;
  if (bass > 55) bass -= 12;

  const intervals = quality === "min" ? [0, 3, 7] : quality === "7" ? [0, 4, 7, 10] : [0, 4, 7];
  const chord = intervals.map((i) => 60 + root + i);
  return { bass, chord };
}

export class WebOutput {
  constructor(audioCtx) {
    this.audioCtx = audioCtx;
    this.midiPort = null;
    this.channel = 0;
    this.activeNotes = new Set();
    this.synthVoices = new Map();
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

    if (!this.audioCtx) return;
    const freq = 440 * Math.pow(2, (note - 69) / 12);
    const osc = this.audioCtx.createOscillator();
    const gain = this.audioCtx.createGain();
    osc.type = "triangle";
    osc.frequency.setValueAtTime(freq, this.audioCtx.currentTime);

    const amp = (velocity / 127) * 0.14;
    gain.gain.setValueAtTime(0.001, this.audioCtx.currentTime);
    gain.gain.exponentialRampToValueAtTime(amp, this.audioCtx.currentTime + 0.02);
    gain.gain.exponentialRampToValueAtTime(amp * 0.55, this.audioCtx.currentTime + 0.35);

    osc.connect(gain);
    gain.connect(this.audioCtx.destination);
    osc.start();
    this.synthVoices.set(note, { osc, gain });
  }

  noteOff(note) {
    this.activeNotes.delete(note);
    if (this.midiPort) {
      this.midiPort.send([0x80 | this.channel, note & 0x7f, 0]);
      return;
    }
    const voice = this.synthVoices.get(note);
    if (voice && this.audioCtx) {
      const now = this.audioCtx.currentTime;
      voice.gain.gain.cancelScheduledValues(now);
      voice.gain.gain.setValueAtTime(Math.max(0.001, voice.gain.gain.value), now);
      voice.gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.08);
      voice.osc.stop(now + 0.09);
      this.synthVoices.delete(note);
    }
  }

  playNotes(notes, velocity = 80) {
    for (const n of notes) this.noteOn(n, velocity);
  }

  allNotesOff() {
    for (const n of [...this.activeNotes]) this.noteOff(n);
    if (this.midiPort) {
      this.midiPort.send([0xb0 | this.channel, 123, 0]);
    }
  }
}

export class WebAccompanist {
  constructor(style = "ballad") {
    this.style = style;
    this.defaultBpm = 90;
    this.silenceTimeout = 1.4;
    this.feedbackGuard = true;
    this.currentChord = null;
    this.currentRoot = null;
    this.currentQuality = null;
    this.lastSoundTime = 0;
    this.lastGuitarActivityTime = 0;
    this.lastStepTime = 0;
    this.lastTriggerTime = -10;
    this.stepIndex = 0;
  }

  update(detection, output, nowSec) {
    if (!detection.chordName || detection.root === null) {
      if (this.currentChord && nowSec - this.lastSoundTime > this.silenceTimeout) {
        output.allNotesOff();
        this.currentChord = null;
        this.currentRoot = null;
        this.currentQuality = null;
      }
      return;
    }

    this.lastSoundTime = nowSec;
    if (detection.chordName !== this.currentChord) {
      this.currentChord = detection.chordName;
      this.currentRoot = detection.root;
      this.currentQuality = detection.quality;
      this.stepIndex = 0;
      this.triggerStep(output, true);
      this.lastStepTime = nowSec;
      this.lastTriggerTime = nowSec;
      this.lastGuitarActivityTime = nowSec;
      return;
    }

    if (detection.strumDetected) {
      this.lastGuitarActivityTime = nowSec;
    } else if (this.feedbackGuard && nowSec - this.lastGuitarActivityTime > 2.4) {
      // Prevent open-speaker sustain from keeping itself alive forever after guitar stops.
      output.allNotesOff();
      this.currentChord = null;
      this.currentRoot = null;
      this.currentQuality = null;
      return;
    }

    const bpm = detection.bpm || this.defaultBpm;
    const beatSec = 60 / bpm;
    const sub = this.style === "arpeggio" ? beatSec / 2 : beatSec;

    if (detection.strumDetected && (this.style === "sustained" || this.style === "ballad")) {
      this.triggerStep(output, false);
      this.lastStepTime = nowSec;
      this.lastTriggerTime = nowSec;
      this.stepIndex += 1;
    } else if (this.style !== "sustained" && nowSec - this.lastStepTime >= sub) {
      this.triggerStep(output, false);
      this.lastStepTime = nowSec;
      this.lastTriggerTime = nowSec;
      this.stepIndex += 1;
    }
  }

  triggerStep(output, isNewChord) {
    if (this.currentRoot === null) return;
    const { bass, chord } = buildVoicing(this.currentRoot, this.currentQuality);

    if (this.style === "sustained") {
      if (isNewChord) {
        output.allNotesOff();
        output.noteOn(bass, 75);
        output.playNotes(chord, 70);
      }
      return;
    }

    if (this.style === "ballad") {
      output.allNotesOff();
      if (this.stepIndex % 2 === 0) {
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
      output.allNotesOff();
      output.noteOn(note, 76);
      return;
    }

    if (this.style === "bass") {
      const fifth = bass + 7;
      const note = this.stepIndex % 2 === 0 ? bass : fifth;
      output.allNotesOff();
      output.noteOn(note, 85);
    }
  }
}
