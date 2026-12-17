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
    this.minConfidence = 0.52;
    this.stabilityFrames = 2;
    this.feedbackGuard = true;

    this.chromaSmooth = new Float32Array(12);
    this.prevRms = 0;
    this.lastStrumTime = -10;
    this.strumTimes = [];
    this.candidateLabel = null;
    this.candidateCount = 0;
    this.stableChord = null;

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
      !inBlanking &&
      rms > this.noiseFloor * 1.8 &&
      rms > this.prevRms * 1.45 &&
      nowSec - this.lastStrumTime > 0.12
    ) {
      strumDetected = true;
      this.lastStrumTime = nowSec;
      this.strumTimes.push(nowSec);
      if (this.strumTimes.length > 12) this.strumTimes.shift();
    }
    this.prevRms = 0.65 * this.prevRms + 0.35 * rms;

    if (rms < this.noiseFloor) {
      for (let i = 0; i < 12; i++) this.chromaSmooth[i] *= 0.6;
      this.candidateLabel = null;
      this.candidateCount = 0;
      return {
        chordName: null,
        root: null,
        quality: null,
        confidence: 0,
        rms,
        strumDetected: false,
        bpm: this.estimateBpm(),
        chroma: new Float32Array(12),
      };
    }

    // Estimate spectral noise baseline (median dB in guitar band) to reject room hum.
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

    for (let i = this.minBin; i <= this.maxBin; i++) {
      const v = freqDb[i];
      if (v < peakThresholdDb) continue;
      const left = freqDb[i - 1];
      const right = freqDb[i + 1];
      if (v >= left && v >= right) {
        const denom = left - 2 * v + right;
        const delta = Math.abs(denom) > 1e-6 ? 0.5 * (left - right) / denom : 0;
        const clampedDelta = Math.max(-0.5, Math.min(0.5, delta));
        const freq = (i + clampedDelta) * this.freqStep;
        const midi = Math.round(69 + 12 * Math.log2(freq / 440));
        const pc = ((midi % 12) + 12) % 12;

        // Convert dB above threshold to linear amplitude weight.
        const weight = Math.pow(10, (v - peakThresholdDb) / 20);
        chroma[pc] += weight;

        if (i <= this.bassMaxBin && v > bassPeakDb) {
          bassPeakDb = v;
          bassPc = pc;
        }
      }
    }

    // Attenuate pitch classes currently sounding on the piano to prevent open-speaker self-locking.
    if (this.feedbackGuard && activeMidiNotes && activeMidiNotes.size > 0) {
      const soundingPcs = new Set();
      for (const note of activeMidiNotes) soundingPcs.add(((note % 12) + 12) % 12);
      for (const pc of soundingPcs) chroma[pc] *= 0.55;
    }

    // Fast snap on strum, responsive smoothing while sustaining.
    const alpha = strumDetected ? 0.88 : 0.45;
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
        chordName: null,
        root: null,
        quality: null,
        confidence: 0,
        rms,
        strumDetected,
        bpm: this.estimateBpm(),
        chroma: displayChroma,
      };
    }

    let best = TEMPLATES[0];
    let bestScore = -1;
    for (const tpl of TEMPLATES) {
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
      const score = Math.max(0, Math.min(1, dot - outPenalty + bassBonus + tpl.bias));
      if (score > bestScore) {
        bestScore = score;
        best = tpl;
      }
    }

    if (bestScore < this.minConfidence) {
      return {
        chordName: this.stableChord ? this.stableChord.label : null,
        root: this.stableChord ? this.stableChord.root : null,
        quality: this.stableChord ? this.stableChord.quality : null,
        confidence: bestScore,
        rms,
        strumDetected,
        bpm: this.estimateBpm(),
        chroma: displayChroma,
      };
    }

    if (best.label === this.candidateLabel) {
      this.candidateCount += 1;
    } else {
      this.candidateLabel = best.label;
      this.candidateCount = 1;
    }

    if (strumDetected || this.candidateCount >= this.stabilityFrames) {
      this.stableChord = best;
    }

    const chosen = this.stableChord || best;
    return {
      chordName: chosen.label,
      root: chosen.root,
      quality: chosen.quality,
      confidence: bestScore,
      rms,
      strumDetected,
      bpm: this.estimateBpm(),
      chroma: displayChroma,
    };
  }
}
