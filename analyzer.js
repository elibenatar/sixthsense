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
    [10, 0.7],
  ],
};

function buildTemplates() {
  const templates = [];
  for (let root = 0; root < 12; root++) {
    for (const [quality, intervals] of Object.entries(CHORD_TEMPLATES)) {
      const vec = new Float32Array(12);
      for (const [semi, weight] of intervals) {
        vec[(root + semi) % 12] = weight;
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
      });
    }
  }
  return templates;
}

const TEMPLATES = buildTemplates();

export class WebAudioAnalyzer {
  constructor(sampleRate, fftSize = 8192) {
    this.sampleRate = sampleRate;
    this.fftSize = fftSize;
    this.noiseFloor = 0.008;
    this.minConfidence = 0.62;
    this.stabilityFrames = 2;

    this.chromaSmooth = new Float32Array(12);
    this.prevRms = 0;
    this.lastStrumTime = -10;
    this.strumTimes = [];
    this.candidateLabel = null;
    this.candidateCount = 0;
    this.stableChord = null;

    const binCount = fftSize / 2;
    this.binPitchClasses = new Int8Array(binCount).fill(-1);
    const freqStep = sampleRate / fftSize;
    for (let i = 1; i < binCount; i++) {
      const freq = i * freqStep;
      if (freq >= 75 && freq <= 1200) {
        const midi = Math.round(69 + 12 * Math.log2(freq / 440));
        this.binPitchClasses[i] = ((midi % 12) + 12) % 12;
      }
    }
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

  processFrame(timeDomain, freqBytes, nowSec) {
    let sumSq = 0;
    for (let i = 0; i < timeDomain.length; i++) {
      sumSq += timeDomain[i] * timeDomain[i];
    }
    const rms = Math.sqrt(sumSq / timeDomain.length);

    let strumDetected = false;
    if (rms > this.noiseFloor * 2 && rms > this.prevRms * 1.75 && nowSec - this.lastStrumTime > 0.16) {
      strumDetected = true;
      this.lastStrumTime = nowSec;
      this.strumTimes.push(nowSec);
      if (this.strumTimes.length > 12) this.strumTimes.shift();
    }
    this.prevRms = 0.7 * this.prevRms + 0.3 * rms;

    if (rms < this.noiseFloor) {
      for (let i = 0; i < 12; i++) this.chromaSmooth[i] *= 0.75;
      this.candidateLabel = null;
      this.candidateCount = 0;
      return { chordName: null, root: null, quality: null, confidence: 0, rms, strumDetected: false, bpm: this.estimateBpm() };
    }

    const chroma = new Float32Array(12);
    for (let i = 0; i < freqBytes.length; i++) {
      const pc = this.binPitchClasses[i];
      if (pc >= 0) {
        const mag = freqBytes[i] / 255;
        chroma[pc] += mag * mag;
      }
    }

    const alpha = strumDetected ? 0.65 : 0.35;
    for (let i = 0; i < 12; i++) {
      this.chromaSmooth[i] = (1 - alpha) * this.chromaSmooth[i] + alpha * chroma[i];
    }

    let norm = 0;
    for (let i = 0; i < 12; i++) norm += this.chromaSmooth[i] * this.chromaSmooth[i];
    norm = Math.sqrt(norm);
    if (norm <= 1e-8) {
      return { chordName: null, root: null, quality: null, confidence: 0, rms, strumDetected, bpm: this.estimateBpm() };
    }

    let best = TEMPLATES[0];
    let bestScore = -1;
    for (const tpl of TEMPLATES) {
      let dot = 0;
      for (let i = 0; i < 12; i++) dot += (this.chromaSmooth[i] / norm) * tpl.vec[i];
      if (dot > bestScore) {
        bestScore = dot;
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
    };
  }
}
