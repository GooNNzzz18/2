from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from typing import Any


@dataclass
class ProcessingOptions:
    profile: str = "balanced"
    use_gpu: bool = True
    use_cpu: bool = True
    use_nvenc: bool = True
    colorize: bool = True
    restore_faces: bool = True
    face_fidelity: float = 0.90
    protect_gaze: bool = True
    restore_body_skin: bool = True
    restore_clothes: bool = True
    remove_noise: bool = True
    remove_scratches: bool = True
    upscale_4k: bool = True
    correct_speed: bool = True
    add_music: bool = True
    music_file: str = ""
    batch_size: int = 10
    face_batch: int = 4
    detect_interval: int = 2
    restore_interval: int = 1
    denoise_strength: float = 0.18
    codec: str = "h264"
    container: str = "mp4"
    resolution: str = "4k_43"
    output_fps: str = "source"
    rate_control: str = "quality"
    video_bitrate_mbps: float = 24.0
    encoder_preset: str = "balanced"
    audio_codec: str = "aac"
    audio_bitrate_kbps: int = 192
    audio_sample_rate: int = 48000
    faststart: bool = True
    preserve_metadata: bool = True
    quality: int = 18
    keep_intermediate: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ProcessingOptions":
        allowed = {item.name for item in fields(cls)}
        return cls(**{key: value for key, value in data.items() if key in allowed})


PROFILES: dict[str, dict[str, Any]] = {
    "fast": {
        "batch_size": 16,
        "face_batch": 6,
        "detect_interval": 4,
        "restore_interval": 3,
        "denoise_strength": 0.10,
        "remove_scratches": False,
        "restore_body_skin": False,
        "upscale_4k": False,
        "resolution": "1080p",
        "output_fps": "source",
        "encoder_preset": "fast",
        "video_bitrate_mbps": 12.0,
        "quality": 22,
    },
    "balanced": {
        "batch_size": 10,
        "face_batch": 4,
        "detect_interval": 2,
        "restore_interval": 1,
        "denoise_strength": 0.18,
        "remove_scratches": True,
        "restore_body_skin": True,
        "upscale_4k": True,
        "resolution": "4k_43",
        "encoder_preset": "balanced",
        "video_bitrate_mbps": 24.0,
        "quality": 19,
    },
    "quality": {
        "batch_size": 6,
        "face_batch": 3,
        "detect_interval": 1,
        "restore_interval": 1,
        "denoise_strength": 0.26,
        "remove_scratches": True,
        "restore_body_skin": True,
        "restore_clothes": True,
        "face_fidelity": 0.90,
        "protect_gaze": True,
        "upscale_4k": True,
        "resolution": "4k_43",
        "encoder_preset": "quality",
        "video_bitrate_mbps": 40.0,
        "audio_bitrate_kbps": 256,
        "quality": 16,
    },
}


def apply_profile(options: ProcessingOptions, profile: str) -> ProcessingOptions:
    result = ProcessingOptions.from_dict(options.to_dict())
    result.profile = profile
    for key, value in PROFILES[profile].items():
        setattr(result, key, value)
    return result

