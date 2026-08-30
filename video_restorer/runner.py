from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from .pipeline import Stage


EventCallback = Callable[[dict[str, object]], None]


class PipelineRunner:
    SCRIPT_FRACTION = re.compile(r"PROGRESS=\s*(?:(?P<pct>[\d.]+)%|(?P<done>\d+)/(?P<total>\d+))")
    SCRIPT_ETA = re.compile(r"(?:ETA=(?P<seconds>[\d.]+)s|REMAINING=(?P<clock>\d\d:\d\d:\d\d))")

    def __init__(self, stages: list[Stage], callback: EventCallback):
        self.stages = stages
        self.callback = callback
        self._stop = threading.Event()
        self._process: subprocess.Popen[str] | None = None
        self.log_lines: list[str] = []

    def stop(self) -> None:
        self._stop.set()
        process = self._process
        if process and process.poll() is None:
            process.terminate()

    def run(self) -> None:
        started = time.monotonic()
        try:
            for index, stage in enumerate(self.stages):
                if self._stop.is_set():
                    raise InterruptedError("Остановлено пользователем")
                self._run_stage(index, stage, started)
            self.callback({"type": "finished", "elapsed": time.monotonic() - started,
                           "log": "\n".join(self.log_lines)})
        except InterruptedError as error:
            self.callback({"type": "cancelled", "error": str(error),
                           "elapsed": time.monotonic() - started, "log": "\n".join(self.log_lines)})
        except Exception as error:
            self.callback({"type": "failed", "error": str(error),
                           "elapsed": time.monotonic() - started, "log": "\n".join(self.log_lines)})
        finally:
            self._process = None

    def _run_stage(self, index: int, stage: Stage, global_started: float) -> None:
        self.callback({"type": "stage", "index": index, "count": len(self.stages), "name": stage.name})
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        self._process = subprocess.Popen(
            stage.command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            shell=False,
            env=stage.environment or None,
            creationflags=creationflags,
        )
        assert self._process.stdout
        fraction = 0.0
        eta = 0.0
        for raw in self._process.stdout:
            line = raw.rstrip()
            self.log_lines.append(f"[{stage.name}] {line}")
            if len(self.log_lines) > 20000:
                self.log_lines = self.log_lines[-20000:]
            parsed = self._parse_progress(line, stage)
            if parsed:
                fraction, eta = parsed
                overall = (index + fraction) / max(1, len(self.stages))
                elapsed = time.monotonic() - global_started
                overall_eta = (elapsed / overall - elapsed) if overall > 0.002 else eta
                self.callback({"type": "progress", "fraction": overall,
                               "stage_fraction": fraction, "eta": max(0.0, overall_eta),
                               "line": line})
            elif line:
                self.callback({"type": "log", "line": line})
            if self._stop.is_set() and self._process.poll() is None:
                self._process.terminate()
        code = self._process.wait()
        if self._stop.is_set():
            raise InterruptedError("Остановлено пользователем")
        if code != 0:
            tail = "\n".join(self.log_lines[-20:])
            raise RuntimeError(f"Этап «{stage.name}» завершился с кодом {code}.\n{tail}")
        self.callback({"type": "progress", "fraction": (index + 1) / len(self.stages),
                       "stage_fraction": 1.0, "eta": 0.0, "line": "Этап завершён"})

    def _parse_progress(self, line: str, stage: Stage) -> tuple[float, float] | None:
        match = self.SCRIPT_FRACTION.search(line)
        if match:
            if match.group("pct"):
                fraction = float(match.group("pct")) / 100.0
            else:
                fraction = int(match.group("done")) / max(1, int(match.group("total")))
            eta_match = self.SCRIPT_ETA.search(line)
            eta = 0.0
            if eta_match:
                if eta_match.group("seconds"):
                    eta = float(eta_match.group("seconds"))
                elif eta_match.group("clock"):
                    hours, minutes, seconds = map(int, eta_match.group("clock").split(":"))
                    eta = hours * 3600 + minutes * 60 + seconds
            return min(1.0, fraction), eta
        if line.startswith(("out_time_ms=", "out_time_us=")):
            value = float(line.split("=", 1)[1]) / 1_000_000.0
            return min(0.999, value / max(stage.duration, 0.001)), max(0.0, stage.duration - value)
        if line.startswith("out_time="):
            try:
                hours, minutes, seconds = line.split("=", 1)[1].split(":")
                value = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
                return min(0.999, value / max(stage.duration, 0.001)), max(0.0, stage.duration - value)
            except ValueError:
                return None
        if line == "progress=end":
            return 1.0, 0.0
        return None

