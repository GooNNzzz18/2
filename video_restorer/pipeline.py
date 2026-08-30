from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .config import RuntimeSettings
from .models import ProcessingOptions


@dataclass
class VideoInfo:
    width: int
    height: int
    fps: float
    duration: float
    frames: int


@dataclass
class Stage:
    name: str
    command: list[str]
    duration: float
    output: Path
    progress_kind: str = "ffmpeg"
    environment: dict[str, str] = field(default_factory=dict)


@dataclass
class RuntimePaths:
    ffmpeg: Path | None
    ffprobe: Path | None
    python: Path
    cuda_deps: Path | None
    color_repo: Path | None
    color_model: Path | None
    codeformer_repo: Path | None
    codeformer_model: Path | None
    processing_root: Path


def _existing(value: str) -> Path | None:
    path = Path(value).expanduser() if value else None
    return path if path and path.exists() else None


def _find_executable(name: str, configured: str) -> Path | None:
    explicit = _existing(configured)
    if explicit:
        return explicit
    found = shutil.which(name)
    if found:
        return Path(found)
    local = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    if local.exists():
        matches = list(local.glob(f"**/{name}.exe"))
        if matches:
            return matches[0]
    return None


def discover_runtime(config: RuntimeSettings) -> RuntimePaths:
    frozen = getattr(sys, "frozen", False)
    executable_root = Path(sys.executable).resolve().parent if frozen else Path(__file__).resolve().parents[1]
    bundle_root = Path(getattr(sys, "_MEIPASS", executable_root)).resolve() if frozen else executable_root
    external_pipeline = executable_root / "resources" / "pipeline"
    bundled_pipeline = bundle_root / "resources" / "pipeline"
    processing_root = (
        external_pipeline if external_pipeline.exists()
        else bundled_pipeline if bundled_pipeline.exists()
        else Path(__file__).resolve().parents[2]
    )
    external_runtime = executable_root / "runtime"
    bundled_runtime = bundle_root / "runtime"
    external_models = executable_root / "resources" / "models"
    bundled_models = bundle_root / "resources" / "models"
    temporary = Path(tempfile.gettempdir()) / "codex_video_colorization"
    return RuntimePaths(
        ffmpeg=_existing(config.ffmpeg) or _existing(str(external_runtime / "ffmpeg" / "ffmpeg.exe")) or _existing(str(bundled_runtime / "ffmpeg" / "ffmpeg.exe")) or _find_executable("ffmpeg", ""),
        ffprobe=_existing(config.ffprobe) or _existing(str(external_runtime / "ffmpeg" / "ffprobe.exe")) or _existing(str(bundled_runtime / "ffmpeg" / "ffprobe.exe")) or _find_executable("ffprobe", ""),
        python=_existing(config.python) or _existing(str(external_runtime / "python" / "python.exe")) or _existing(str(bundled_runtime / "python" / "python.exe")) or Path(sys.executable),
        cuda_deps=_existing(config.cuda_deps) or _existing(str(external_runtime / "cuda_deps")) or _existing(str(bundled_runtime / "cuda_deps")) or _existing(str(temporary / "cuda_deps")),
        color_repo=_existing(config.color_repo) or _existing(str(external_models / "colorization_gpu")) or _existing(str(bundled_models / "colorization_gpu")) or _existing(str(temporary / "colorization_gpu")),
        color_model=_existing(config.color_model) or _existing(str(external_models / "colorization_gpu" / "colorization_release_v2-9b330a0b.pth")) or _existing(str(bundled_models / "colorization_gpu" / "colorization_release_v2-9b330a0b.pth")) or _existing(
            str(temporary / "colorization_gpu" / "colorization_release_v2-9b330a0b.pth")
        ),
        codeformer_repo=_existing(config.codeformer_repo) or _existing(str(external_models / "CodeFormer")) or _existing(str(bundled_models / "CodeFormer")) or _existing(str(temporary / "CodeFormer")),
        codeformer_model=_existing(config.codeformer_model) or _existing(str(external_models / "CodeFormer" / "weights" / "CodeFormer" / "codeformer.pth")) or _existing(str(bundled_models / "CodeFormer" / "weights" / "CodeFormer" / "codeformer.pth")) or _existing(
            str(temporary / "CodeFormer" / "weights" / "CodeFormer" / "codeformer.pth")
        ),
        processing_root=processing_root,
    )


def diagnostics(paths: RuntimePaths) -> list[tuple[str, bool, str]]:
    values = [
        ("FFmpeg", paths.ffmpeg),
        ("FFprobe", paths.ffprobe),
        ("Python", paths.python),
        ("Модули CUDA", paths.cuda_deps),
        ("Модель цветизации", paths.color_model),
        ("CodeFormer", paths.codeformer_model),
        ("Скрипт цветизации", paths.processing_root / "gpu_colorize_video.py"),
        ("Скрипт восстановления лиц", paths.processing_root / "codeformer_video_gpu.py"),
    ]
    return [(name, bool(path and path.exists()), str(path or "не найдено")) for name, path in values]


def probe_video(path: Path, ffprobe: Path) -> VideoInfo:
    command = [
        str(ffprobe), "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height,r_frame_rate,nb_frames:format=duration",
        "-of", "json", str(path),
    ]
    completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", shell=False, check=True)
    payload = json.loads(completed.stdout)
    stream = payload["streams"][0]
    numerator, denominator = stream.get("r_frame_rate", "25/1").split("/")
    fps = float(numerator) / max(float(denominator), 1.0)
    duration = float(payload.get("format", {}).get("duration") or 0.0)
    frames = int(stream.get("nb_frames") or round(duration * fps))
    return VideoInfo(int(stream["width"]), int(stream["height"]), fps, duration, frames)


def _python_environment(paths: RuntimePaths) -> dict[str, str]:
    env = os.environ.copy()
    additions = [str(item) for item in (paths.cuda_deps, paths.codeformer_repo) if item]
    if additions:
        env["PYTHONPATH"] = os.pathsep.join(additions + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    env["PYTHONUNBUFFERED"] = "1"
    return env


class PipelineBuilder:
    def __init__(self, paths: RuntimePaths, options: ProcessingOptions,
                 input_file: Path, output_file: Path, work_dir: Path):
        self.paths = paths
        self.options = options
        self.input = input_file
        self.output = output_file
        self.work = work_dir

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not self.input.is_file():
            errors.append("Не найден исходный видеофайл.")
        if not self.paths.ffmpeg or not self.paths.ffprobe:
            errors.append("Не найден FFmpeg/FFprobe. Укажите путь в настройках среды.")
        if self.options.colorize and self.options.use_gpu:
            if not self.paths.color_repo or not self.paths.color_model or not self.paths.cuda_deps:
                errors.append("Не найден комплект GPU-цветизации или модули CUDA.")
        if self.options.restore_faces:
            if not self.options.use_gpu:
                errors.append("Восстановление лиц CodeFormer требует включить видеокарту.")
            if not self.paths.codeformer_repo or not self.paths.codeformer_model:
                errors.append("Не найдены CodeFormer и его модель.")
        suffix = self.output.suffix.lower().lstrip(".")
        if suffix and suffix != self.options.container:
            errors.append(f"Расширение готового файла .{suffix} не совпадает с выбранным контейнером {self.options.container.upper()}.")
        if self.options.codec == "prores" and self.options.container != "mov":
            errors.append("Для ProRes выберите контейнер MOV.")
        if self.options.codec == "ffv1" and self.options.container != "mkv":
            errors.append("Для FFV1 выберите контейнер MKV.")
        if self.options.audio_codec in {"flac", "pcm"} and self.options.container == "mp4":
            errors.append("Для звука FLAC/PCM выберите MKV или MOV вместо MP4.")
        return errors

    def _work_suffix(self) -> str:
        return ".mov" if self.options.codec == "prores" else ".mkv" if self.options.codec == "ffv1" else ".mp4"

    def _resolution_filters(self) -> list[str]:
        value = self.options.resolution
        if value == "source":
            return []
        if value in {"720p", "1080p", "1440p"}:
            height = {"720p": 720, "1080p": 1080, "1440p": 1440}[value]
            return [f"scale=-2:{height}:flags=lanczos"]
        width, height = ((2880, 2160) if value == "4k_43" else (3840, 2160))
        return [
            f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos",
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black",
        ]

    def _encoder_args(self) -> list[str]:
        o = self.options
        preset = {
            "fast": ("p3", "veryfast"),
            "balanced": ("p5", "medium"),
            "quality": ("p7", "slow"),
        }.get(o.encoder_preset, ("p5", "medium"))
        if o.codec == "prores":
            return ["-c:v", "prores_ks", "-profile:v", "3", "-pix_fmt", "yuv422p10le"]
        if o.codec == "ffv1":
            return ["-c:v", "ffv1", "-level", "3", "-coder", "1", "-context", "1", "-g", "1", "-pix_fmt", "yuv422p10le"]
        codec = "hevc" if o.codec == "h265" else "h264"
        if o.use_nvenc:
            result = ["-c:v", f"{codec}_nvenc", "-preset", preset[0]]
            if o.rate_control == "bitrate":
                bitrate = max(1.0, float(o.video_bitrate_mbps))
                result += ["-rc", "vbr", "-b:v", f"{bitrate:.1f}M", "-maxrate", f"{bitrate * 1.25:.1f}M", "-bufsize", f"{bitrate * 2:.1f}M"]
            else:
                result += ["-rc", "vbr", "-cq", str(o.quality), "-b:v", "0"]
        else:
            result = ["-c:v", f"libx{265 if codec == 'hevc' else 264}", "-preset", preset[1]]
            if o.rate_control == "bitrate":
                result += ["-b:v", f"{max(1.0, float(o.video_bitrate_mbps)):.1f}M"]
            else:
                result += ["-crf", str(o.quality)]
        return result + ["-pix_fmt", "yuv420p"]

    def _audio_args(self) -> list[str]:
        o = self.options
        if o.audio_codec == "pcm":
            return ["-c:a", "pcm_s16le", "-ar", str(o.audio_sample_rate)]
        if o.audio_codec == "flac":
            return ["-c:a", "flac", "-ar", str(o.audio_sample_rate)]
        return ["-c:a", "aac", "-b:a", f"{o.audio_bitrate_kbps}k", "-ar", str(o.audio_sample_rate)]

    def _mux_args(self) -> list[str]:
        result: list[str] = []
        if self.options.faststart and self.options.container in {"mp4", "mov"}:
            result += ["-movflags", "+faststart"]
        if not self.options.preserve_metadata:
            result += ["-map_metadata", "-1"]
        return result

    def build(self, info: VideoInfo) -> list[Stage]:
        assert self.paths.ffmpeg and self.paths.ffprobe
        self.work.mkdir(parents=True, exist_ok=True)
        stages: list[Stage] = []
        current = self.input
        pyenv = _python_environment(self.paths)

        if self.options.colorize:
            target = self.work / "01_colorized.mp4"
            if self.options.use_gpu:
                command = [
                    str(self.paths.python), str(self.paths.processing_root / "gpu_colorize_video.py"),
                    "--input", str(current), "--output", str(target),
                    "--repo", str(self.paths.color_repo), "--model", str(self.paths.color_model),
                    "--cuda-deps", str(self.paths.cuda_deps), "--ffmpeg", str(self.paths.ffmpeg),
                    "--batch", str(self.options.batch_size),
                    "--denoise", str(self.options.denoise_strength if self.options.remove_noise else 0.0),
                ]
            else:
                command = [
                    str(self.paths.python), str(self.paths.processing_root / "colorize_video.py"),
                    "--input", str(current), "--output", str(target),
                    "--model-dir", str(self.paths.processing_root / "models"),
                    "--ffmpeg", str(self.paths.ffmpeg), "--width", str(info.width),
                    "--height", str(info.height), "--fps", str(info.fps), "--frames", str(info.frames),
                ]
            stages.append(Stage("Цветизация и очистка", command, info.duration, target, "script", pyenv))
            current = target

        if self.options.restore_faces:
            target = self.work / "02_faces.mp4"
            upscale = 2 if self.options.upscale_4k and info.width <= 1920 else 1
            command = [
                str(self.paths.python), str(self.paths.processing_root / "codeformer_video_gpu.py"),
                "--input", str(current), "--output", str(target),
                "--repo", str(self.paths.codeformer_repo), "--model", str(self.paths.codeformer_model),
                "--ffmpeg", str(self.paths.ffmpeg), "--width", str(info.width), "--height", str(info.height),
                "--fps", str(info.fps), "--frames", str(info.frames),
                "--weight", str(self.options.face_fidelity), "--upscale", str(upscale),
                "--chunk", str(max(3, self.options.face_batch + 2)), "--face-batch", str(self.options.face_batch),
                "--detect-interval", str(self.options.detect_interval),
                "--restore-interval", str(self.options.restore_interval),
            ]
            if self.options.protect_gaze:
                command.append("--protect-gaze")
            stages.append(Stage("Лица, взгляд и детали одежды", command, info.duration, target, "script", pyenv))
            current = target

        # Финальный щадящий фильтр применяется ко всему кадру. Он убирает цифровую
        # шероховатость с открытой кожи и ткани, но сохраняет контуры через unsharp.
        filters: list[str] = []
        if self.options.remove_noise or self.options.restore_body_skin or self.options.restore_clothes:
            strength = max(0.5, self.options.denoise_strength * 8.0)
            filters.append(f"hqdn3d={strength:.2f}:{strength:.2f}:{strength / 2:.2f}:{strength / 2:.2f}")
        if self.options.remove_scratches:
            filters.append("median=radius=1")
        filters.append("unsharp=5:5:0.45:3:3:0.15")
        if self.options.upscale_4k and not self.options.restore_faces:
            filters.append("scale=3840:2160:force_original_aspect_ratio=decrease:flags=lanczos")
            filters.append("pad=3840:2160:(ow-iw)/2:(oh-ih)/2:black")

        target = self.work / ("03_picture" + self._work_suffix())
        filters.extend(self._resolution_filters())
        if self.options.output_fps != "source":
            filters.append(f"fps={float(self.options.output_fps):g}")
        encoder = self._encoder_args()
        command = [str(self.paths.ffmpeg), "-y", "-i", str(current), "-vf", ",".join(filters),
                   *encoder, "-an", *self._mux_args(), "-progress", "pipe:1", "-nostats", str(target)]
        stages.append(Stage("Финальная резкость, кожа и одежда", command, info.duration, target))
        current = target

        if self.options.correct_speed:
            speed_plan = self.paths.processing_root / "final_speed_video_only_filter.txt"
            if speed_plan.exists():
                target = self.work / ("04_speed" + self._work_suffix())
                command = [str(self.paths.ffmpeg), "-y", "-i", str(current),
                           "-filter_complex_script", str(speed_plan), "-map", "[vout]", *encoder,
                           "-an", "-progress", "pipe:1", "-nostats", str(target)]
                stages.append(Stage("Естественная скорость движения", command, info.duration * 1.03, target))
                current = target

        if self.options.add_music:
            target = self.output
            music = Path(self.options.music_file) if self.options.music_file else None
            if music and music.is_file():
                command = [str(self.paths.ffmpeg), "-y", "-i", str(current), "-stream_loop", "-1", "-i", str(music),
                           "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", *self._audio_args(),
                           "-shortest", *self._mux_args(), "-progress", "pipe:1", "-nostats", str(target)]
            else:
                generated = self.work / "graduation_music.wav"
                generate = [str(self.paths.python), str(self.paths.processing_root / "generate_music.py"),
                            "--duration", str(info.duration * 1.03), "--output", str(generated)]
                stages.append(Stage("Создание выпускной музыки", generate, info.duration, generated, "script", pyenv))
                command = [str(self.paths.ffmpeg), "-y", "-i", str(current), "-i", str(generated),
                           "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", *self._audio_args(),
                           "-shortest", *self._mux_args(), "-progress", "pipe:1", "-nostats", str(target)]
            stages.append(Stage("Добавление музыки", command, info.duration, target))
        else:
            command = [str(self.paths.ffmpeg), "-y", "-i", str(current), "-c", "copy", *self._mux_args(),
                       "-progress", "pipe:1", "-nostats", str(self.output)]
            stages.append(Stage("Сохранение результата", command, info.duration, self.output))
        return stages

