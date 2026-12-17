const MINOR_PENT = [0, 3, 5, 7, 10, 12];

function toPianoRegister(midiNote) {
  let note = midiNote;
  while (note < 60) note += 12;
  while (note > 84) note -= 12;
  return note;
}

function harmonizeThird(midiNote, keyRoot) {
  const rel = ((midiNote - keyRoot) % 12 + 12) % 12;
  const interval = rel === 0 || rel === 5 || rel === 7 ? 4 : 3;
  return Math.min(90, midiNote + interval);
}

export class WebRiffTrader {
  constructor(mode = "trade_mirror") {
    this.mode = mode;
    this.pauseHandoffSec = 0.45;
    this.minNoteSec = 0.06;
    this.lookaheadSec = 0.055;

    this.phase = "listening";
    this.captured = [];
    this.activeNote = null;
    this.activeNoteSince = 0;
    this.lastSoundTime = 0;

    this.responseQueue = [];
    this.responseIdx = 0;
    this.nextEventTime = 0;
    this.lastTriggerTime = -10;
  }

  reset(output = null) {
    if (output) output.allNotesOff();
    this.phase = "listening";
    this.captured = [];
    this.activeNote = null;
    this.responseQueue = [];
    this.responseIdx = 0;
  }

  finalizeActiveNote(nowSec) {
    if (this.activeNote !== null) {
      const dur = nowSec - this.activeNoteSince;
      if (dur >= this.minNoteSec) {
        this.captured.push({ note: this.activeNote, duration: Math.min(1.2, dur) });
      }
      this.activeNote = null;
    }
  }

  buildResponse() {
    if (this.captured.length === 0) return [];
    const recent = this.captured.slice(-12);
    const keyRoot = ((recent[recent.length - 1].note % 12) + 12) % 12;

    if (this.mode === "trade_mirror") {
      return recent.map((ev) => ({
        notes: [toPianoRegister(ev.note)],
        duration: Math.max(0.14, Math.min(0.75, ev.duration)),
        velocity: 84,
      }));
    }

    if (this.mode === "trade_harmony") {
      return recent.map((ev) => {
        const lead = toPianoRegister(ev.note);
        return {
          notes: [lead, harmonizeThird(lead, keyRoot)],
          duration: Math.max(0.15, Math.min(0.75, ev.duration)),
          velocity: 80,
        };
      });
    }

    const avgDur = recent.reduce((sum, ev) => sum + ev.duration, 0) / recent.length;
    const stepDur = Math.max(0.15, Math.min(0.38, avgDur));
    const base = 60 + keyRoot;
    const scale = MINOR_PENT.map((iv) => base + iv);
    const lastPc = ((recent[recent.length - 1].note % 12) + 12) % 12;
    const contour = lastPc === keyRoot ? [3, 4, 3, 1, 0] : [2, 3, 5, 3, 0];

    return contour.map((deg, idx) => ({
      notes: [scale[deg]],
      duration: stepDur * (idx === contour.length - 1 ? 1.8 : 1.0),
      velocity: idx === contour.length - 1 ? 88 : 78,
    }));
  }

  /**
   * Decoupled lookahead scheduler tick for tight piano response playback.
   */
  scheduleTick(output, nowSec) {
    if (this.phase !== "responding") return null;

    while (this.nextEventTime <= nowSec + this.lookaheadSec) {
      const offsetSec = Math.max(0, this.nextEventTime - nowSec);
      if (this.responseIdx >= this.responseQueue.length) {
        output.releaseActiveNotes(offsetSec);
        this.phase = "listening";
        this.captured = [];
        this.responseQueue = [];
        this.responseIdx = 0;
        return "YOUR TURN — Play a riff, then pause!";
      }
      const ev = this.responseQueue[this.responseIdx];
      output.releaseActiveNotes(offsetSec);
      output.playNotes(ev.notes, ev.velocity, offsetSec);
      this.lastTriggerTime = this.nextEventTime;
      this.nextEventTime += ev.duration;
      this.responseIdx += 1;
    }
    return `PIANO ANSWERING (${this.responseIdx}/${this.responseQueue.length})...`;
  }

  update(detection, output, nowSec) {
    if (this.phase === "responding") {
      return `PIANO ANSWERING (${this.responseIdx}/${this.responseQueue.length})...`;
    }

    if (detection.detectedMidi !== null && detection.rms > 0) {
      this.lastSoundTime = nowSec;
      if (this.activeNote !== detection.detectedMidi) {
        this.finalizeActiveNote(nowSec);
        this.activeNote = detection.detectedMidi;
        this.activeNoteSince = nowSec;
      }
      return `LISTENING — ${this.captured.length + 1} notes captured (pause to hand off)`;
    }

    this.finalizeActiveNote(nowSec);
    if (this.captured.length >= 2 && nowSec - this.lastSoundTime >= this.pauseHandoffSec) {
      this.responseQueue = this.buildResponse();
      if (this.responseQueue.length > 0) {
        this.phase = "responding";
        this.responseIdx = 0;
        this.nextEventTime = nowSec;
        return this.scheduleTick(output, nowSec) || "HANDOFF -> PIANO ANSWERING...";
      }
    }

    return `YOUR TURN — Play a riff (${this.captured.length} notes captured)`;
  }
}

export class WebChordLooper {
  constructor(loopBars = 4, beatsPerBar = 4) {
    this.loopBars = loopBars;
    this.beatsPerBar = beatsPerBar;
    this.phase = "teaching";
    this.progression = [];
    this.loopBpm = 90;
    this.loopIndex = 0;
    this.barStartTime = 0;
  }

  reset(accompanist, output) {
    this.phase = "teaching";
    this.progression = [];
    this.loopIndex = 0;
    accompanist.reset(output);
  }

  lockNow(nowSec) {
    if (this.progression.length === 0) return false;
    this.phase = "looping";
    this.loopIndex = 0;
    this.barStartTime = nowSec;
    return true;
  }

  scheduleTick(accompanist, output, nowSec) {
    if (this.phase !== "looping" || this.progression.length === 0) {
      accompanist.scheduleTick(output, nowSec);
      return null;
    }

    const barSec = (60 / this.loopBpm) * this.beatsPerBar;
    if (nowSec - this.barStartTime >= barSec) {
      this.barStartTime += barSec;
      if (nowSec - this.barStartTime > barSec) this.barStartTime = nowSec;
      this.loopIndex = (this.loopIndex + 1) % this.progression.length;
    }

    const current = this.progression[this.loopIndex];
    const prevGuard = accompanist.feedbackGuard;
    accompanist.feedbackGuard = false;
    accompanist.update(
      {
        chordName: current.chordName,
        root: current.root,
        quality: current.quality,
        confidence: 1.0,
        rms: 0.1,
        strumDetected: false,
        bpm: this.loopBpm,
      },
      output,
      nowSec
    );
    accompanist.scheduleTick(output, nowSec);
    accompanist.feedbackGuard = prevGuard;

    const names = this.progression
      .map((c, idx) => (idx === this.loopIndex ? `[${c.chordName}]` : c.chordName))
      .join(" -> ");
    return `LOOPING (${Math.round(this.loopBpm)} BPM) — Solo freely!  ${names}`;
  }

  update(detection, accompanist, output, nowSec) {
    if (this.phase === "teaching") {
      if (detection.bpm) this.loopBpm = detection.bpm;
      if (detection.chordName && detection.root !== null) {
        const last = this.progression[this.progression.length - 1];
        if (!last || last.chordName !== detection.chordName) {
          this.progression.push({
            chordName: detection.chordName,
            root: detection.root,
            quality: detection.quality,
          });
        }
        accompanist.update(detection, output, nowSec);
        if (this.progression.length >= this.loopBars) {
          this.phase = "looping";
          this.loopIndex = 0;
          this.barStartTime = nowSec;
        }
      } else {
        accompanist.update(detection, output, nowSec);
      }
      const names = this.progression.map((c) => c.chordName).join(" -> ") || "play 4 chords";
      return `TEACHING (${this.progression.length}/${this.loopBars}): ${names}`;
    }

    const names = this.progression
      .map((c, idx) => (idx === this.loopIndex ? `[${c.chordName}]` : c.chordName))
      .join(" -> ");
    return `LOOPING (${Math.round(this.loopBpm)} BPM) — Solo freely!  ${names}`;
  }
}
