import { NOTE_NAMES, WebAudioAnalyzer } from "./analyzer.js";
import { WebAccompanist, WebOutput, midiToNoteName } from "./accompanist.js";

const toggleBtn = document.getElementById("toggleBtn");
const audioSelect = document.getElementById("audioSelect");
const midiSelect = document.getElementById("midiSelect");
const styleSelect = document.getElementById("styleSelect");
const voiceSelect = document.getElementById("voiceSelect");
const gateSlider = document.getElementById("gateSlider");
const gateVal = document.getElementById("gateVal");
const trackingModeSelect = document.getElementById("trackingModeSelect");
const chordSetSelect = document.getElementById("chordSetSelect");
const feedbackGuardToggle = document.getElementById("feedbackGuardToggle");
const feedbackGuardLabel = document.getElementById("feedbackGuardLabel");
const chordDisplay = document.getElementById("chordDisplay");
const strumBadge = document.getElementById("strumBadge");
const confText = document.getElementById("confText");
const confBar = document.getElementById("confBar");
const bpmDisplay = document.getElementById("bpmDisplay");
const levelBar = document.getElementById("levelBar");
const notesDisplay = document.getElementById("notesDisplay");
const statusText = document.getElementById("statusText");
const pianoKeyboard = document.getElementById("pianoKeyboard");
const chromaGrid = document.getElementById("chromaGrid");

const BLACK_PCS = new Set([1, 3, 6, 8, 10]);
const keyElements = new Map();
const chromaBars = [];

function buildKeyboard() {
  for (let midi = 43; midi <= 76; midi++) {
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

let midiAccess = null;
let audioCtx = null;
let mediaStream = null;
let analyserNode = null;
let analyzer = null;
let accompanist = new WebAccompanist(styleSelect.value);
let output = new WebOutput(null);
let rafId = null;
let running = false;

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
    statusText.textContent = "Web MIDI not supported in this browser (use Chrome/Edge for CT-S100). Browser Synth is ready.";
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
  if (!midiAccess || midiSelect.value === "synth") {
    output.setMidiPort(null);
    return;
  }
  const port = midiAccess.outputs.get(midiSelect.value) || null;
  output.setMidiPort(port);
  output.setVoice(Number(voiceSelect.value));
}

function updateKeyboardVisuals(activeNotes) {
  for (const [midi, el] of keyElements.entries()) {
    el.classList.toggle("active", activeNotes.has(midi));
  }
}

async function start() {
  // Disable voice processing (crucial on Android/Pixel so guitar isn't filtered out or delayed!).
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
  output.audioCtx = audioCtx;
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
  analyzer.trackingMode = trackingModeSelect.value;
  accompanist = new WebAccompanist(styleSelect.value);
  accompanist.feedbackGuard = feedbackGuardToggle.checked;

  const timeBuf = new Float32Array(analyserNode.fftSize);
  const freqDbBuf = new Float32Array(analyserNode.frequencyBinCount);

  running = true;
  toggleBtn.textContent = "Stop Listening";
  toggleBtn.classList.add("active");
  statusText.textContent = `Listening (${audioCtx.sampleRate} Hz, raw mic)... strum a chord!`;

  const tick = () => {
    if (!running) return;
    analyserNode.getFloatTimeDomainData(timeBuf);
    analyserNode.getFloatFrequencyData(freqDbBuf);

    const nowSec = performance.now() / 1000;
    const det = analyzer.processFrame(
      timeBuf,
      freqDbBuf,
      nowSec,
      output.activeNotes,
      accompanist.lastTriggerTime
    );
    accompanist.update(det, output, nowSec);

    chordDisplay.textContent = det.chordName || "---";
    strumBadge.classList.toggle("hidden", !det.strumDetected);
    const confPct = Math.round(det.confidence * 100);
    confText.textContent = `${confPct}%`;
    confBar.style.width = `${confPct}%`;
    bpmDisplay.textContent = det.bpm ? `${det.bpm.toFixed(1)} BPM` : "--- BPM";
    levelBar.style.width = `${Math.min(100, Math.round((det.rms / 0.12) * 100))}%`;

    for (let i = 0; i < 12; i++) {
      chromaBars[i].style.height = `${Math.round(det.chroma[i] * 100)}%`;
    }

    const active = output.activeNotes;
    notesDisplay.textContent = active.size
      ? [...active].sort((a, b) => a - b).map(midiToNoteName).join(", ")
      : "(silent)";
    updateKeyboardVisuals(active);

    rafId = requestAnimationFrame(tick);
  };
  rafId = requestAnimationFrame(tick);
}

function stop() {
  running = false;
  if (rafId) cancelAnimationFrame(rafId);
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
    output.audioCtx = null;
  }
  toggleBtn.textContent = "Start Listening";
  toggleBtn.classList.remove("active");
  chordDisplay.textContent = "---";
  notesDisplay.textContent = "(silent)";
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

midiSelect.addEventListener("change", applyMidiSelection);
styleSelect.addEventListener("change", () => {
  accompanist.style = styleSelect.value;
});
voiceSelect.addEventListener("change", () => {
  output.setVoice(Number(voiceSelect.value));
});
gateSlider.addEventListener("input", () => {
  gateVal.textContent = Number(gateSlider.value).toFixed(3);
  if (analyzer) analyzer.noiseFloor = Number(gateSlider.value);
});
chordSetSelect.addEventListener("change", () => {
  if (analyzer) analyzer.includeSevenths = chordSetSelect.value === "extended";
});
trackingModeSelect.addEventListener("change", () => {
  if (analyzer) analyzer.trackingMode = trackingModeSelect.value;
});
feedbackGuardToggle.addEventListener("change", () => {
  const on = feedbackGuardToggle.checked;
  feedbackGuardLabel.textContent = on ? "On (recommended for speakers)" : "Off (use with headphones / interface)";
  if (analyzer) analyzer.feedbackGuard = on;
  accompanist.feedbackGuard = on;
});

initMidiAndAudioDevices();
