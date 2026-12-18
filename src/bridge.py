"""Localhost JSON bridge (127.0.0.1) and guitar-capture session for SixthSense AI Studio / MCP."""

from __future__ import annotations

from collections import Counter
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time
from typing import Any, Callable

from src.analyzer import ChordDetection
from src.midi_out import midi_to_note_name

DEFAULT_BRIDGE_HOST = "127.0.0.1"
DEFAULT_BRIDGE_PORT = 8765


class GuitarListenSession:
    """Captures a timed window of live guitar detections into a structured musical summary."""

    def __init__(self, duration_sec: float, start_time: float | None = None) -> None:
        self.duration_sec = max(1.0, min(30.0, float(duration_sec)))
        self.start_time = time.monotonic() if start_time is None else start_time
        self.done_event = threading.Event()
        self._lock = threading.Lock()

        self._chord_events: list[dict[str, Any]] = []
        self._last_chord: str | None = None
        self._last_chord_start: float = 0.0
        self._riff_notes: list[dict[str, Any]] = []
        self._last_midi: int | None = None
        self._last_midi_t: float = -10.0
        self._bpms: list[float] = []
        self._rms_vals: list[float] = []
        self._result: dict[str, Any] | None = None

    def remaining_sec(self, now: float | None = None) -> float:
        t = time.monotonic() if now is None else now
        return max(0.0, self.duration_sec - (t - self.start_time))

    def record(self, det: ChordDetection, now: float) -> bool:
        """Record one analyzed audio frame. Returns True once the capture window completes."""
        with self._lock:
            if self.done_event.is_set():
                return True
            elapsed = max(0.0, now - self.start_time)
            if det.rms > 0.002:
                self._rms_vals.append(float(det.rms))
            if det.bpm:
                self._bpms.append(float(det.bpm))

            if det.chord_name and det.chord_name != self._last_chord:
                if self._last_chord is not None and self._chord_events:
                    self._chord_events[-1]["duration_sec"] = round(
                        max(0.05, elapsed - self._last_chord_start), 2
                    )
                self._chord_events.append(
                    {
                        "chord": det.chord_name,
                        "at_sec": round(elapsed, 2),
                        "duration_sec": 0.0,
                        "confidence": round(float(det.confidence), 2),
                    }
                )
                self._last_chord = det.chord_name
                self._last_chord_start = elapsed

            if det.detected_midi is not None:
                is_new_pitch = det.detected_midi != self._last_midi
                is_rearticulated = det.strum_detected and (elapsed - self._last_midi_t) >= 0.18
                if is_new_pitch or is_rearticulated:
                    self._riff_notes.append(
                        {
                            "note": midi_to_note_name(det.detected_midi),
                            "midi": int(det.detected_midi),
                            "at_sec": round(elapsed, 2),
                        }
                    )
                    self._last_midi = det.detected_midi
                    self._last_midi_t = elapsed

            if elapsed >= self.duration_sec:
                self._finalize_locked(elapsed)
                return True
            return False

    def finish_now(self, now: float | None = None) -> dict[str, Any]:
        with self._lock:
            if not self.done_event.is_set():
                t = time.monotonic() if now is None else now
                self._finalize_locked(max(0.0, t - self.start_time))
            assert self._result is not None
            return dict(self._result)

    def _finalize_locked(self, total_elapsed: float) -> None:
        if self._last_chord is not None and self._chord_events:
            self._chord_events[-1]["duration_sec"] = round(
                max(0.05, total_elapsed - self._last_chord_start), 2
            )

        # Filter out ultra-brief <0.18s transitional blips if longer chords exist.
        meaningful = [c for c in self._chord_events if c["duration_sec"] >= 0.18]
        chords_out = meaningful if meaningful else list(self._chord_events)
        progression = " -> ".join(c["chord"] for c in chords_out) if chords_out else ""

        est_bpm = round(sorted(self._bpms)[len(self._bpms) // 2], 1) if self._bpms else None
        avg_rms = round(sum(self._rms_vals) / len(self._rms_vals), 4) if self._rms_vals else 0.0
        peak_rms = round(max(self._rms_vals), 4) if self._rms_vals else 0.0
        energy = "silent" if peak_rms < 0.004 else ("soft" if avg_rms < 0.032 else ("loud" if avg_rms >= 0.075 else "medium"))

        key_hint: str | None = None
        if chords_out:
            counts = Counter(c["chord"] for c in chords_out)
            key_hint = chords_out[0]["chord"] if counts[chords_out[0]["chord"]] >= 1 else counts.most_common(1)[0][0]
        elif self._riff_notes:
            key_hint = self._riff_notes[0]["note"]

        self._result = {
            "duration_sec": round(total_elapsed, 2),
            "chords": chords_out,
            "chord_progression": progression,
            "riff_notes": self._riff_notes[:64],
            "estimated_bpm": est_bpm,
            "key_hint": key_hint,
            "avg_rms": avg_rms,
            "peak_rms": peak_rms,
            "energy_level": energy,
        }
        self.done_event.set()

    def wait_result(self, timeout: float | None = None) -> dict[str, Any]:
        wait_t = (self.duration_sec + 3.0) if timeout is None else timeout
        self.done_event.wait(timeout=wait_t)
        return self.finish_now()


class LocalBridgeServer:
    """Lightweight localhost-only HTTP+JSON bridge connecting MCP clients to a running SixthSense UI."""

    def __init__(
        self,
        dispatcher: Callable[[str, dict[str, Any]], dict[str, Any]],
        host: str = DEFAULT_BRIDGE_HOST,
        port: int = DEFAULT_BRIDGE_PORT,
    ) -> None:
        self.host = host
        self.port = int(port)
        self._dispatcher = dispatcher
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.error: str | None = None

    @property
    def is_running(self) -> bool:
        return self._server is not None

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def start(self) -> bool:
        """Start the localhost HTTP server on a background daemon thread."""
        if self._server is not None:
            return True

        dispatcher = self._dispatcher

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return  # Keep terminal dashboard spotless

            def _send_json(self, code: int, payload: dict[str, Any]) -> None:
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:  # noqa: N802
                path = self.path.split("?", 1)[0].strip("/")
                if path == "health":
                    self._send_json(HTTPStatus.OK, {"ok": True, "service": "sixthsense-bridge"})
                    return
                if path == "status":
                    try:
                        res = dispatcher("status", {})
                        self._send_json(HTTPStatus.OK, {"ok": True, "data": res})
                    except Exception as exc:
                        self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})
                    return
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": f"Unknown endpoint '/{path}'"})

            def do_POST(self) -> None:  # noqa: N802
                path = self.path.split("?", 1)[0].strip("/")
                length = int(self.headers.get("Content-Length", "0") or "0")
                raw = self.rfile.read(length) if length > 0 else b"{}"
                try:
                    body = json.loads(raw.decode("utf-8")) if raw else {}
                    if not isinstance(body, dict):
                        raise ValueError("JSON body must be an object.")
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"Invalid JSON: {exc}"})
                    return

                try:
                    res = dispatcher(path, body)
                    self._send_json(HTTPStatus.OK, {"ok": True, "data": res})
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})

        try:
            srv = ThreadingHTTPServer((self.host, self.port), _Handler)
            srv.daemon_threads = True
            self.port = srv.server_address[1]
            self._server = srv
            self._thread = threading.Thread(
                target=srv.serve_forever,
                kwargs={"poll_interval": 0.2},
                name="sixthsense-mcp-bridge",
                daemon=True,
            )
            self._thread.start()
            self.error = None
            return True
        except OSError as exc:
            self.error = str(exc)
            self._server = None
            return False

    def stop(self) -> None:
        srv = self._server
        self._server = None
        if srv is not None:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=0.5)
        self._thread = None
