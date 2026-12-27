"""Exercise acceptance gates in isolated runs. Only the media tools are simulated."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from paperpipe import receipts
from paperpipe.adapters import QaAdapter, RenderAdapter, RuntimeCtx, _ensure_bgm
from paperpipe.config import DEFAULTS
from paperpipe.runner import fingerprint
from paperpipe.state import RunState
from paperpipe.util import atomic_write_json, atomic_write_text, env_summary


class RunTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(__file__).resolve().parents[2]
        self.run_dir = Path(temp.name)
        cfg = dict(DEFAULTS)
        rs = RunState.create(temp.name, "test", "1706.03762", "video", cfg)
        self.ctx = RuntimeCtx(str(self.root), temp.name, cfg, rs)
        self.final = self.run_dir / "5-video-final/final.mp4"
        self.final.parent.mkdir()
        self.final.write_bytes(b"ftyp...moov...mdat")


class QaAcceptanceTests(RunTest):
    def setUp(self):
        super().setUp()
        self.audit = str(self.final.with_name("layout_audit.json"))
        self.report = self.final.with_name("qa_report.json")
        atomic_write_json(self.audit, {"layout": {"ok": True, "findings": []}})
        self.filters = {}
        self.enterContext(patch("paperpipe.adapters.env_summary",
                                return_value={"ffmpeg": "ffmpeg", "ffprobe": "ffprobe"}))
        self.enterContext(patch("paperpipe.adapters.subprocess.run", side_effect=self.media_tool))

    def media_tool(self, cmd, **kwargs):
        if cmd[0] == "ffprobe":
            info = {"format": {"duration": "12", "bit_rate": "1500000"}, "streams": [
                {"codec_type": "video", "codec_name": "h264", "pix_fmt": "yuv420p",
                 "width": 1920, "height": 1080, "avg_frame_rate": "30/1", "nb_frames": "360"},
                {"codec_type": "audio", "codec_name": "aac", "sample_rate": "48000"}]}
            return subprocess.CompletedProcess(cmd, 0, json.dumps(info), "")
        if "-af" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "", '{"input_i":"-16", "input_tp":"-1.5"}')
        self.assertIn("-vf", cmd)
        filters = cmd[cmd.index("-vf")+1]
        selected = [v for k, v in self.filters.items() if k in filters]
        return subprocess.CompletedProcess(cmd, max((code for code, _ in selected), default=0),
                                           "", "\n".join(log for _, log in selected))

    def content_review(self, status="passed"):
        path = "5-video-final/content_mapping_review.md"
        atomic_write_text(self.ctx.out(path), "75/80, axis checked")
        receipts.write_skill_receipt(self.ctx, "qa", "content-mapping-review",
                                     "charts_rendered", [path], status=status)

    def test_technical_report_available_before_content_review(self):
        self.assertEqual(QaAdapter().run(self.ctx).status, "waiting_for_agent")
        self.assertTrue(self.report.exists())
        self.assertEqual(json.loads(self.report.read_text(encoding="utf-8"))["issues"], [])
        self.assertTrue(receipts.skill_receipts(self.ctx, "qa", "video-qa-frameproof"))

    def test_failed_content_review_cannot_pass(self):
        self.content_review("failed")
        self.assertEqual(QaAdapter().run(self.ctx).status, "failed")

    def test_bad_layout_fails_even_while_content_review_missing(self):
        for layout in ({"ok": False, "findings": []}, {"errorCount": 1, "findings": []},
                       {"findings": [{"severity": "error", "message": "content_overlap"}]}):
            with self.subTest(layout=layout):
                atomic_write_json(self.audit, {"layout": layout})
                self.assertEqual(QaAdapter().run(self.ctx).status, "failed")
                self.assertTrue(json.loads(self.report.read_text(encoding="utf-8"))["issues"])

    def test_empty_skipped_or_unreadable_layout_is_not_an_audit(self):
        self.content_review()
        for data in ("{}", '{"layout": {}}', '{"layout":{"findings":[{}]}}', "{",
                     '{"browserSkipped":true,"layout":{"ok":true,"errorCount":0,"findings":[]}}'):
            with self.subTest(data=data):
                atomic_write_text(self.audit, data)
                self.assertEqual(QaAdapter().run(self.ctx).status, "waiting_for_agent")

    def test_new_hyperframes_audit_invalidates_cache(self):
        Path(self.audit).unlink()
        self.ctx.cfg["render"] = {"cwd": "4-video/hf"}
        folder = self.run_dir / "4-video/hf/.hyperframes/artifacts/checks"
        before = fingerprint(self.ctx, "qa")
        atomic_write_json(str(folder / "report.json"), {"layout": {"findings": []}})
        self.assertNotEqual(before, fingerprint(self.ctx, "qa"))

    def test_detector_failure_is_not_a_clean_frame_scan(self):
        self.content_review()
        for detector in ("blackdetect", "freezedetect"):
            with self.subTest(detector=detector):
                self.filters = {detector: (1, "Error while decoding stream")}
                self.assertEqual(QaAdapter().run(self.ctx).status, "failed")

    def test_freeze_at_end_of_stream_is_counted(self):
        self.content_review()
        self.filters = {"freezedetect": (0, "lavfi.freezedetect.freeze_start: 2")}
        self.assertEqual(QaAdapter().run(self.ctx).status, "failed")
        report = json.loads(self.report.read_text(encoding="utf-8"))
        self.assertEqual(report["frame_checks"]["freezedetect"], [{"start": 2, "duration": 10}])

    def test_short_pause_is_reported_on_success(self):
        self.content_review()
        self.filters = {"freezedetect": (0, "freeze_start: 1\nfreeze_duration: 4.1")}
        self.assertEqual(QaAdapter().run(self.ctx).status, "passed")
        receipt = receipts.skill_receipts(self.ctx, "qa", "video-qa-frameproof")[-1]
        self.assertIn("freezedetect 1", " ".join(receipt["evidence"]))

    def test_media_failure_replaces_previous_clean_report(self):
        self.content_review()
        self.assertEqual(QaAdapter().run(self.ctx).status, "passed")
        self.ctx.cfg["qa"] = {"expect": {"width": 1280}}
        self.assertEqual(QaAdapter().run(self.ctx).status, "failed")
        report = json.loads(self.report.read_text(encoding="utf-8"))
        self.assertTrue(any("width" in issue for issue in report["issues"]))

    def test_technical_reviewer_failure_blocks_acceptance(self):
        self.content_review()
        self.assertEqual(QaAdapter().run(self.ctx).status, "passed")
        atomic_write_text(self.ctx.out("5-video-final/technical_qa.md"), "[FAIL] ffprobe audio offset 1.4 s")
        self.assertEqual(QaAdapter().check(self.ctx).status, "failed")

    def test_cached_technical_report_is_bound_to_media_and_layout(self):
        self.content_review()
        self.assertEqual(QaAdapter().run(self.ctx).status, "passed")
        atomic_write_json(self.audit, {"layout": {"errorCount": 3, "findings": []}})
        self.assertNotEqual(QaAdapter().check(self.ctx).status, "passed")
        atomic_write_json(self.audit, {"layout": {"ok": True, "findings": []}})
        self.final.write_bytes(b"replacement")
        self.assertNotEqual(QaAdapter().check(self.ctx).status, "passed")

    def test_resuming_content_review_preserves_technical_receipts(self):
        self.assertEqual(QaAdapter().run(self.ctx).status, "waiting_for_agent")
        self.content_review()
        self.assertEqual(QaAdapter().run(self.ctx).status, "passed")
        self.assertEqual(len(receipts.list_tool_receipts(self.ctx, "qa", "ffprobe")), 1)
        self.final.write_bytes(b"ftyp...moov...mdat...another video")
        self.assertEqual(QaAdapter().run(self.ctx).status, "passed")
        self.assertEqual(len(receipts.list_tool_receipts(self.ctx, "qa", "ffprobe")), 2)


class RenderTests(RunTest):
    def test_cached_final_still_requires_preview(self):
        self.ctx.cfg["render"] = {"mode": "hyperframes"}
        self.assertEqual(RenderAdapter().check(self.ctx).status, "waiting_for_human")

    def test_changed_audio_bed_invalidates_cache(self):
        self.ctx.cfg["render"] = {"bgm": "bed.wav"}
        before = fingerprint(self.ctx, "render")
        (self.run_dir / "bed.wav").write_bytes(b"changed")
        self.assertNotEqual(before, fingerprint(self.ctx, "render"))

    def test_short_bed_preserves_video_and_existing_audio(self):
        env = env_summary(str(self.root))
        ff, fp = env["ffmpeg"], env["ffprobe"]
        if "MISSING" in (ff, fp):
            self.skipTest("FFmpeg and FFprobe required")
        self.ctx.cfg["render"] = {"bgm": "bed.wav"}
        raw = str(self.run_dir / "raw.mp4")
        subprocess.run([ff, "-v", "error", "-f", "lavfi", "-i", "color=size=64x64:d=2",
                        "-c:v", "libx264", raw], check=True)
        subprocess.run([ff, "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                        "-t", "0.25", self.ctx.out("bed.wav")], check=True)
        _ensure_bgm(self.ctx, ff, raw)
        result = json.loads(subprocess.check_output([fp, "-v", "error", "-show_streams",
                                                     "-of", "json", raw]))
        self.assertEqual(len(result["streams"]), 2)
        for stream in result["streams"]:
            self.assertAlmostEqual(float(stream["duration"]), 2, delta=0.1)
        mixed = Path(raw).read_bytes()
        _ensure_bgm(self.ctx, ff, raw)
        self.assertEqual(Path(raw).read_bytes(), mixed)
        self.assertEqual(len(receipts.list_tool_receipts(self.ctx, "render", "bgm-mix")), 1)


if __name__ == "__main__":
    unittest.main()
