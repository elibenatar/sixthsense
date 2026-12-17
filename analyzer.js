export const NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];

const CHORD_TEMPLATES = {
  maj: [
    [0, 1.0],
    [4, 0.85],
    [7, 0.9],
  ],
  min: [
    [0, 1.0],
    [3, 0.85],
    [7, 0.9],
  ],
  7: [
    [0, 1.0],
    [4, 0.8],
    [7, 0.85],
    [10, 0.75],
  ],
};

function buildTemplates() {
  const templates = [];
  for (let root = 0; root < 12; root++) {
    for (const [quality, intervals] of Object.entries(CHORD_TEMPLATES)) {
      const vec = new Float32Array(12);
      const inChord = new Uint8Array(12);
      for (const [semi, weight] of intervals) {
        const pc = (root + semi) % 12;
        vec[pc] = weight;
        inChord[pc] = 1;
      }
      let norm = 0;
      for (let i = 0; i < 12; i++) norm += vec[i] * vec[i];
      norm = Math.sqrt(norm);
      if (norm > 0) {
        for (let i = 0; i < 12; i++) vec[i] /= norm;
      }
      const suffix = quality === "maj" ? "" : quality === "min" ? "m" : quality;
      templates.push({
        label: `${NOTE_NAMES[root]}${suffix}`,
        root,
        quality,
        vec,
        inChord,
        bias: quality === "7" ? -0.05 : 0.0,
      });
    }
  }
  return templates;
}

const TEMPLATES = buildTemplates();

export class WebAudioAnalyzer {
  constructor(sampleRate, fftSize = 4096) {
    this.sampleRate = sampleRate;
    this.fftSize = fftSize;
    this.noiseFloor = 0.004;
    this.minConfidence = 0.55;
    this.holdSec = 0.13;
    this.strumSettleSec = 0.045;
    this.hysteresis = 0.08;
    this.feedbackGuard = true;
    this.includeSevenths = false;
    this.trackingMode = "strum_lock";

    this.chromaSmooth = new Float32Array(12);
    this.prevRms = 0;
    this.lastTimeSec = null;
    this.lastStrumTime = -10;
    this.strumTimes = [];
    this.candidateLabel = null;
    this.candidateSince = 0;
    this.stableChord = null;
    this.strumWindowOpen = false;

    this.freqStep = sampleRate / fftSize;
    this.minBin = Math.max(2, Math.floor(75 / this.freqStep));
    this.maxBin = Math.min(fftSize / 2 - 2, Math.ceil(1400 / this.freqStep));
    this.bassMaxBin = Math.min(this.maxBin, Math.ceil(230 / this.freqStep));
  }

  estimateBpm() {
    if (this.strumTimes.length < 3) return null;
    const intervals = [];
    for (let i = 1; i < this.strumTimes.length; i++) {
      const dt = this.strumTimes[i] - this.strumTimes[i - 1];
      if (dt >= 0.25 && dt <= 1.5) intervals.push(dt);
    }
    if (intervals.length < 2) return null;
    intervals.sort((a, b) => a - b);
    const median = intervals[Math.floor(intervals.length / 2)];
    let bpm = 60 / median;
    while (bpm < 60) bpm *= 2;
    while (bpm > 170) bpm /= 2;
    return Math.round(bpm * 10) / 10;
  }

  processFrame(timeDomain, freqDb, nowSec, activeMidiNotes = null, lastPianoTriggerTime = -10) {
    const dt = this.lastTimeSec === null ? 0.033 : Math.max(0.005, Math.min(0.12, nowSec - this.lastTimeSec));
    this.lastTimeSec = nowSec;

    // Compute RMS over the most recent 1024 samples (~21ms) for fast onset response.
    const recentLen = Math.min(1024, timeDomain.length);
    const startIdx = timeDomain.length - recentLen;
    let sumSq = 0;
    for (let i = startIdx; i < timeDomain.length; i++) {
      sumSq += timeDomain[i] * timeDomain[i];
    }
    const rms = Math.sqrt(sumSq / recentLen);

    const inBlanking = this.feedbackGuard && nowSec - lastPianoTriggerTime < 0.16;
    let strumDetected = false;
    if (
      this.trackingMode !== "individual" &&
      !inBlanking &&
      rms > this.noiseFloor * 1.8 &&
      rms > this.prevRms * 1.45 &&
      nowSec - this.lastStrumTime > 0.14
    ) {
      strumDetected = true;
      this.lastStrumTime = nowSec;
      this.strumTimes.push(nowSec);
      if (this.strumTimes.length > 12) this.strumTimes.shift();
      this.strumWindowOpen = true;
      // Clear stale chroma on new strum so clean string pitch settles quickly.
      for (let i = 0; i < 12; i++) this.chromaSmooth[i] *= 0.25;
    }
    this.prevRms = 0.65 * this.prevRms + 0.35 * rms;

    if (rms < this.noiseFloor) {
      const decay = Math.exp(-dt / 0.08);
      for (let i = 0; i < 12; i++) this.chromaSmooth[i] *= decay;
      this.candidateLabel = null;
      return {
        chordName: null,
        root: null,
        quality: null,
        confidence: 0,
        rms,
        strumDetected: false,
        bpm: this.estimateBpm(),
        chroma: new Float32Array(12),
        detectedMidi: null,
      };
    }

    // Estimate spectral noise baseline (mean dB in guitar band) to reject room hum.
    let dbSum = 0;
    let dbCount = 0;
    let maxDb = -120;
    for (let i = this.minBin; i <= this.maxBin; i++) {
      const v = freqDb[i];
      if (Number.isFinite(v) && v > -120) {
        dbSum += v;
        dbCount++;
        if (v > maxDb) maxDb = v;
      }
    }
    const avgDb = dbCount > 0 ? dbSum / dbCount : -90;
    const peakThresholdDb = Math.max(avgDb + 6.0, maxDb - 28.0);

    // Local peak picking with parabolic frequency interpolation for sharp low-note pitch.
    const chroma = new Float32Array(12);
    let bassPc = -1;
    let bassPeakDb = -120;
    const peaks = [];

    for (let i = this.minBin; i <= this.maxBin; i++) {
      const v = freqDb[i];
      if (v < peakThresholdDb) continue;
      const left = freqDb[i - 1];
      const right = freqDb[i + 1];
      if (v >= left && v >= right) {
        const denom = left - 2 * v + right;
        const delta = Math.abs(denom) > 1e-6 ? (0.5 * (left - right)) / denom : 0;
        const clampedDelta = Math.max(-0.5, Math.min(0.5, delta));
        const freq = (i + clampedDelta) * this.freqStep;
        peaks.push({ freq, db: v });
        const midi = Math.round(69 + 12 * Math.log2(freq / 440));
        const pc = ((midi % 12) + 12) % 12;

        const weight = Math.pow(10, (v - peakThresholdDb) / 20);
        chroma[pc] += weight;

        if (i <= this.bassMaxBin && v > bassPeakDb) {
          bassPeakDb = v;
          bassPc = pc;
        }
      }
    }

    // Monophonic fundamental pitch estimate for Trade Riffs.
    let detectedMidi = null;
    if (peaks.length > 0) {
      let strongestDb = -120;
      for (const p of peaks) if (p.db > strongestDb) strongestDb = p.db;
      let lowestFund = Infinity;
      for (const p of peaks) {
        if (p.db >= strongestDb - 10 && p.freq >= 80 && p.freq <= 1100 && p.freq < lowestFund) {
          lowestFund = p.freq;
        }
      }
      if (Number.isFinite(lowestFund)) {
        detectedMidi = Math.round(69 + 12 * Math.log2(lowestFund / 440));
      }
    }

    // Attenuate pitch classes currently sounding on the piano to prevent open-speaker self-locking.
    if (this.feedbackGuard && activeMidiNotes && activeMidiNotes.size > 0) {
      const soundingPcs = new Set();
      for (const note of activeMidiNotes) soundingPcs.add(((note % 12) + 12) % 12);
      for (const pc of soundingPcs) chroma[pc] *= 0.55;
    }

    // Time-normalized smoothing so 120Hz phones and 60Hz laptops behave identically.
    // Individual-note mode uses a longer tau to accumulate picked notes smoothly.
    const tau = this.trackingMode === "individual" ? 0.16 : 0.065;
    const alpha = 1 - Math.exp(-dt / tau);
    for (let i = 0; i < 12; i++) {
      this.chromaSmooth[i] = (1 - alpha) * this.chromaSmooth[i] + alpha * chroma[i];
    }

    let norm = 0;
    let maxChroma = 0;
    for (let i = 0; i < 12; i++) {
      norm += this.chromaSmooth[i] * this.chromaSmooth[i];
      if (this.chromaSmooth[i] > maxChroma) maxChroma = this.chromaSmooth[i];
    }
    norm = Math.sqrt(norm);

    const displayChroma = new Float32Array(12);
    if (maxChroma > 1e-6) {
      for (let i = 0; i < 12; i++) displayChroma[i] = this.chromaSmooth[i] / maxChroma;
    }

    if (norm <= 1e-6) {
      return {
        chordName: this.stableChord ? this.stableChord.label : null,
        root: this.stableChord ? this.stableChord.root : null,
        quality: this.stableChord ? this.stableChord.quality : null,
        confidence: 0,
        rms,
        strumDetected,
        bpm: this.estimateBpm(),
        chroma: displayChroma,
        detectedMidi,
      };
    }

    const sinceStrum = nowSec - this.lastStrumTime;
    const stickyMargin = sinceStrum < 0.25 ? 0.03 : this.hysteresis;

    let best = TEMPLATES[0];
    let bestScore = -1;
    for (const tpl of TEMPLATES) {
      if (!this.includeSevenths && tpl.quality === "7") continue;

      let dot = 0;
      let outPenalty = 0;
      for (let i = 0; i < 12; i++) {
        const c = this.chromaSmooth[i] / norm;
        if (tpl.inChord[i]) {
          dot += c * tpl.vec[i];
        } else {
          outPenalty += c * 0.22;
        }
      }
      const bassBonus = bassPc === tpl.root ? 0.12 : 0.0;
      const hysteresisBonus = this.stableChord && tpl.label === this.stableChord.label ? stickyMargin : 0.0;
      const score = Math.max(0, Math.min(1, dot - outPenalty + bassBonus + tpl.bias + hysteresisBonus));
      if (score > bestScore) {
        bestScore = score;
        best = tpl;
      }
    }

    // Wait briefly after a strum for pick-click noise to settle before switching chords.
    if ((this.trackingMode !== "individual" && sinceStrum < this.strumSettleSec) || bestScore < this.minConfidence) {
      return {
        chordName: this.stableChord ? this.stableChord.label : null,
        root: this.stableChord ? this.stableChord.root : null,
        quality: this.stableChord ? this.stableChord.quality : null,
        confidence: bestScore,
        rms,
        strumDetected,
        bpm: this.estimateBpm(),
        chroma: displayChroma,
        detectedMidi,
      };
    }

    // In strum_lock mode, keep the locked chord until the next strum opens the window.
    if (this.trackingMode === "strum_lock" && this.stableChord) {
      if (!this.strumWindowOpen || sinceStrum > 0.26) {
        this.strumWindowOpen = false;
        return {
          chordName: this.stableChord.label,
          root: this.stableChord.root,
          quality: this.stableChord.quality,
          confidence: bestScore,
          rms,
          strumDetected,
          bpm: this.estimateBpm(),
          chroma: displayChroma,
          detectedMidi,
        };
      }
    }

    if (best.label !== this.candidateLabel) {
      this.candidateLabel = best.label;
      this.candidateSince = nowSec;
    }

    let requiredHold;
    if (this.trackingMode === "individual") {
      requiredHold = Math.max(this.holdSec, 0.20);
    } else if (this.trackingMode === "strum_lock") {
      requiredHold = 0.055;
    } else {
      requiredHold = sinceStrum < 0.30 ? 0.065 : this.holdSec;
    }

    if (nowSec - this.candidateSince >= requiredHold || !this.stableChord) {
      this.stableChord = best;
      if (this.trackingMode === "strum_lock" && sinceStrum >= this.strumSettleSec) {
        this.strumWindowOpen = false;
      }
    }

    const chosen = this.stableChord;
    return {
      chordName: chosen.label,
      root: chosen.root,
      quality: chosen.quality,
      confidence: bestScore,
      rms,
      strumDetected,
      bpm: this.estimateBpm(),
      chroma: displayChroma,
      detectedMidi,
    };
  }
}
