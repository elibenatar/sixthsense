import { NOTE_NAMES, WebAudioAnalyzer } from "./analyzer.js?v=056";
import { WebAccompanist, WebOutput, midiToNoteName } from "./accompanist.js?v=056";
import { WebOneManBand } from "./band.js?v=056";
import { WebChordLooper, WebRiffTrader } from "./riff_trader.js?v=056";
import { PRESET_SONGS, WebSongTeleprompter, parseChart } from "./song_sheet.js?v=056";

const TRADE_MODES = new Set(["trade_mirror", "trade_harmony", "trade_answer"]);
const CHORD_MODES = new Set(["strum_lock", "individual", "continuous"]);
const ANALYSIS_INTERVAL_MS = 28; // ~35 Hz DSP & UI cadence
const SCHEDULER_INTERVAL_MS = 20; // Decoupled 50 Hz lookahead clock

// Tabs
const tabJam = document.getElementById("tabJam");
const tabSongSheet = document.getElementById("tabSongSheet");
const jamControls = document.getElementById("jamControls");
const jamLiveView = document.getElementById("jamLiveView");
const songSheetSetup = document.getElementById("songSheetSetup");
const songSheetLiveView = document.getElementById("songSheetLiveView");

// Shared Hardware Controls
const toggleBtn = document.getElementById("toggleBtn");
const audioSelect = document.getElementById("audioSelect");
const midiSelect = document.getElementById("midiSelect");
const channelSelect = document.getElementById("channelSelect");
const statusText = document.getElementById("statusText");
const pianoKeyboard = document.getElementById("pianoKeyboard");

// Free Jam Controls & Readouts
const styleSelect = document.getElementById("styleSelect");
const voiceSelect = document.getElementById("voiceSelect");
const gateSlider = document.getElementById("gateSlider");
const gateVal = document.getElementById("gateVal");
const trackingModeSelect = document.getElementById("trackingModeSelect");
const chordSetSelect = document.getElementById("chordSetSelect");
const voiceLeadingToggle = document.getElementById("voiceLeadingToggle");
const voiceLeadingLabel = document.getElementById("voiceLeadingLabel");
const humanizeToggle = document.getElementById("humanizeToggle");
const humanizeLabel = document.getElementById("humanizeLabel");
const sustainToggle = document.getElementById("sustainToggle");
const sustainLabel = document.getElementById("sustainLabel");
const dynamicEnergyToggle = document.getElementById("dynamicEnergyToggle");
const dynamicEnergyLabel = document.getElementById("dynamicEnergyLabel");
const feedbackGuardToggle = document.getElementById("feedbackGuardToggle");
const feedbackGuardLabel = document.getElementById("feedbackGuardLabel");
const sessionBar = document.getElementById("sessionBar");
const sessionText = document.getElementById("sessionText");
const lockLoopBtn = document.getElementById("lockLoopBtn");
const resetSessionBtn = document.getElementById("resetSessionBtn");
const chordDisplay = document.getElementById("chordDisplay");
const strumBadge = document.getElementById("strumBadge");
const confText = document.getElementById("confText");
const confBar = document.getElementById("confBar");
const bpmDisplay = document.getElementById("bpmDisplay");
const energyBadge = document.getElementById("energyBadge");
const levelBar = document.getElementById("levelBar");
const notesDisplay = document.getElementById("notesDisplay");
const chromaGrid = document.getElementById("chromaGrid");

// Vibe Presets & Tuning Summary
const jamPresetGrid = document.getElementById("jamPresetGrid");
const jamPresetBadge = document.getElementById("jamPresetBadge");
const jamPresetHint = document.getElementById("jamPresetHint");
const tuningSummary = document.getElementById("tuningSummary");
const tpPresetGrid = document.getElementById("tpPresetGrid");
const tpPresetBadge = document.getElementById("tpPresetBadge");

// Info Popover
const infoPopover = document.getElementById("infoPopover");
const infoPopoverTitle = document.getElementById("infoPopoverTitle");
const infoPopoverBody = document.getElementById("infoPopoverBody");
const infoPopoverClose = document.getElementById("infoPopoverClose");

// Song-Sheet Teleprompter Controls & Readouts
const presetSongSelect = document.getElementById("presetSongSelect");
const tpCapoSelect = document.getElementById("tpCapoSelect");
const tpEnsembleSelect = document.getElementById("tpEnsembleSelect");
const tpStyleSelect = document.getElementById("tpStyleSelect");
const tpVoiceSelect = document.getElementById("tpVoiceSelect");
const tpLoopToggle = document.getElementById("tpLoopToggle");
const chartInput = document.getElementById("chartInput");
const loadChartBtn = document.getElementById("loadChartBtn");
const tpStatusText = document.getElementById("tpStatusText");
const tpPrevBtn = document.getElementById("tpPrevBtn");
const tpNextBtn = document.getElementById("tpNextBtn");
const tpRestartBtn = document.getElementById("tpRestartBtn");
const tpPrevChord = document.getElementById("tpPrevChord");
const tpCurrChord = document.getElementById("tpCurrChord");
const tpNextChord = document.getElementById("tpNextChord");
const tpNextMatchText = document.getElementById("tpNextMatchText");
const tpBarCounter = document.getElementById("tpBarCounter");
const tpNextMatchBar = document.getElementById("tpNextMatchBar");
const tpChartGrid = document.getElementById("tpChartGrid");

const BLACK_PCS = new Set([1, 3, 6, 8, 10]);
const keyElements = new Map();
const chromaBars = [];
let tpTileElements = [];

function buildKeyboard() {
  for (let midi = 43; midi <= 79; midi++) {
    const pc = midi % 12;
    const isBlack = BLACK_PCS.has(pc);
    const el = document.createElement("div");
    el.className = isBlack ? "key-black" : "key-white";
    if (!isBlack && pc === 0) {
      el.textContent = midiToNoteName(midi);
    }
    pianoKeyboard.appendChild(el);
    keyElements.set(midi, el);
  }
}

function buildChromaBars() {
  for (let i = 0; i < 12; i++) {
    const col = document.createElement("div");
    col.className = "chroma-col";
    const wrap = document.createElement("div");
    wrap.className = "chroma-bar-wrap";
    const bar = document.createElement("div");
    bar.className = "chroma-bar";
    const label = document.createElement("div");
    label.className = "chroma-label";
    label.textContent = NOTE_NAMES[i];
    wrap.appendChild(bar);
    col.appendChild(wrap);
    col.appendChild(label);
    chromaGrid.appendChild(col);
    chromaBars.push(bar);
  }
}

buildKeyboard();
buildChromaBars();

let activeTab = "jam"; // "jam" | "teleprompter"
let midiAccess = null;
let audioCtx = null;
let mediaStream = null;
let analyserNode = null;
let analyzer = null;
let accompanist = new WebAccompanist(
  styleSelect.value,
  voiceLeadingToggle.checked,
  humanizeToggle.checked,
  sustainToggle.checked,
  dynamicEnergyToggle.checked,
  voiceSelect.value
);
let band = new WebOneManBand(
  styleSelect.value,
  voiceLeadingToggle.checked,
  humanizeToggle.checked,
  sustainToggle.checked,
  dynamicEnergyToggle.checked,
  voiceSelect.value
);
let trader = new WebRiffTrader("trade_mirror");
let looper = new WebChordLooper(4, 4);
let teleprompter = new WebSongTeleprompter(
  parseChart(PRESET_SONGS.let_it_be.chart),
  `${PRESET_SONGS.let_it_be.title} — ${PRESET_SONGS.let_it_be.artist}`,
  PRESET_SONGS.let_it_be.bpm,
  tpLoopToggle.checked,
  PRESET_SONGS.let_it_be.capo || 0
);
let output = new WebOutput(null);
let rafId = null;
let schedulerId = null;
let running = false;

// UI diff cache
let prevChordStr = "---";
let prevBpmStr = "--- BPM";
let prevConfPct = -1;
let prevLevelPct = -1;
let prevStrum = false;
let prevNotesStr = "(silent)";
let prevSessionStr = "";
let prevEnergyTier = "";
let prevTpIdx = -2;
let prevTpStatus = "";
const prevActiveKeys = new Set();

function renderTeleprompterGrid() {
  tpChartGrid.innerHTML = "";
  tpTileElements = [];
  let lastSec = "";
  teleprompter.slots.forEach((slot, idx) => {
    const tile = document.createElement("button");
    tile.type = "button";
    tile.className = "tp-tile";
    const secHtml = slot.section && slot.section !== lastSec
      ? `<span class="tp-tile-sec">${slot.section}</span>`
      : `<span class="tp-tile-sec">&nbsp;</span>`;
    lastSec = slot.section || lastSec;
    tile.innerHTML = `${secHtml}<span class="tp-tile-chord">${slot.label}</span>`;
    tile.addEventListener("click", () => {
      const nowSec = audioCtx ? audioCtx.currentTime : performance.now() / 1000;
      teleprompter.jumpTo(idx, nowSec);
      updateTeleprompterVisuals(`Jumped to Bar ${idx + 1}/${teleprompter.slots.length}: [${slot.label}]`);
    });
    tpChartGrid.appendChild(tile);
    tpTileElements.push(tile);
  });
  prevTpIdx = -2;
  updateTeleprompterVisuals(`Loaded "${teleprompter.title}" (${teleprompter.slots.length} bars)`);
}

function updateTeleprompterVisuals(statusLine = null) {
  const idx = teleprompter.index;
  const slots = teleprompter.slots;
  if (idx !== prevTpIdx) {
    prevTpIdx = idx;
    tpPrevChord.textContent = idx > 0 ? slots[idx - 1].label : "---";
    tpCurrChord.textContent = idx >= 0 && idx < slots.length ? slots[idx].label : slots[0]?.label || "---";
    tpNextChord.textContent = teleprompter.nextSlot ? teleprompter.nextSlot.label : "END";
    tpBarCounter.textContent = `Bar ${Math.max(0, idx + 1)} / ${slots.length}`;

    tpTileElements.forEach((el, i) => {
      el.classList.toggle("active", i === idx);
      el.classList.toggle("upcoming", i === idx + 1 || (idx < 0 && i === 0));
      el.classList.toggle("past", idx >= 0 && i < idx);
    });
  }
  const pct = Math.round((teleprompter.nextScore || 0) * 100);
  tpNextMatchText.textContent = `${pct}%`;
  tpNextMatchBar.style.width = `${pct}%`;
  if (statusLine && statusLine !== prevTpStatus) {
    tpStatusText.textContent = statusLine;
    prevTpStatus = statusLine;
  }
}

function loadTeleprompterChart(chartText, title = "Custom Chart", bpm = 84, capo = Number(tpCapoSelect.value) || 0) {
  const slots = parseChart(chartText);
  if (slots.length === 0) {
    tpStatusText.textContent = "No valid chords found — try e.g. C G Am F | C G F C";
    return;
  }
  output.allNotesOff();
  accompanist.reset(output);
  band.reset(output);
  teleprompter = new WebSongTeleprompter(slots, title, bpm, tpLoopToggle.checked, capo);
  renderTeleprompterGrid();
  const capoNote = capo > 0 ? ` · Capo ${capo}` : "";
  updateTeleprompterVisuals(`Loaded "${teleprompter.title}" (${teleprompter.slots.length} bars${capoNote})`);
}

renderTeleprompterGrid();

function setActiveTab(tab) {
  if (tab === activeTab) return;
  activeTab = tab;
  const isJam = tab === "jam";
  tabJam.classList.toggle("active", isJam);
  tabJam.setAttribute("aria-selected", String(isJam));
  tabSongSheet.classList.toggle("active", !isJam);
  tabSongSheet.setAttribute("aria-selected", String(!isJam));

  jamControls.classList.toggle("hidden", !isJam);
  jamLiveView.classList.toggle("hidden", !isJam);
  songSheetSetup.classList.toggle("hidden", isJam);
  songSheetLiveView.classList.toggle("hidden", isJam);

  output.allNotesOff();
  accompanist.reset(output);
  band.reset(output);
  trader.reset(output);
  looper.reset(accompanist, output);
  if (!isJam) {
    accompanist.style = tpStyleSelect.value;
    band.style = tpStyleSelect.value;
    accompanist.baseVoice = tpVoiceSelect.value;
    band.baseVoice = tpVoiceSelect.value;
    output.setVoice(tpVoiceSelect.value);
    if (analyzer) analyzer.trackingMode = "continuous";
  } else {
    accompanist.style = styleSelect.value;
    band.style = styleSelect.value;
    accompanist.baseVoice = voiceSelect.value;
    band.baseVoice = voiceSelect.value;
    output.setVoice(voiceSelect.value);
    if (analyzer) {
      analyzer.trackingMode = CHORD_MODES.has(trackingModeSelect.value)
        ? trackingModeSelect.value
        : "strum_lock";
    }
  }
}

tabJam.addEventListener("click", () => setActiveTab("jam"));
tabSongSheet.addEventListener("click", () => setActiveTab("teleprompter"));

function syncSessionBarVisibility() {
  const mode = trackingModeSelect.value;
  const isSpecial = TRADE_MODES.has(mode) || mode === "teach_loop" || mode === "one_man_band";
  sessionBar.classList.toggle("hidden", !isSpecial);
  lockLoopBtn.classList.toggle("hidden", mode !== "teach_loop");
  if (TRADE_MODES.has(mode)) {
    prevSessionStr = "YOUR TURN — Play a short riff, then pause to let piano answer!";
    sessionText.textContent = prevSessionStr;
  } else if (mode === "teach_loop") {
    prevSessionStr = "TEACHING (0/4): Play 4 chords, or click Lock Loop Now";
    sessionText.textContent = prevSessionStr;
  } else if (mode === "one_man_band") {
    prevSessionStr = "ONE MAN BAND — Strum a chord to bring in Keys, Acoustic Bass & Drums!";
    sessionText.textContent = prevSessionStr;
  }
}

syncSessionBarVisibility();

async function initMidiAndAudioDevices() {
  if (navigator.requestMIDIAccess) {
    try {
      midiAccess = await navigator.requestMIDIAccess();
      refreshMidiOutputs();
      midiAccess.onstatechange = refreshMidiOutputs;
    } catch {
      statusText.textContent = "Web MIDI permission denied — Browser Synth is still available.";
    }
  } else {
    statusText.textContent = "Web MIDI not supported in this browser (use Chrome/Edge for USB keyboards). Browser Synth is ready.";
  }
  await refreshAudioInputs();
}

async function refreshAudioInputs() {
  if (!navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) return;
  const prev = audioSelect.value;
  audioSelect.innerHTML = '<option value="">Default Microphone</option>';
  const devs = await navigator.mediaDevices.enumerateDevices();
  const inputs = devs.filter((d) => d.kind === "audioinput");
  for (const dev of inputs) {
    if (!dev.deviceId) continue;
    const opt = document.createElement("option");
    opt.value = dev.deviceId;
    opt.textContent = dev.label || `Microphone (${dev.deviceId.slice(0, 6)})`;
    audioSelect.appendChild(opt);
  }
  if (prev) audioSelect.value = prev;
}

function refreshMidiOutputs() {
  const prev = midiSelect.value;
  midiSelect.innerHTML = '<option value="synth">Browser Synth (Speakers / Headphones)</option>';
  let casioId = null;
  for (const port of midiAccess.outputs.values()) {
    const opt = document.createElement("option");
    opt.value = port.id;
    opt.textContent = port.name;
    midiSelect.appendChild(opt);
    if (port.name.toLowerCase().includes("casio") || port.name.toLowerCase().includes("ct-s100")) {
      casioId = port.id;
    }
  }
  if (casioId) {
    midiSelect.value = casioId;
    applyMidiSelection();
  } else if (prev) {
    midiSelect.value = prev;
  }
}

function applyMidiSelection() {
  output.setChannel(Number(channelSelect.value));
  const activeVoice = activeTab === "teleprompter" ? tpVoiceSelect.value : voiceSelect.value;
  if (!midiAccess || midiSelect.value === "synth") {
    output.setMidiPort(null);
    return;
  }
  const port = midiAccess.outputs.get(midiSelect.value) || null;
  output.setMidiPort(port);
  output.setVoice(activeVoice);
}

function updateKeyboardVisuals(activeNotes) {
  for (const midi of prevActiveKeys) {
    if (!activeNotes.has(midi)) {
      const el = keyElements.get(midi);
      if (el) el.classList.remove("active");
      prevActiveKeys.delete(midi);
    }
  }
  for (const midi of activeNotes) {
    if (!prevActiveKeys.has(midi)) {
      const el = keyElements.get(midi);
      if (el) el.classList.add("active");
      prevActiveKeys.add(midi);
    }
  }
}

async function start() {
  const audioConstraints = {
    echoCancellation: false,
    noiseSuppression: false,
    autoGainControl: false,
  };
  if (audioSelect.value) {
    audioConstraints.deviceId = { exact: audioSelect.value };
  }

  mediaStream = await navigator.mediaDevices.getUserMedia({ audio: audioConstraints });
  await refreshAudioInputs();

  audioCtx = new AudioContext({ latencyHint: "interactive" });
  if (audioCtx.state === "suspended") {
    await audioCtx.resume();
  }
  output.setAudioContext(audioCtx);
  applyMidiSelection();

  const source = audioCtx.createMediaStreamSource(mediaStream);
  analyserNode = audioCtx.createAnalyser();
  analyserNode.fftSize = 4096;
  analyserNode.smoothingTimeConstant = 0;
  source.connect(analyserNode);

  analyzer = new WebAudioAnalyzer(audioCtx.sampleRate, analyserNode.fftSize);
  analyzer.noiseFloor = Number(gateSlider.value);
  analyzer.feedbackGuard = feedbackGuardToggle.checked;
  analyzer.includeSevenths = chordSetSelect.value === "extended";
  analyzer.trackingMode =
    activeTab === "teleprompter"
      ? "continuous"
      : CHORD_MODES.has(trackingModeSelect.value)
        ? trackingModeSelect.value
        : "strum_lock";

  const activeStyle = activeTab === "teleprompter" ? tpStyleSelect.value : styleSelect.value;
  const activeVoice = activeTab === "teleprompter" ? tpVoiceSelect.value : voiceSelect.value;
  accompanist = new WebAccompanist(
    activeStyle,
    voiceLeadingToggle.checked,
    humanizeToggle.checked,
    sustainToggle.checked,
    dynamicEnergyToggle.checked,
    activeVoice
  );
  accompanist.feedbackGuard = feedbackGuardToggle.checked;
  band = new WebOneManBand(
    activeStyle,
    voiceLeadingToggle.checked,
    humanizeToggle.checked,
    sustainToggle.checked,
    dynamicEnergyToggle.checked,
    activeVoice
  );
  band.feedbackGuard = feedbackGuardToggle.checked;
  trader = new WebRiffTrader(TRADE_MODES.has(trackingModeSelect.value) ? trackingModeSelect.value : "trade_mirror");
  looper = new WebChordLooper(4, 4);

  const timeBuf = new Float32Array(analyserNode.fftSize);
  const freqDbBuf = new Float32Array(analyserNode.frequencyBinCount);
  const zeroChroma = new Float32Array(12);

  running = true;
  toggleBtn.textContent = "Stop Listening";
  toggleBtn.classList.add("active");
  statusText.textContent = `Listening (${audioCtx.sampleRate} Hz, raw mic + lookahead clock)...`;

  // Decoupled lookahead scheduler driven by audioCtx.currentTime
  schedulerId = setInterval(() => {
    if (!running || !audioCtx) return;
    const nowSec = audioCtx.currentTime;

    if (activeTab === "teleprompter") {
      if (tpEnsembleSelect.value === "band") {
        band.scheduleTick(output, nowSec);
      } else {
        accompanist.scheduleTick(output, nowSec);
      }
      return;
    }

    const mode = trackingModeSelect.value;
    if (TRADE_MODES.has(mode)) {
      const s = trader.scheduleTick(output, nowSec);
      if (s && s !== prevSessionStr) {
        sessionText.textContent = s;
        prevSessionStr = s;
      }
    } else if (mode === "one_man_band") {
      const s = band.scheduleTick(output, nowSec);
      if (s && s !== prevSessionStr) {
        sessionText.textContent = s;
        prevSessionStr = s;
      }
    } else if (mode === "teach_loop") {
      const s = looper.scheduleTick(accompanist, output, nowSec);
      if (s && s !== prevSessionStr) {
        sessionText.textContent = s;
        prevSessionStr = s;
      }
    } else {
      accompanist.scheduleTick(output, nowSec);
    }
  }, SCHEDULER_INTERVAL_MS);

  let lastTickMs = 0;

  const tick = (nowMs) => {
    if (!running || !audioCtx) return;
    rafId = requestAnimationFrame(tick);

    if (nowMs - lastTickMs < ANALYSIS_INTERVAL_MS) return;
    lastTickMs = nowMs;

    const nowSec = audioCtx.currentTime;

    if (activeTab === "teleprompter") {
      analyserNode.getFloatTimeDomainData(timeBuf);
      analyserNode.getFloatFrequencyData(freqDbBuf);
      const useBand = tpEnsembleSelect.value === "band";
      const lastTrig = useBand ? band.lastTriggerTime : accompanist.lastTriggerTime;
      const rawDet = analyzer.processFrame(timeBuf, freqDbBuf, nowSec, output.activeNotes, lastTrig);
      const { det: chartDet, status } = teleprompter.update(rawDet, nowSec);
      if (useBand) {
        band.update(chartDet, output, nowSec);
      } else {
        accompanist.update(chartDet, output, nowSec);
      }
      updateTeleprompterVisuals(status);
      updateKeyboardVisuals(output.activeNotes);
      return;
    }

    const mode = trackingModeSelect.value;
    let det;
    if (TRADE_MODES.has(mode) && trader.phase === "responding") {
      det = {
        chordName: null,
        root: null,
        quality: null,
        confidence: 0,
        rms: 0,
        strumDetected: false,
        bpm: null,
        chroma: zeroChroma,
        detectedMidi: null,
      };
    } else {
      analyserNode.getFloatTimeDomainData(timeBuf);
      analyserNode.getFloatFrequencyData(freqDbBuf);
      const lastTrig = TRADE_MODES.has(mode)
        ? trader.lastTriggerTime
        : mode === "one_man_band"
          ? band.lastTriggerTime
          : accompanist.lastTriggerTime;
      det = analyzer.processFrame(timeBuf, freqDbBuf, nowSec, output.activeNotes, lastTrig);

      if (TRADE_MODES.has(mode)) {
        trader.mode = mode;
        const s = trader.update(det, output, nowSec);
        if (s !== prevSessionStr) {
          sessionText.textContent = s;
          prevSessionStr = s;
        }
      } else if (mode === "one_man_band") {
        const s = band.update(det, output, nowSec);
        if (s !== prevSessionStr) {
          sessionText.textContent = s;
          prevSessionStr = s;
        }
      } else if (mode === "teach_loop") {
        const s = looper.update(det, accompanist, output, nowSec);
        if (s !== prevSessionStr) {
          sessionText.textContent = s;
          prevSessionStr = s;
        }
      } else {
        accompanist.update(det, output, nowSec);
      }
    }

    const chordStr = TRADE_MODES.has(mode)
      ? det.detectedMidi !== null
        ? midiToNoteName(det.detectedMidi)
        : "---"
      : det.chordName || "---";
    if (chordStr !== prevChordStr) {
      chordDisplay.textContent = chordStr;
      prevChordStr = chordStr;
    }

    if (det.strumDetected !== prevStrum) {
      strumBadge.classList.toggle("hidden", !det.strumDetected);
      prevStrum = det.strumDetected;
    }

    const confPct = Math.round(det.confidence * 100);
    if (confPct !== prevConfPct) {
      confText.textContent = `${confPct}%`;
      confBar.style.width = `${confPct}%`;
      prevConfPct = confPct;
    }

    const bpmStr = det.bpm ? `${det.bpm.toFixed(1)} BPM` : "--- BPM";
    if (bpmStr !== prevBpmStr) {
      bpmDisplay.textContent = bpmStr;
      prevBpmStr = bpmStr;
    }

    if (dynamicEnergyToggle.checked) {
      const tier = mode === "one_man_band" ? band.energy.tier : accompanist.energy.tier;
      if (tier !== prevEnergyTier) {
        energyBadge.textContent = tier.toUpperCase();
        energyBadge.className = `energy-badge ${tier}`;
        prevEnergyTier = tier;
      }
    } else if (prevEnergyTier !== "off") {
      energyBadge.className = "energy-badge hidden";
      prevEnergyTier = "off";
    }

    const levelPct = Math.min(100, Math.round((det.rms / 0.12) * 100));
    if (levelPct !== prevLevelPct) {
      levelBar.style.width = `${levelPct}%`;
      prevLevelPct = levelPct;
    }

    for (let i = 0; i < 12; i++) {
      chromaBars[i].style.height = `${Math.round(det.chroma[i] * 100)}%`;
    }

    const active = output.activeNotes;
    const notesStr = active.size
      ? [...active].sort((a, b) => a - b).map(midiToNoteName).join(", ")
      : "(silent)";
    if (notesStr !== prevNotesStr) {
      notesDisplay.textContent = notesStr;
      prevNotesStr = notesStr;
    }
    updateKeyboardVisuals(active);
  };
  rafId = requestAnimationFrame(tick);
}

function stop() {
  running = false;
  if (rafId) cancelAnimationFrame(rafId);
  if (schedulerId) {
    clearInterval(schedulerId);
    schedulerId = null;
  }
  output.allNotesOff();
  updateKeyboardVisuals(new Set());
  for (const bar of chromaBars) bar.style.height = "0%";
  if (mediaStream) {
    mediaStream.getTracks().forEach((t) => t.stop());
    mediaStream = null;
  }
  if (audioCtx) {
    audioCtx.close();
    audioCtx = null;
    output.setAudioContext(null);
  }
  toggleBtn.textContent = "Start Listening";
  toggleBtn.classList.remove("active");
  prevChordStr = "---";
  prevNotesStr = "(silent)";
  prevConfPct = -1;
  prevLevelPct = -1;
  chordDisplay.textContent = "---";
  notesDisplay.textContent = "(silent)";
  confText.textContent = "0%";
  confBar.style.width = "0%";
  levelBar.style.width = "0%";
  statusText.textContent = "Stopped.";
}

toggleBtn.addEventListener("click", () => {
  if (running) {
    stop();
  } else {
    start().catch((err) => {
      statusText.textContent = `Error: ${err.message}`;
    });
  }
});

const JAM_PRESETS = {
  lush_strings: {
    label: "Lush Strings Pad",
    hint: "Strum open chords at any pace — warm sustained strings float underneath with zero tempo clash. Tweak any knob below to customize.",
    mode: "strum_lock",
    style: "sustained",
    voice: "48",
    chordSet: "basic",
    voiceLeading: true,
    humanize: true,
    sustain: true,
    dynamicEnergy: false,
  },
  warm_ep: {
    label: "Warm Electric Piano",
    hint: "Gentle Rhodes chord pulses that breathe smoothly with your strumming. Great for slow pop, folk, and acoustic ballads.",
    mode: "strum_lock",
    style: "ballad",
    voice: "4",
    chordSet: "basic",
    voiceLeading: true,
    humanize: true,
    sustain: true,
    dynamicEnergy: false,
  },
  jam_looper: {
    label: "4-Chord Jam Looper",
    hint: "Strum 4 chords once (e.g. Em -> C -> G -> D), then click Lock Loop Now — the piano keeps rock-solid time while you solo freely!",
    mode: "teach_loop",
    style: "ballad",
    voice: "0",
    chordSet: "basic",
    voiceLeading: true,
    humanize: true,
    sustain: true,
    dynamicEnergy: false,
  },
  full_band: {
    label: "Full Backing Band",
    hint: "Keys (Ch 1), Acoustic Bass (Ch 2), and Drums (Ch 10) synced to your guitar — keep a steady 4/4 strum so the groove locks in.",
    mode: "one_man_band",
    style: "coldplay_pulse",
    voice: "0",
    chordSet: "basic",
    voiceLeading: true,
    humanize: true,
    sustain: true,
    dynamicEnergy: false,
  },
  trade_riffs: {
    label: "Trade Riffs",
    hint: "Play a short single-note guitar lick (3–6 notes), then pause ~0.5s — the keyboard answers back in your key!",
    mode: "trade_answer",
    style: "ballad",
    voice: "4",
    chordSet: "basic",
    voiceLeading: true,
    humanize: true,
    sustain: true,
    dynamicEnergy: false,
  },
};

const TP_PRESETS = {
  tp_strings: { label: "Lush Strings", ensemble: "piano", style: "sustained", voice: "48" },
  tp_ballad: { label: "Piano Ballad", ensemble: "piano", style: "ballad", voice: "4" },
  tp_band: { label: "Full Backing Band", ensemble: "band", style: "ballad", voice: "0" },
};

function updateTuningSummary() {
  if (!tuningSummary) return;
  const parts = [`Gate ${Number(gateSlider.value).toFixed(3)}`];
  parts.push(`Feedback ${feedbackGuardToggle.checked ? "ON" : "OFF"}`);
  parts.push(`Sustain ${sustainToggle.checked ? "ON" : "OFF"}`);
  if (dynamicEnergyToggle.checked) parts.push("Dyn Energy ON");
  tuningSummary.textContent = parts.join(" · ");
}

function syncJamPresetIndicator() {
  let matchedKey = null;
  for (const [key, p] of Object.entries(JAM_PRESETS)) {
    if (
      trackingModeSelect.value === p.mode &&
      styleSelect.value === p.style &&
      voiceSelect.value === p.voice &&
      chordSetSelect.value === p.chordSet &&
      voiceLeadingToggle.checked === p.voiceLeading &&
      humanizeToggle.checked === p.humanize &&
      sustainToggle.checked === p.sustain &&
      dynamicEnergyToggle.checked === p.dynamicEnergy
    ) {
      matchedKey = key;
      break;
    }
  }
  jamPresetGrid.querySelectorAll("[data-jam-preset]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.jamPreset === matchedKey);
  });
  if (matchedKey) {
    const preset = JAM_PRESETS[matchedKey];
    jamPresetBadge.textContent = preset.label;
    jamPresetBadge.classList.remove("custom");
    jamPresetHint.textContent = preset.hint;
  } else {
    jamPresetBadge.textContent = "Custom";
    jamPresetBadge.classList.add("custom");
    jamPresetHint.textContent = "Custom setup — click any Vibe Preset above to snap back to a tuned combination.";
  }
}

function applyJamPreset(key) {
  const p = JAM_PRESETS[key];
  if (!p) return;

  trackingModeSelect.value = p.mode;
  styleSelect.value = p.style;
  voiceSelect.value = p.voice;
  chordSetSelect.value = p.chordSet;
  voiceLeadingToggle.checked = p.voiceLeading;
  humanizeToggle.checked = p.humanize;
  sustainToggle.checked = p.sustain;
  dynamicEnergyToggle.checked = p.dynamicEnergy;

  // Apply cleanly to live engine & toggle labels without touching hardware/mic/feedback guard.
  output.allNotesOff();
  accompanist.reset(output);
  band.reset(output);
  trader.reset(output);
  looper.reset(accompanist, output);

  accompanist.style = p.style;
  band.style = p.style;
  accompanist.baseVoice = p.voice;
  band.baseVoice = p.voice;
  accompanist.voiceLeading = p.voiceLeading;
  band.voiceLeading = p.voiceLeading;
  accompanist.humanize = p.humanize;
  band.humanize = p.humanize;
  accompanist.sustainPedal = p.sustain;
  band.sustainPedal = p.sustain;
  accompanist.dynamicEnergy = p.dynamicEnergy;
  band.dynamicEnergy = p.dynamicEnergy;

  if (!p.sustain) output.setSustain(false, 0);
  if (activeTab === "jam") output.setVoice(p.voice);

  if (analyzer) {
    analyzer.includeSevenths = p.chordSet === "extended";
    if (activeTab === "jam") {
      analyzer.trackingMode = CHORD_MODES.has(p.mode) ? p.mode : "strum_lock";
    }
  }
  if (TRADE_MODES.has(p.mode)) trader.mode = p.mode;

  voiceLeadingLabel.textContent = p.voiceLeading ? "On (closest chord shapes)" : "Off (root position)";
  humanizeLabel.textContent = p.humanize ? "On (natural micro-roll & touch)" : "Off (exact grid & flat velocity)";
  sustainLabel.textContent = p.sustain ? "On (clears cleanly per chord)" : "Off (dry piano notes)";
  dynamicEnergyLabel.textContent = p.dynamicEnergy ? "On (Soft Verse -> Loud Chorus)" : "Off (fixed style)";
  prevEnergyTier = "";
  if (!p.dynamicEnergy) energyBadge.className = "energy-badge hidden";

  syncSessionBarVisibility();
  updateTuningSummary();
  syncJamPresetIndicator();
}

function syncTpPresetIndicator() {
  let matchedKey = null;
  for (const [key, p] of Object.entries(TP_PRESETS)) {
    if (
      tpEnsembleSelect.value === p.ensemble &&
      tpStyleSelect.value === p.style &&
      tpVoiceSelect.value === p.voice
    ) {
      matchedKey = key;
      break;
    }
  }
  tpPresetGrid.querySelectorAll("[data-tp-preset]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tpPreset === matchedKey);
  });
  if (matchedKey) {
    tpPresetBadge.textContent = TP_PRESETS[matchedKey].label;
    tpPresetBadge.classList.remove("custom");
  } else {
    tpPresetBadge.textContent = "Custom";
    tpPresetBadge.classList.add("custom");
  }
}

function applyTpPreset(key) {
  const p = TP_PRESETS[key];
  if (!p) return;
  tpEnsembleSelect.value = p.ensemble;
  tpStyleSelect.value = p.style;
  tpVoiceSelect.value = p.voice;

  output.allNotesOff();
  accompanist.reset(output);
  band.reset(output);
  if (activeTab === "teleprompter") {
    accompanist.style = p.style;
    band.style = p.style;
    accompanist.baseVoice = p.voice;
    band.baseVoice = p.voice;
    output.setVoice(p.voice);
  }
  syncTpPresetIndicator();
}

jamPresetGrid.addEventListener("click", (e) => {
  const btn = e.target.closest("[data-jam-preset]");
  if (btn) applyJamPreset(btn.dataset.jamPreset);
});
tpPresetGrid.addEventListener("click", (e) => {
  const btn = e.target.closest("[data-tp-preset]");
  if (btn) applyTpPreset(btn.dataset.tpPreset);
});

midiSelect.addEventListener("change", applyMidiSelection);
channelSelect.addEventListener("change", () => {
  output.setChannel(Number(channelSelect.value));
  output.setVoice(activeTab === "teleprompter" ? tpVoiceSelect.value : voiceSelect.value);
});
styleSelect.addEventListener("change", () => {
  accompanist.style = styleSelect.value;
  band.style = styleSelect.value;
  syncJamPresetIndicator();
});
voiceSelect.addEventListener("change", () => {
  accompanist.baseVoice = voiceSelect.value;
  band.baseVoice = voiceSelect.value;
  output.setVoice(voiceSelect.value);
  syncJamPresetIndicator();
});

function formatGateLabel(val) {
  const num = Number(val);
  const tier = num <= 0.006 ? "Sensitive" : num <= 0.014 ? "Balanced" : "Strict";
  return `${tier} · ${num.toFixed(3)}`;
}

gateVal.textContent = formatGateLabel(gateSlider.value);
gateSlider.addEventListener("input", () => {
  gateVal.textContent = formatGateLabel(gateSlider.value);
  if (analyzer) analyzer.noiseFloor = Number(gateSlider.value);
  updateTuningSummary();
});
chordSetSelect.addEventListener("change", () => {
  if (analyzer) analyzer.includeSevenths = chordSetSelect.value === "extended";
  syncJamPresetIndicator();
});
trackingModeSelect.addEventListener("change", () => {
  const mode = trackingModeSelect.value;
  output.allNotesOff();
  accompanist.reset(output);
  band.reset(output);
  trader.reset(output);
  looper.reset(accompanist, output);
  if (analyzer) {
    analyzer.trackingMode = CHORD_MODES.has(mode) ? mode : "strum_lock";
  }
  if (TRADE_MODES.has(mode)) trader.mode = mode;
  syncSessionBarVisibility();
  syncJamPresetIndicator();
});
voiceLeadingToggle.addEventListener("change", () => {
  const on = voiceLeadingToggle.checked;
  voiceLeadingLabel.textContent = on ? "On (closest chord shapes)" : "Off (root position)";
  accompanist.voiceLeading = on;
  band.voiceLeading = on;
  syncJamPresetIndicator();
});
humanizeToggle.addEventListener("change", () => {
  const on = humanizeToggle.checked;
  humanizeLabel.textContent = on ? "On (natural micro-roll & touch)" : "Off (exact grid & flat velocity)";
  accompanist.humanize = on;
  band.humanize = on;
  syncJamPresetIndicator();
});
sustainToggle.addEventListener("change", () => {
  const on = sustainToggle.checked;
  sustainLabel.textContent = on ? "On (clears cleanly per chord)" : "Off (dry piano notes)";
  accompanist.sustainPedal = on;
  band.sustainPedal = on;
  if (!on) output.setSustain(false, 0);
  updateTuningSummary();
  syncJamPresetIndicator();
});
dynamicEnergyToggle.addEventListener("change", () => {
  const on = dynamicEnergyToggle.checked;
  dynamicEnergyLabel.textContent = on ? "On (Soft Verse -> Loud Chorus)" : "Off (fixed style)";
  accompanist.dynamicEnergy = on;
  band.dynamicEnergy = on;
  prevEnergyTier = "";
  if (!on) {
    energyBadge.className = "energy-badge hidden";
    output.setVoice(voiceSelect.value);
  }
  updateTuningSummary();
  syncJamPresetIndicator();
});
feedbackGuardToggle.addEventListener("change", () => {
  const on = feedbackGuardToggle.checked;
  feedbackGuardLabel.textContent = on
    ? "On (recommended for mobile / speakers)"
    : "Off (recommended for headphones / interface)";
  if (analyzer) analyzer.feedbackGuard = on;
  accompanist.feedbackGuard = on;
  band.feedbackGuard = on;
  updateTuningSummary();
});
lockLoopBtn.addEventListener("click", () => {
  const nowSec = audioCtx ? audioCtx.currentTime : performance.now() / 1000;
  if (looper.lockNow(nowSec)) {
    prevSessionStr = "LOOP LOCKED — Solo freely!";
    sessionText.textContent = prevSessionStr;
  }
});
resetSessionBtn.addEventListener("click", () => {
  band.reset(output);
  trader.reset(output);
  looper.reset(accompanist, output);
  syncSessionBarVisibility();
});

// Song-Sheet Teleprompter Listeners
presetSongSelect.addEventListener("change", () => {
  const key = presetSongSelect.value;
  if (key === "custom") return;
  const preset = PRESET_SONGS[key];
  if (!preset) return;
  const capo = preset.capo || 0;
  tpCapoSelect.value = String(capo);
  chartInput.value = preset.chart;
  loadTeleprompterChart(preset.chart, `${preset.title} — ${preset.artist}`, preset.bpm, capo);
});
tpCapoSelect.addEventListener("change", () => {
  const capo = Number(tpCapoSelect.value) || 0;
  teleprompter.capo = capo;
  output.allNotesOff();
  accompanist.reset(output);
  band.reset(output);
  const capoMsg = capo > 0 ? `Capo ${capo} (listening & playing +${capo} semitones)` : "No Capo (Open position)";
  updateTeleprompterVisuals(`${capoMsg} — keep playing the displayed chord shapes!`);
});
loadChartBtn.addEventListener("click", () => {
  presetSongSelect.value = "custom";
  loadTeleprompterChart(chartInput.value, "Custom Chart", 84, Number(tpCapoSelect.value) || 0);
});
tpEnsembleSelect.addEventListener("change", () => {
  output.allNotesOff();
  accompanist.reset(output);
  band.reset(output);
  syncTpPresetIndicator();
});
tpStyleSelect.addEventListener("change", () => {
  accompanist.style = tpStyleSelect.value;
  band.style = tpStyleSelect.value;
  syncTpPresetIndicator();
});
tpVoiceSelect.addEventListener("change", () => {
  accompanist.baseVoice = tpVoiceSelect.value;
  band.baseVoice = tpVoiceSelect.value;
  if (activeTab === "teleprompter") output.setVoice(tpVoiceSelect.value);
  syncTpPresetIndicator();
});
tpLoopToggle.addEventListener("change", () => {
  teleprompter.loopSong = tpLoopToggle.checked;
});
tpPrevBtn.addEventListener("click", () => {
  const nowSec = audioCtx ? audioCtx.currentTime : performance.now() / 1000;
  teleprompter.stepPrev(nowSec);
  updateTeleprompterVisuals();
});
tpNextBtn.addEventListener("click", () => {
  const nowSec = audioCtx ? audioCtx.currentTime : performance.now() / 1000;
  teleprompter.stepNext(nowSec);
  updateTeleprompterVisuals();
});
tpRestartBtn.addEventListener("click", () => {
  const nowSec = audioCtx ? audioCtx.currentTime : performance.now() / 1000;
  teleprompter.restart(nowSec);
  accompanist.reset(output);
  band.reset(output);
  updateTeleprompterVisuals(`Restarted "${teleprompter.title}" — strum first chord to begin`);
});

const INFO_TIPS = {
  midi_output: {
    title: "MIDI Output",
    body: "Choose <strong>Browser Synth</strong> to hear accompaniment right from your phone or laptop speakers, or select your plugged-in USB-MIDI keyboard (like Casio CT-S100 or Roland FP-10) in Chrome or Edge.",
  },
  midi_channel: {
    title: "MIDI Channel",
    body: "Most keyboards listen on <strong>Channel 1</strong>. On keyboards like the Casio CT-S100, <strong>Channel 4</strong> plays whatever tone you picked on the keyboard's front panel, while <strong>Channel 10</strong> is reserved for drums.",
  },
  vibe_presets: {
    title: "Quick Vibe Presets",
    body: "One-click starting points tuned to sound musical immediately. Clicking a preset updates the controls below automatically without changing your mic or MIDI connection—and tweaking any knob switches the badge to <strong>Custom</strong>.",
  },
  tracking_mode: {
    title: "Jam / Tracking Mode",
    body: "Controls how SixthSense listens to you: <strong>Strum-Lock</strong> holds steady between strums, <strong>Individual Notes</strong> is for fingerpicking, <strong>One Man Band</strong> adds Bass + Drums, <strong>Trade Riffs</strong> plays call-and-response licks, and <strong>Teach &amp; Solo</strong> loops 4 chords while you solo.",
  },
  piano_style: {
    title: "Piano Style",
    body: "Picks the rhythm pattern the keyboard plays—<strong>Sustained</strong> holds smooth chords with zero tempo clash (easiest), <strong>Ballad</strong> pulses gently on the beat, while <strong>Arpeggio</strong>, <strong>Reggae Skank</strong>, <strong>Blues Shuffle</strong>, <strong>Alberti</strong>, and <strong>Coldplay Pulse</strong> play rhythmic grooves synced to your tempo.",
  },
  voice: {
    title: "Voice",
    body: "Chooses the instrument sound sent to your MIDI keyboard. Pick <strong>Strings</strong>, <strong>Warm Pad</strong>, or <strong>Electric Piano</strong> for the smoothest blend behind guitar, or <strong>Keep Keyboard Voice</strong> to use whatever sound is already selected on your keyboard.",
  },
  chord_set: {
    title: "Chord Set",
    body: "<strong>Basic (Major / Minor)</strong> is more accurate and less jumpy for most pop, rock, and campfire songs. Turn on <strong>Extended (+ Dominant 7ths)</strong> when playing blues or jazz progressions with 7th chords.",
  },
  mic_gate: {
    title: "Mic Noise Gate",
    body: "Sets how loud a strum must be before SixthSense reacts. Slide <strong>left</strong> if your guitar is quiet or far from the mic; slide <strong>right</strong> to ignore room fan noise, AC hum, or background chatter.",
  },
  voice_leading: {
    title: "Voice Leading",
    body: "Automatically chooses smooth piano inversions so the keyboard doesn't jump wildly up and down when chords change—just like a real pianist keeping their hands close together.",
  },
  humanize: {
    title: "Humanize",
    body: "Adds tiny natural timing rolls across chord notes and subtle volume variation so the keyboard feels played by real hands instead of a robotic MIDI grid.",
  },
  sustain_pedal: {
    title: "Sustain Pedal (MIDI CC 64)",
    body: "Holds the piano's damper pedal down between beats for a fuller, richer sound, then lifts and re-presses it cleanly on every chord change so notes never blur together.",
  },
  dynamic_energy: {
    title: "Dynamic Energy (Verse ↔ Chorus)",
    body: "Watches how hard you strum (auto-calibrated to your mic). Soft strumming drops into gentle sustained strings (<strong>Verse</strong>), medium playing uses your chosen style (<strong>Build</strong>), and loud strumming ramps up to driving pulses with octave doubling (<strong>Chorus</strong>).",
  },
  feedback_guard: {
    title: "Open-Speaker Feedback Guard",
    body: "Prevents your mic from hearing your own speakers and re-triggering chords. Keep <strong>On</strong> when using phone/laptop speakers or keyboard speakers; turn <strong>Off</strong> when wearing headphones or using a direct guitar interface for faster response.",
  },
  song_sheet_setup: {
    title: "Song-Sheet Setup",
    body: "Instead of guessing from all 36 chords, SixthSense compares your guitar strictly against <strong>Current Chord vs. Next Chord</strong> in the chart—advancing bar-by-bar at your exact speed so it never plays a wrong chord.",
  },
  tp_capo: {
    title: "Capo (Auto-Transpose)",
    body: "Auto-set when a song uses a capo in its original key (like <strong>Capo 4</strong> for Jolene). Clip your capo to that fret and play the easy chord shapes shown—SixthSense transposes both listening and piano automatically! Don't have a capo? Just set this to <strong>No Capo (Open)</strong>.",
  },
  tp_ensemble: {
    title: "Ensemble",
    body: "Choose <strong>Solo Piano</strong> for just keyboard accompaniment, or <strong>One Man Band</strong> to add Acoustic Bass (Ch 2) and Drums (Ch 10) synced to your chord chart.",
  },
  tp_loop: {
    title: "Loop Song",
    body: "Automatically wraps back to Bar 1 when you finish the last chord of the chart so you can keep jamming seamlessly.",
  },
};

let activeInfoBtn = null;
let infoPinned = false;
let infoHideTimer = null;

function positionInfoPopover(anchor) {
  const rect = anchor.getBoundingClientRect();
  const popRect = infoPopover.getBoundingClientRect();
  const margin = 12;
  let left = rect.left + rect.width / 2 - popRect.width / 2;
  left = Math.max(margin, Math.min(window.innerWidth - popRect.width - margin, left));

  let top = rect.bottom + 8;
  if (top + popRect.height + margin > window.innerHeight) {
    top = Math.max(margin, rect.top - popRect.height - 8);
  }
  infoPopover.style.left = `${Math.round(left)}px`;
  infoPopover.style.top = `${Math.round(top)}px`;
}

function showInfoPopover(btn, pinned = false) {
  const tip = INFO_TIPS[btn.dataset.info];
  if (!tip) return;
  if (infoHideTimer) {
    clearTimeout(infoHideTimer);
    infoHideTimer = null;
  }
  if (activeInfoBtn && activeInfoBtn !== btn) {
    activeInfoBtn.classList.remove("active");
  }
  activeInfoBtn = btn;
  infoPinned = pinned;
  btn.classList.add("active");
  infoPopoverTitle.textContent = tip.title;
  infoPopoverBody.innerHTML = tip.body;
  infoPopover.classList.remove("hidden");
  positionInfoPopover(btn);
}

function hideInfoPopover() {
  if (infoHideTimer) {
    clearTimeout(infoHideTimer);
    infoHideTimer = null;
  }
  if (activeInfoBtn) {
    activeInfoBtn.classList.remove("active");
    activeInfoBtn = null;
  }
  infoPinned = false;
  infoPopover.classList.add("hidden");
}

function scheduleInfoHide() {
  if (infoPinned) return;
  if (infoHideTimer) clearTimeout(infoHideTimer);
  infoHideTimer = setTimeout(() => {
    if (!infoPinned) hideInfoPopover();
  }, 150);
}

document.querySelectorAll(".info-btn").forEach((btn) => {
  btn.addEventListener("click", (e) => {
    e.preventDefault();
    e.stopPropagation();
    if (activeInfoBtn === btn && infoPinned) {
      hideInfoPopover();
    } else {
      showInfoPopover(btn, true);
    }
  });
  btn.addEventListener("pointerenter", (e) => {
    if (e.pointerType === "mouse" && !infoPinned) {
      showInfoPopover(btn, false);
    }
  });
  btn.addEventListener("pointerleave", (e) => {
    if (e.pointerType === "mouse") {
      scheduleInfoHide();
    }
  });
});

infoPopover.addEventListener("pointerenter", (e) => {
  if (e.pointerType === "mouse" && infoHideTimer) {
    clearTimeout(infoHideTimer);
    infoHideTimer = null;
  }
});
infoPopover.addEventListener("pointerleave", (e) => {
  if (e.pointerType === "mouse") scheduleInfoHide();
});
infoPopoverClose.addEventListener("click", (e) => {
  e.preventDefault();
  e.stopPropagation();
  hideInfoPopover();
});
document.addEventListener("click", (e) => {
  if (activeInfoBtn && !infoPopover.contains(e.target) && !e.target.closest(".info-btn")) {
    hideInfoPopover();
  }
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && activeInfoBtn) hideInfoPopover();
});
window.addEventListener("resize", () => {
  if (activeInfoBtn) positionInfoPopover(activeInfoBtn);
});
window.addEventListener(
  "scroll",
  () => {
    if (activeInfoBtn) positionInfoPopover(activeInfoBtn);
  },
  { passive: true }
);

updateTuningSummary();
syncJamPresetIndicator();
syncTpPresetIndicator();
initMidiAndAudioDevices();
