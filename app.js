import { WebAudioAnalyzer } from "./analyzer.js";
import { WebAccompanist, WebOutput, midiToNoteName } from "./accompanist.js";

const toggleBtn = document.getElementById("toggleBtn");
const audioSelect = document.getElementById("audioSelect");
const midiSelect = document.getElementById("midiSelect");
const styleSelect = document.getElementById("styleSelect");
const voiceSelect = document.getElementById("voiceSelect");
const chordDisplay = document.getElementById("chordDisplay");
const strumBadge = document.getElementById("strumBadge");
const confText = document.getElementById("confText");
const confBar = document.getElementById("confBar");
const bpmDisplay = document.getElementById("bpmDisplay");
const levelBar = document.getElementById("levelBar");
const notesDisplay = document.getElementById("notesDisplay");
const statusText = document.getElementById("statusText");
const pianoKeyboard = document.getElementById("pianoKeyboard");

const BLACK_PCS = new Set([1, 3, 6, 8, 10]);
const keyElements = new Map();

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

buildKeyboard();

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

  if (navigator.mediaDevices && navigator.mediaDevices.enumerateDevices) {
    const devs = await navigator.mediaDevices.enumerateDevices();
    const inputs = devs.filter((d) => d.kind === "audioinput");
    for (const dev of inputs) {
      const opt = document.createElement("option");
      opt.value = dev.deviceId;
      opt.textContent = dev.label || `Microphone (${dev.deviceId.slice(0, 6)})`;
      audioSelect.appendChild(opt);
    }
  }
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
  const constraints = {
    audio: audioSelect.value ? { deviceId: { exact: audioSelect.value } } : true,
  };
  mediaStream = await navigator.mediaDevices.getUserMedia(constraints);
  audioCtx = new AudioContext();
  output.audioCtx = audioCtx;
  applyMidiSelection();

  const source = audioCtx.createMediaStreamSource(mediaStream);
  analyserNode = audioCtx.createAnalyser();
  analyserNode.fftSize = 8192;
  analyserNode.smoothingTimeConstant = 0;
  source.connect(analyserNode);

  analyzer = new WebAudioAnalyzer(audioCtx.sampleRate, analyserNode.fftSize);
  accompanist = new WebAccompanist(styleSelect.value);

  const timeBuf = new Float32Array(analyserNode.fftSize);
  const freqBuf = new Uint8Array(analyserNode.frequencyBinCount);

  running = true;
  toggleBtn.textContent = "Stop Listening";
  toggleBtn.classList.add("active");
  statusText.textContent = "Listening live... strum a chord on your guitar!";

  const tick = () => {
    if (!running) return;
    analyserNode.getFloatTimeDomainData(timeBuf);
    analyserNode.getByteFrequencyData(freqBuf);

    const nowSec = performance.now() / 1000;
    const det = analyzer.processFrame(timeBuf, freqBuf, nowSec);
    accompanist.update(det, output, nowSec);

    chordDisplay.textContent = det.chordName || "---";
    strumBadge.classList.toggle("hidden", !det.strumDetected);
    const confPct = Math.round(det.confidence * 100);
    confText.textContent = `${confPct}%`;
    confBar.style.width = `${confPct}%`;
    bpmDisplay.textContent = det.bpm ? `${det.bpm.toFixed(1)} BPM` : "--- BPM";
    levelBar.style.width = `${Math.min(100, Math.round((det.rms / 0.2) * 100))}%`;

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

initMidiAndAudioDevices();
