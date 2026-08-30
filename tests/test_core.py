from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from video_restorer.history import HistoryStore
from video_restorer.models import ProcessingOptions, apply_profile
from video_restorer.pipeline import PipelineBuilder, RuntimePaths, Stage
from video_restorer.runner import PipelineRunner


class ProfileTests(unittest.TestCase):
    def test_quality_profile_keeps_gaze_protection(self) -> None:
        options = apply_profile(ProcessingOptions(), "quality")
        self.assertTrue(options.protect_gaze)
        self.assertTrue(options.restore_body_skin)
        self.assertTrue(options.restore_clothes)
        self.assertTrue(options.upscale_4k)
        self.assertEqual(options.restore_interval, 1)

    def test_fast_profile_uses_larger_batch(self) -> None:
        fast = apply_profile(ProcessingOptions(), "fast")
        quality = apply_profile(ProcessingOptions(), "quality")
        self.assertGreater(fast.batch_size, quality.batch_size)

    def test_quality_profile_sets_export_quality(self) -> None:
        options = apply_profile(ProcessingOptions(), "quality")
        self.assertEqual(options.resolution, "4k_43")
        self.assertEqual(options.encoder_preset, "quality")
        self.assertEqual(options.audio_bitrate_kbps, 256)


class ExportTests(unittest.TestCase):
    def _builder(self, options: ProcessingOptions, output: str = "out.mp4") -> PipelineBuilder:
        paths = RuntimePaths(None, None, Path("python"), None, None, None, None, None, Path("pipeline"))
        return PipelineBuilder(paths, options, Path("input.mp4"), Path(output), Path("work"))

    def test_nvenc_quality_export(self) -> None:
        args = self._builder(ProcessingOptions(codec="h265", use_nvenc=True, rate_control="quality"))._encoder_args()
        self.assertIn("hevc_nvenc", args)
        self.assertIn("-cq", args)

    def test_bitrate_export(self) -> None:
        args = self._builder(ProcessingOptions(rate_control="bitrate", video_bitrate_mbps=32))._encoder_args()
        self.assertIn("32.0M", args)
        self.assertIn("-maxrate", args)

    def test_archive_codecs_use_compatible_work_files(self) -> None:
        self.assertEqual(self._builder(ProcessingOptions(codec="prores", container="mov"), "out.mov")._work_suffix(), ".mov")
        self.assertEqual(self._builder(ProcessingOptions(codec="ffv1", container="mkv"), "out.mkv")._work_suffix(), ".mkv")

    def test_audio_export_options(self) -> None:
        args = self._builder(ProcessingOptions(audio_codec="aac", audio_bitrate_kbps=320, audio_sample_rate=48000))._audio_args()
        self.assertIn("320k", args)
        self.assertIn("48000", args)


class HistoryTests(unittest.TestCase):
    def test_full_run_is_saved(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            store = HistoryStore(Path(folder) / "history.sqlite3")
            run_id = store.start("in.mp4", "out.mp4", "quality", {"upscale_4k": True})
            store.finish(run_id, "Ошибка", 12.5, "тестовая ошибка", "полный журнал")
            row = store.get(run_id)
            assert row
            self.assertEqual(row["status"], "Ошибка")
            self.assertEqual(row["error"], "тестовая ошибка")
            self.assertEqual(row["log"], "полный журнал")


class ProgressTests(unittest.TestCase):
    def setUp(self) -> None:
        self.runner = PipelineRunner([], lambda _event: None)
        self.stage = Stage("test", ["test"], 100.0, Path("out.mp4"))

    def test_gpu_frame_progress(self) -> None:
        result = self.runner._parse_progress("PROGRESS=50/100 RATE=2.0fps ETA=25.0s", self.stage)
        self.assertEqual(result, (0.5, 25.0))

    def test_codeformer_clock_progress(self) -> None:
        result = self.runner._parse_progress(
            "PROGRESS= 25.0% FRAMES=25/100 RATE=1.0fps REMAINING=00:01:15", self.stage
        )
        self.assertEqual(result, (0.25, 75))

    def test_ffmpeg_progress(self) -> None:
        result = self.runner._parse_progress("out_time_us=50000000", self.stage)
        self.assertEqual(result, (0.5, 50.0))


if __name__ == "__main__":
    unittest.main()

