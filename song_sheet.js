import { NOTE_NAMES } from "./analyzer.js?v=056";

const FLAT_TO_SHARP = {
  DB: "C#",
  EB: "D#",
  GB: "F#",
  AB: "G#",
  BB: "A#",
};

const NOTE_TO_PC = Object.fromEntries(NOTE_NAMES.map((n, i) => [n, i]));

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

export const PRESET_SONGS = {
  let_it_be: {
    title: "Let It Be",
    artist: "The Beatles",
    bpm: 76,
    style: "ballad",
    capo: 0,
    chart: "[Verse] C G Am F | C G F C | [Chorus] Am G F C | C G F C",
  },
  knockin: {
    title: "Knockin' on Heaven's Door",
    artist: "Bob Dylan",
    bpm: 70,
    style: "sustained",
    capo: 0,
    chart: "[Loop] G D Am Am | G D C C",
  },
  zombie: {
    title: "Zombie",
    artist: "The Cranberries",
    bpm: 84,
    style: "coldplay_pulse",
    capo: 0,
    chart: "[Main] Em C G D | Em C G D",
  },
  wagon_wheel: {
    title: "Wagon Wheel",
    artist: "Old Crow Medicine Show",
    bpm: 76,
    style: "arpeggio",
    capo: 2,
    chart: "[Main] G D Em C | G D C C",
  },
  rising_sun: {
    title: "House of the Rising Sun",
    artist: "The Animals",
    bpm: 80,
    style: "arpeggio",
    capo: 0,
    chart: "[Verse] Am C D F | Am C E E | Am C D F | Am E Am E",
  },
  blues_e: {
    title: "12-Bar Blues in E",
    artist: "Standard",
    bpm: 96,
    style: "blues_shuffle",
    capo: 0,
    chart: "[12-Bar] E7 E7 E7 E7 | A7 A7 E7 E7 | B7 A7 E7 B7",
  },
  horse_no_name: {
    title: "A Horse With No Name",
    artist: "America",
    bpm: 122,
    style: "sustained",
    capo: 0,
    chart: "[Loop] Em D Em D | Em D Em D",
  },
  riptide: {
    title: "Riptide",
    artist: "Vance Joy",
    bpm: 102,
    style: "ballad",
    capo: 1,
    chart: "[Main] Am G C C | Am G C C",
  },
  stand_by_me: {
    title: "Stand By Me",
    artist: "Ben E. King",
    bpm: 118,
    style: "ballad",
    capo: 2,
    chart: "[Loop] G G Em Em | C D G G",
  },
  wish_you_were_here: {
    title: "Wish You Were Here",
    artist: "Pink Floyd",
    bpm: 64,
    style: "sustained",
    capo: 0,
    chart: "[Verse] C D Am G | D C Am G",
  },
  sweet_home_alabama: {
    title: "Sweet Home Alabama",
    artist: "Lynyrd Skynyrd",
    bpm: 98,
    style: "ballad",
    capo: 0,
    chart: "[Loop] D C G G | D C G G",
  },
  three_little_birds: {
    title: "Three Little Birds",
    artist: "Bob Marley",
    bpm: 74,
    style: "reggae_skank",
    capo: 0,
    chart: "[Chorus] A A A A | D D A A | [Verse] A E A D | A E A A",
  },
  country_roads: {
    title: "Take Me Home, Country Roads",
    artist: "John Denver",
    bpm: 82,
    style: "ballad",
    capo: 2,
    chart: "[Verse] G Em D C G | [Chorus] G D Em C | G D C G",
  },
  wonderwall: {
    title: "Wonderwall",
    artist: "Oasis",
    bpm: 87,
    style: "coldplay_pulse",
    capo: 2,
    chart: "[Verse] Em G D A | Em G D A | [Chorus] C D Em Em | C D Em Em",
  },
  brown_eyed_girl: {
    title: "Brown Eyed Girl",
    artist: "Van Morrison",
    bpm: 74,
    style: "ballad",
    capo: 0,
    chart: "[Verse] G C G D | G C G D | [Chorus] C D G Em | C D G G",
  },
  bad_moon_rising: {
    title: "Bad Moon Rising",
    artist: "Creedence Clearwater Revival",
    bpm: 90,
    style: "blues_shuffle",
    capo: 0,
    chart: "[Verse] D A G D | D A G D | [Chorus] G G D D | A G D D",
  },
  jolene: {
    title: "Jolene",
    artist: "Dolly Parton",
    bpm: 110,
    style: "arpeggio",
    capo: 4,
    chart: "[Chorus] Am C G Am | G Em Am Am | [Verse] Am C G Am | G G Am Am",
  },
  shake_it_off: {
    title: "Shake It Off",
    artist: "Taylor Swift",
    bpm: 80,
    style: "coldplay_pulse",
    capo: 0,
    chart: "[Loop] Am C G G | Am C G G",
  },
  all_too_well: {
    title: "All Too Well",
    artist: "Taylor Swift",
    bpm: 93,
    style: "ballad",
    capo: 0,
    chart: "[Verse] C G Am F | C G Am F | [Chorus] C G Am F | C G F F",
  },
};

const CHORD_RE = /^([A-Ga-g])([#b]?)(m|min|7|maj7|maj)?$/i;

export function parseChordToken(token) {
  const clean = token.trim().replace(/^[,;|]+|[,;|]+$/g, "");
  if (!clean) return null;
  const m = CHORD_RE.exec(clean);
  if (!m) return null;
  const [, letter, acc = "", suf = ""] = m;
  const rawKey = `${letter.toUpperCase()}${acc}`;
  const rootName = FLAT_TO_SHARP[rawKey.toUpperCase()] || rawKey;
  if (!(rootName in NOTE_TO_PC)) return null;
  const root = NOTE_TO_PC[rootName];
  const sufLow = suf.toLowerCase();
  if (sufLow === "m" || sufLow === "min") {
    return { label: `${letter.toUpperCase()}${acc}m`, root, quality: "min" };
  }
  if (sufLow === "7") {
    return { label: `${letter.toUpperCase()}${acc}7`, root, quality: "7" };
  }
  return { label: `${letter.toUpperCase()}${acc}`, root, quality: "maj" };
}

export function parseChart(chartText) {
  const slots = [];
  let section = "";
  const tokens = chartText.match(/\[[^\]]+\]|[^\s|]+/g) || [];
  for (const tok of tokens) {
    if (tok.startsWith("[") && tok.endsWith("]")) {
      section = tok.slice(1, -1).trim();
      continue;
    }
    const parsed = parseChordToken(tok);
    if (parsed) {
      slots.push({ ...parsed, section });
    }
  }
  return slots;
}

export function scoreSlotAgainstChroma(slot, chroma, capo = 0) {
  if (!slot || !chroma || chroma.length !== 12) return 0;
  let norm = 0;
  for (let i = 0; i < 12; i++) norm += chroma[i] * chroma[i];
  norm = Math.sqrt(norm);
  if (norm <= 1e-6) return 0;

  const shift = ((Number(capo) || 0) % 12 + 12) % 12;
  const intervals = CHORD_TEMPLATES[slot.quality] || CHORD_TEMPLATES.maj;
  const tpl = new Float32Array(12);
  const inChord = new Uint8Array(12);
  for (const [semi, w] of intervals) {
    const pc = (slot.root + shift + semi) % 12;
    tpl[pc] = w;
    inChord[pc] = 1;
  }
  let tplNorm = 0;
  for (let i = 0; i < 12; i++) tplNorm += tpl[i] * tpl[i];
  tplNorm = Math.sqrt(tplNorm);
  if (tplNorm <= 1e-6) return 0;

  let dot = 0;
  let outPen = 0;
  for (let i = 0; i < 12; i++) {
    const c = chroma[i] / norm;
    if (inChord[i]) dot += c * (tpl[i] / tplNorm);
    else outPen += c * 0.18;
  }
  return Math.max(0, Math.min(1, dot - outPen));
}

export class WebSongTeleprompter {
  constructor(slots, title = "Custom Chart", bpm = 84, loopSong = true, capo = 0) {
    this.slots = slots;
    this.title = title;
    this.bpm = bpm;
    this.loopSong = loopSong;
    this.capo = Math.max(0, Math.min(11, Number(capo) || 0));
    this.beatsPerSlot = 4;
    this.minHoldSec = 0.4;

    this.index = -1;
    this.finished = false;
    this.lastAdvanceTime = 0;
    this._nextMatchSince = null;
    this.currScore = 0;
    this.nextScore = 0;
  }

  get currentSlot() {
    return this.index >= 0 && this.index < this.slots.length ? this.slots[this.index] : null;
  }

  get nextSlot() {
    if (this.slots.length === 0) return null;
    if (this.index < 0) return this.slots[0];
    if (this.index + 1 < this.slots.length) return this.slots[this.index + 1];
    return this.loopSong ? this.slots[0] : null;
  }

  restart(nowSec = 0) {
    this.index = -1;
    this.finished = false;
    this.lastAdvanceTime = nowSec;
    this._nextMatchSince = null;
    this.currScore = 0;
    this.nextScore = 0;
  }

  stepNext(nowSec) {
    if (this.slots.length === 0) return;
    if (this.index < 0) {
      this.index = 0;
    } else if (this.index + 1 < this.slots.length) {
      this.index += 1;
    } else if (this.loopSong) {
      this.index = 0;
    } else {
      this.finished = true;
      return;
    }
    this.finished = false;
    this.lastAdvanceTime = nowSec;
    this._nextMatchSince = null;
  }

  stepPrev(nowSec) {
    if (this.slots.length === 0) return;
    this.index = Math.max(0, this.index - 1);
    this.finished = false;
    this.lastAdvanceTime = nowSec;
    this._nextMatchSince = null;
  }

  jumpTo(idx, nowSec) {
    if (this.slots.length === 0) return;
    this.index = Math.max(0, Math.min(this.slots.length - 1, idx));
    this.finished = false;
    this.lastAdvanceTime = nowSec;
    this._nextMatchSince = null;
  }

  update(detection, nowSec) {
    if (this.slots.length === 0) {
      return {
        det: { ...detection, chordName: null, root: null, quality: null },
        status: "Enter chords and click Load Chart.",
      };
    }

    if (detection.bpm) this.bpm = detection.bpm;

    if (this.finished) {
      return {
        det: { ...detection, chordName: null, root: null, quality: null, confidence: 0 },
        status: `SONG COMPLETE — ${this.title} (click Restart to play again)`,
      };
    }

    // Require real gated chroma signal (not room-hiss RMS) so silence never false-triggers bars.
    let hasSignal = false;
    if (detection.chroma) {
      for (let i = 0; i < detection.chroma.length; i++) {
        if (detection.chroma[i] > 1e-4) {
          hasSignal = true;
          break;
        }
      }
    }

    const capoTag = this.capo > 0 ? ` · Capo ${this.capo}` : "";

    // Wait for first chord to start the song.
    if (this.index < 0) {
      const first = this.slots[0];
      this.nextScore = hasSignal ? scoreSlotAgainstChroma(first, detection.chroma, this.capo) : 0;
      if (hasSignal && (this.nextScore >= 0.45 || (detection.strumDetected && this.nextScore >= 0.3))) {
        this.index = 0;
        this.lastAdvanceTime = nowSec;
        this._nextMatchSince = null;
      } else {
        return {
          det: { ...detection, chordName: null, root: null, quality: null, confidence: this.nextScore },
          status: `READY${capoTag} — Strum [${first.label}] to start "${this.title}"`,
        };
      }
    }

    const curr = this.slots[this.index];
    const nxt = this.nextSlot;
    this.currScore = hasSignal ? scoreSlotAgainstChroma(curr, detection.chroma, this.capo) : 0;
    this.nextScore = nxt && hasSignal ? scoreSlotAgainstChroma(nxt, detection.chroma, this.capo) : 0;

    const elapsed = nowSec - this.lastAdvanceTime;
    if (nxt && hasSignal) {
      const sameChord = nxt.root === curr.root && nxt.quality === curr.quality;
      if (sameChord) {
        const barSec = (60 / this.bpm) * this.beatsPerSlot;
        if (
          this.currScore >= 0.32 &&
          ((detection.strumDetected && elapsed >= barSec * 0.72) || elapsed >= barSec * 1.05)
        ) {
          this.stepNext(nowSec);
        }
      } else {
        const nextWins = this.nextScore >= 0.48 && this.nextScore > this.currScore + 0.06;
        if (elapsed >= this.minHoldSec && nextWins) {
          if (this._nextMatchSince === null) {
            this._nextMatchSince = nowSec;
          } else if (nowSec - this._nextMatchSince >= 0.075 || detection.strumDetected) {
            this.stepNext(nowSec);
          }
        } else {
          this._nextMatchSince = null;
        }
      }
    } else {
      this._nextMatchSince = null;
    }

    const active = this.slots[this.index];
    const upcoming = this.nextSlot;
    const secStr = active.section ? ` · ${active.section}` : "";
    const shiftedRoot = (active.root + this.capo) % 12;
    return {
      det: {
        ...detection,
        chordName: active.label,
        root: shiftedRoot,
        quality: active.quality,
        confidence: Math.max(this.currScore, 0.85),
        bpm: this.bpm,
      },
      status: `BAR ${this.index + 1}/${this.slots.length}${secStr}${capoTag} — Playing [${active.label}] · Next: ${upcoming ? upcoming.label : "END"}`,
    };
  }
}
