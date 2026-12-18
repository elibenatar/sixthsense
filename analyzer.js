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
    // Wait ~65ms after strum so fresh chord dominates Blackman-windowed 4096 FFT.
    this.strumSettleSec = 0.065;
    this.strumLockCommitSec = 0.115;
    this.hysteresis = 0.08;
    this.silenceResetSec = 1.2;
    this.feedbackGuard = true;
    this.includeSevenths = false;
    this.trackingMode = "strum_lock";

    // Sample-rate-derived ~22ms RMS slice (accurate at 44.1k, 48k, 96k).
    this.rmsWindowSamples = Math.max(256, Math.min(fftSize, Math.round(sampleRate * 0.022)));

    // Reusable typed arrays (zero per-frame allocation).
    this.chromaSmooth = new Float32Array(12);
    this._chromaWork = new Float32Array(12);
    this._displayChroma = new Float32Array(12);
    this._zeroChroma = new Float32Array(12);
    this._soundingMask = new Uint8Array(12);

    this.prevRms = 0;
    this.lastTimeSec = null;
    this.lastStrumTime = -10;
    this.silenceSince = null;
    this.strumTimes = [];
    this._smoothedBpm = null;
    this.candidateLabel = null;
    this.candidateSince = 0;
    this.stableChord = null;
    this.strumWindowOpen = false;
    this._windowBestTpl = null;
    this._windowBestScore = -1;

    this.freqStep = sampleRate / fftSize;
    this.minBin = Math.max(2, Math.floor(75 / this.freqStep));
    this.maxBin = Math.min(fftSize / 2 - 2, Math.ceil(1400 / this.freqStep));
    this.bassMaxBin = Math.min(this.maxBin, Math.ceil(230 / this.freqStep));
  }

  estimateBpm(updateSmoothing = false) {
    if (this.strumTimes.length < 3) return this._smoothedBpm !== null ? Math.round(this._smoothedBpm * 10) / 10 : null;
    const intervals = [];
    for (let i = 1; i < this.strumTimes.length; i++) {
      const dt = this.strumTimes[i] - this.strumTimes[i - 1];
      if (dt >= 0.25 && dt <= 1.5) intervals.push(dt);
    }
    if (intervals.length < 2) return this._smoothedBpm !== null ? Math.round(this._smoothedBpm * 10) / 10 : null;
    intervals.sort((a, b) => a - b);
    const med = intervals[Math.floor(intervals.length / 2)];
    const inliers = intervals.filter((dt) => dt >= med * 0.65 && dt <= med * 1.45);
    const useList = inliers.length >= 2 ? inliers : intervals;
    const median = useList[Math.floor(useList.length / 2)];
    let rawBpm = 60 / median;
    while (rawBpm < 60) rawBpm *= 2;
    while (rawBpm > 170) rawBpm /= 2;

    if (!updateSmoothing) {
      const out = this._smoothedBpm !== null ? this._smoothedBpm : rawBpm;
      return Math.round(out * 10) / 10;
    }

    if (this._smoothedBpm === null) {
      this._smoothedBpm = rawBpm;
    } else {
      const step = Math.max(-12, Math.min(12, (rawBpm - this._smoothedBpm) * 0.3));
      this._smoothedBpm = Math.max(60, Math.min(170, this._smoothedBpm + step));
    }
    return Math.round(this._smoothedBpm * 10) / 10;
  }

  processFrame(timeDomain, freqDb, nowSec, activeMidiNotes = null, lastPianoTriggerTime = -10) {
    const dt = this.lastTimeSec === null ? 0.028 : Math.max(0.005, Math.min(0.12, nowSec - this.lastTimeSec));
    this.lastTimeSec = nowSec;

    // Sample-rate-derived ~22ms RMS window for consistent onset latency across 44.1k/48k/96k.
    const recentLen = Math.min(this.rmsWindowSamples, timeDomain.length);
    const startIdx = timeDomain.length - recentLen;
    let sumSq = 0;
    for (let i = startIdx; i < timeDomain.length; i++) {
      const s = timeDomain[i];
      if (Number.isFinite(s)) sumSq += s * s;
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
      if (nowSec - this.lastStrumTime > 4.0) {
        this.strumTimes = [];
        this._smoothedBpm = null;
      }
      this.lastStrumTime = nowSec;
      this.strumTimes.push(nowSec);
      if (this.strumTimes.length > 12) this.strumTimes.shift();
      this.estimateBpm(true);
      this.strumWindowOpen = true;
      this._windowBestTpl = null;
      this._windowBestScore = -1;
      for (let i = 0; i < 12; i++) this.chromaSmooth[i] *= 0.2;
    }

    // Time-normalized RMS baseline so 120Hz phones and 60Hz laptops have identical strum sensitivity.
    const rmsAlpha = 1 - Math.exp(-dt / 0.12);
    this.prevRms = (1 - rmsAlpha) * this.prevRms + rmsAlpha * rms;

    if (rms < this.noiseFloor) {
      if (this.silenceSince === null) {
        this.silenceSince = nowSec;
      } else if (nowSec - this.silenceSince >= this.silenceResetSec) {
        this.stableChord = null;
        this.strumWindowOpen = false;
        this._windowBestTpl = null;
        this._windowBestScore = -1;
        this.chromaSmooth.fill(0);
      }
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
        chroma: this._zeroChroma,
        detectedMidi: null,
      };
    }

    this.silenceSince = null;

    // Sanitize -Infinity / NaN bins before estimating dynamic spectral noise baseline.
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

    // Local peak picking with sanitized neighbor clamping (prevents -Infinity / NaN interpolation).
    const chroma = this._chromaWork;
    chroma.fill(0);
    let bassPc = -1;
    let bassPeakDb = -120;
    let strongestPeakDb = -120;
    const peakFreqs = [];
    const peakDbs = [];

    for (let i = this.minBin; i <= this.maxBin; i++) {
      const v = freqDb[i];
      if (!Number.isFinite(v) || v < peakThresholdDb) continue;
      const rawL = freqDb[i - 1];
      const rawR = freqDb[i + 1];
      const left = Number.isFinite(rawL) ? Math.max(-120, rawL) : -120;
      const right = Number.isFinite(rawR) ? Math.max(-120, rawR) : -120;
      if (v >= left && v >= right) {
        const denom = left - 2 * v + right;
        const delta = Math.abs(denom) > 1e-6 ? (0.5 * (left - right)) / denom : 0;
        const clampedDelta = Number.isFinite(delta) ? Math.max(-0.5, Math.min(0.5, delta)) : 0;
        const freq = (i + clampedDelta) * this.freqStep;
        if (!Number.isFinite(freq) || freq <= 0) continue;

        peakFreqs.push(freq);
        peakDbs.push(v);
        if (v > strongestPeakDb) strongestPeakDb = v;

        const midi = Math.round(69 + 12 * Math.log2(freq / 440));
        const pc = ((midi % 12) + 12) % 12;
        chroma[pc] += Math.pow(10, (v - peakThresholdDb) / 20);

        if (i <= this.bassMaxBin && v > bassPeakDb) {
          bassPeakDb = v;
          bassPc = pc;
        }
      }
    }

    // Monophonic fundamental pitch estimate for Trade Riffs.
    let detectedMidi = null;
    if (peakFreqs.length > 0) {
      let lowestFund = Infinity;
      const minFundDb = strongestPeakDb - 10;
      for (let i = 0; i < peakFreqs.length; i++) {
        const f = peakFreqs[i];
        if (peakDbs[i] >= minFundDb && f >= 80 && f <= 1100 && f < lowestFund) {
          lowestFund = f;
        }
      }
      if (Number.isFinite(lowestFund)) {
        detectedMidi = Math.round(69 + 12 * Math.log2(lowestFund / 440));
      }
    }

    const sinceStrum = nowSec - this.lastStrumTime;

    // Feedback Guard: soften attenuation to -20% right after a fresh guitar strum so shared
    // chord tones (e.g. G -> Em or G -> C) remain strong, then apply -45% during steady sustain.
    if (this.feedbackGuard && activeMidiNotes && activeMidiNotes.size > 0) {
      const atten = sinceStrum <= 0.22 ? 0.8 : 0.55;
      this._soundingMask.fill(0);
      for (const note of activeMidiNotes) {
        this._soundingMask[((note % 12) + 12) % 12] = 1;
      }
      for (let pc = 0; pc < 12; pc++) {
        if (this._soundingMask[pc]) chroma[pc] *= atten;
      }
    }

    // Time-normalized smoothing so 120Hz phones and 60Hz laptops behave identically.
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

    const displayChroma = this._displayChroma;
    if (maxChroma > 1e-6) {
      for (let i = 0; i < 12; i++) displayChroma[i] = this.chromaSmooth[i] / maxChroma;
    } else {
      displayChroma.fill(0);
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

    const stickyMargin = sinceStrum < 0.28 ? 0.025 : this.hysteresis;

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

    // Wait ~65ms after strum so fresh notes dominate the 4096 Blackman window.
    if (this.trackingMode !== "individual" && sinceStrum < this.strumSettleSec) {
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

    // In strum_lock mode, track the highest-confidence candidate across ~65-115ms before committing.
    if (this.trackingMode === "strum_lock") {
      if (this.stableChord && (!this.strumWindowOpen || sinceStrum > 0.28)) {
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

      if (bestScore >= this.minConfidence && bestScore >= this._windowBestScore) {
        this._windowBestScore = bestScore;
        this._windowBestTpl = best;
      }

      if (this._windowBestTpl && (sinceStrum >= this.strumLockCommitSec || !this.stableChord)) {
        if (sinceStrum >= this.strumLockCommitSec || this._windowBestScore >= 0.72) {
          this.stableChord = this._windowBestTpl;
          if (sinceStrum >= this.strumLockCommitSec) {
            this.strumWindowOpen = false;
          }
        }
      }

      const chosen = this.stableChord;
      return {
        chordName: chosen ? chosen.label : null,
        root: chosen ? chosen.root : null,
        quality: chosen ? chosen.quality : null,
        confidence: bestScore,
        rms,
        strumDetected,
        bpm: this.estimateBpm(),
        chroma: displayChroma,
        detectedMidi,
      };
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
        detectedMidi,
      };
    }

    if (best.label !== this.candidateLabel) {
      this.candidateLabel = best.label;
      this.candidateSince = nowSec;
    }

    const requiredHold =
      this.trackingMode === "individual"
        ? Math.max(this.holdSec, 0.2)
        : sinceStrum < 0.3
          ? 0.065
          : this.holdSec;

    if (nowSec - this.candidateSince >= requiredHold || !this.stableChord) {
      this.stableChord = best;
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
