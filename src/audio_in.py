"""Audio input module for SixthSense (live mic/interface and offline .wav)."""

from __future__ import annotations

import queue
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import numpy as np
import sounddevice as sd
from scipy.io import wavfile
from scipy.signal import resample_poly


@dataclass(frozen=True)
class AudioDeviceInfo:
    """Metadata for an available audio input device."""

    index: int
    name: str
    channels: int
    default_samplerate: float


def list_audio_inputs() -> list[AudioDeviceInfo]:
    """Return all available audio input devices."""
    devices = sd.query_devices()
    inputs: list[AudioDeviceInfo] = []
    for idx, dev in enumerate(devices):
        if dev["max_input_channels"] > 0:
            inputs.append(
                AudioDeviceInfo(
                    index=idx,
                    name=str(dev["name"]),
                    channels=int(dev["max_input_channels"]),
                    default_samplerate=float(dev["default_samplerate"]),
                )
            )
    return inputs


class LiveAudioStream:
    """Streams mono float32 audio chunks from a microphone or audio interface."""

    def __init__(
        self,
        device: int | str | None = None,
        sample_rate: int = 44100,
        block_size: int = 2048,
    ) -> None:
        self.device = device
        self.sample_rate = sample_rate
        self.block_size = block_size
        self._queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=32)
        self._stream: sd.InputStream | None = None

        if device is None:
            default_idx = sd.default.device[0]
            dev_info = sd.query_devices(default_idx)
            self.device_name = str(dev_info["name"])
        else:
            dev_info = sd.query_devices(device)
            self.device_name = str(dev_info["name"])

    def _callback(self, indata: np.ndarray, frames: int, time_info, status) -> None:
        mono = indata[:, 0].copy()
        try:
            self._queue.put_nowait(mono)
        except queue.Full:
            # Drop oldest frame if consumer falls behind so latency stays low.
            try:
                self._queue.get_nowait()
                self._queue.put_nowait(mono)
            except queue.Empty:
                pass

    def __enter__(self) -> LiveAudioStream:
        self._stream = sd.InputStream(
            device=self.device,
            channels=1,
            samplerate=self.sample_rate,
            blocksize=self.block_size,
            dtype="float32",
            callback=self._callback,
        )
        self._stream.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def read_chunk(self, timeout: float = 0.5) -> np.ndarray | None:
        """Read the next mono audio chunk, or None on timeout."""
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def close(self) -> None:
        """Stop and close the audio input stream."""
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None


class WavAudioStream:
    """Streams mono float32 chunks from a .wav file for offline testing."""

    def __init__(
        self,
        wav_path: str | Path,
        sample_rate: int = 44100,
        block_size: int = 2048,
        realtime: bool = True,
    ) -> None:
        self.wav_path = Path(wav_path)
        self.sample_rate = sample_rate
        self.block_size = block_size
        self.realtime = realtime
        self.device_name = f"WAV: {self.wav_path.name}"

        sr, data = wavfile.read(self.wav_path)
        audio = self._to_mono_float32(data)
        if sr != sample_rate:
            gcd = int(np.gcd(sr, sample_rate))
            audio = resample_poly(audio, sample_rate // gcd, sr // gcd).astype(np.float32)

        self._audio = audio
        self._pos = 0

    @staticmethod
    def _to_mono_float32(data: np.ndarray) -> np.ndarray:
        """Normalize integer or float PCM samples to mono float32 in [-1.0, 1.0]."""
        if data.ndim > 1:
            data = data.mean(axis=1)
        if np.issubdtype(data.dtype, np.integer):
            max_val = float(np.iinfo(data.dtype).max)
            return (data.astype(np.float32) / max_val)
        return data.astype(np.float32)

    def __enter__(self) -> WavAudioStream:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def chunks(self) -> Iterator[np.ndarray]:
        """Yield consecutive chunks until the end of the file."""
        chunk_duration = self.block_size / self.sample_rate
        while self._pos < len(self._audio):
            end = self._pos + self.block_size
            chunk = self._audio[self._pos : end]
            if len(chunk) < self.block_size:
                chunk = np.pad(chunk, (0, self.block_size - len(chunk)))
            self._pos = end
            yield chunk
            if self.realtime:
                time.sleep(chunk_duration)

    def close(self) -> None:
        """No-op for symmetry with LiveAudioStream."""
        return
