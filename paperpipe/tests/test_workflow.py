"""Tests for the CLI, the registry and resume across real stage boundaries."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from paperpipe import cli, config, receipts, registry, runner, schemas
from paperpipe.adapters import FiguresAdapter, RuntimeCtx, _blender_frame_problems
from paperpipe.state import RunState
from paperpipe.util import atomic_append_jsonl, atomic_write_json, atomic_write_text


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.run = self.root / "output" / "test"
        self.source = self.root / "source"
        self.source.mkdir()
        self.enterContext(patch.object(cli, "OUTPUTS", str(self.run.parent)))
        self.enterContext(patch.object(cli, "ROOT", str(self.root)))

    def command(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(list(argv))
        return out.getvalue()

    def context(self, target="video"):
        cfg = config.load_config(str(self.root), overrides={"target": target})
        rs = RunState.create(str(self.run), "test", str(self.source), target, cfg)
        return RuntimeCtx(str(self.root), rs.run_dir, cfg, rs)

    def test_multiline_role_and_config_values_survive_yaml(self):
        parsed = registry.parse_yaml("roles:\n  - id: editor\n    task: read cues\n      and timings\n    after: [writer]")
        self.assertEqual(parsed["roles"], [{"id": "editor", "task": "read cues and timings", "after": ["writer"]}])
        doc = config._mini_yaml('design:\n  title: "ViT #3" # note\n  forbidden:\n    - "a: b"\n    - fade\n  keep: null')
        self.assertEqual(doc["design"], {"title": "ViT #3", "forbidden": ["a: b", "fade"], "keep": None})
        args = ["python", "-c", 'print("a,b #2")', r"D:\paper folder\one.py"]
        command = config._mini_yaml("command: " + json.dumps(args) + " # CLI")
        self.assertEqual(command["command"], args)

    def test_brief_preserves_quoted_design_values_as_xml(self):
        from xml.etree import ElementTree
        ctx = self.context()
        ctx.cfg["audience"] = "R&D <group>"
        ctx.cfg["defaults"]["visual_language"] = "data & diagrams"
        runner.run_stage(ctx, "intake")
        runner.run_stage(ctx, "brief")
        root = ElementTree.parse(ctx.out("0-brief/brief.md"))
        self.assertEqual(root.findtext("audience"), "R&D <group>")
        self.assertIn("data & diagrams", root.findtext("style"))

    def test_blender_hero_is_optional_unless_physics_is_declared(self):
        ctx = self.context()
        atomic_write_text(ctx.out("paperpipe.yaml"), "design:\n  hero_blender: true\n")
        cmd = ("decide", "figures", "blender-visual", "--reason", "使用已有封面，未使用写实英雄镜头")
        self.command(*cmd)
        atomic_write_json(ctx.out("3-figures/enriched_spec.json"), {
            "enriched_scenes": [{"chapter": 1, "physics_sim": True}]})
        with self.assertRaisesRegex(SystemExit, "硬触发"):
            self.command(*cmd)

    def test_picker_exports_loadable_contract(self):
        html = (Path(__file__).resolve().parents[2] / "design-picker.html").read_text(encoding="utf-8")
        js = html.split("<script>")[-1].split("</script>")[0].split("function render(){")[0]
        sample = r'''state.title='A "test" #2'; console.log(JSON.stringify(outputs()));'''
        data = json.loads(subprocess.check_output(["node", "-"], input=js + sample, encoding="utf-8"))
        cfg = config._mini_yaml(data["yaml"])
        self.assertEqual(cfg["design"]["title"], 'A "test" #2')
        self.assertIsInstance(cfg["design"]["forbidden"], list)
        self.assertEqual(cfg["target"], "video")
        self.assertEqual(cfg["render"]["mode"], "hyperframes")
        self.assertEqual(cfg["render"]["cwd"], "4-video/hf")
        self.assertIn("4-video/hf/**", cfg["render"]["sources"])
        self.assertEqual(cfg["render"]["command"][-1], "4-video/render-raw.mp4")
        self.assertTrue(all(isinstance(k, str) for k in cfg["render"]["command"]))
        self.assertFalse(cfg["publish"]["enabled"])
        self.assertEqual(schemas.validate_text("design-intake.md", data["md"]), [])

    def test_non_publishing_video_routes(self):
        for route in registry.routes():
            if route["id"] in {"custom-video", "one-shot-video", "rework-previous"}:
                self.assertNotIn("publish", registry.target_stages(route["target"]), route["id"])

    def test_md_validate_is_independent_of_video_tools(self):
        env = dict.fromkeys(("python", "platform", "paperpipe_root"), "ok")
        env.update(dict.fromkeys(("node", "uv", "ffmpeg", "ffprobe"), "MISSING"))
        with patch.object(cli, "ROOT", str(Path(__file__).resolve().parents[2])), patch.object(cli, "env_summary", return_value=env):
            self.assertIn("target=md", self.command("validate", "--target", "md"))

    def test_inactive_route_receipts_are_archived_not_required(self):
        ctx = self.context()
        rel = "4-video/old.mp4"
        atomic_write_text(ctx.out(rel), "old")
        receipts.write_skill_receipt(ctx, "render", "remotion-video", "manual", [rel])
        (self.run / rel).unlink()
        ctx.cfg["route"] = "hyperframes"
        self.assertNotIn(rel, str(receipts.verify_stage(ctx, "render")))
        ctx.cfg["route"] = "remotion"
        self.assertIn(rel, str(receipts.verify_stage(ctx, "render")))

    def test_status_shows_remaining_skill_evidence_without_changing_run(self):
        self.command("init", str(self.source), "--run-id", "test")
        self.command("run")
        state = self.run / "pipeline-state.json"
        before = state.read_bytes()
        action = json.loads(self.command("status", "--json"))["next"]
        self.assertTrue(any("prompt-forge" in item for item in action["evidence_needed"]))
        self.assertEqual(before, state.read_bytes())

    def test_brief_receipt_must_reference_the_signed_document(self):
        ctx = self.context()
        other = "0-brief/design-intake.md"
        atomic_write_text(ctx.out(other), "intake")
        receipts.write_skill_receipt(ctx, "brief", "prompt-forge", "manual", [other])
        self.assertIn("0-brief/brief.md", str(receipts.verify_stage(ctx, "brief")))

    def test_content_mapping_review_binds_video_at_registration(self):
        ctx = self.context()
        doc = "5-video-final/content_mapping_review.md"
        final = "5-video-final/final.mp4"
        atomic_write_text(ctx.out(doc), "review")
        atomic_write_text(ctx.out(final), "first cut")
        self.command("receipt", "qa", "content-mapping-review", "--output", doc)
        self.assertNotIn(final, str(receipts.verify_stage(ctx, "qa")))
        atomic_write_text(ctx.out(final), "new cut")
        self.assertIn(final, str(receipts.verify_stage(ctx, "qa")))

    def test_source_conflict_preserves_all_working_copies(self):
        ctx = self.context("md")
        for name in ("a.tex", "b.tex"):
            (self.source / name).write_text("original")
        self.assertEqual(runner.run_stage(ctx, "acquire"), "passed")
        for name in ("a.tex", "b.tex"):
            (self.source / name).write_text("changed")
        (self.run / "paper_src/b.tex").write_text("local revision")
        self.assertEqual(runner.run_stage(ctx, "acquire"), "waiting_for_human")
        self.assertEqual((self.run / "paper_src/a.tex").read_text(), "original")
        self.assertEqual((self.run / "paper_src/b.tex").read_text(), "local revision")

    def test_registry_roles_and_parallelism_follow_dependencies(self):
        roles = {role["id"]: role for role in registry.agents()}
        for name in registry.stage_names():
            contract = registry.stage_contract(name)
            plan = {h["role"]: h for h in contract.get("handoff_plan", [])}
            for role, item in plan.items():
                self.assertIn(role, contract["subagents"])
                for peer in roles[role]["parallel_with"]:
                    self.assertIn(peer, plan)
                    self.assertIn(role, roles[peer]["parallel_with"])
                    self.assertNotIn(peer, item.get("depends_on", []))
                self.assertEqual(roles[role]["inputs"], item["input_paths"])
                if role not in ("model_builder", "aggregator"):
                    self.assertEqual(roles[role]["outputs"], item["output_paths"])

    def test_init_validates_before_writing_and_normalizes_arxiv(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.command("init", "paper.pdf", "--run-id", "test", "--target", "typo")
        self.assertFalse(self.run.exists())
        self.command("init", "https://arxiv.org/pdf/1706.03762v2.pdf?download=1", "--run-id", "test")
        self.assertEqual(RunState(self.run).data["source"], "1706.03762v2")

    def test_md_skips_visual_work_and_refreshes_nested_sources(self):
        tex = self.source / "chapters" / "text.tex"
        atomic_write_text(str(tex), "DRAFT")
        self.command("init", str(self.source), "--target", "md", "--run-id", "test")
        result = json.loads(self.command("run"))
        self.assertEqual(result.get("xray"), "waiting_for_agent")
        self.assertFalse((self.run / "0-brief").exists())
        tex.write_text("REVISION")
        result = json.loads(self.command("resume"))
        self.assertEqual(result["acquire"], "passed")
        self.assertEqual((self.run / "paper_src/chapters/text.tex").read_text(), "REVISION")
        s = json.loads(self.command("status", "--json"))
        self.assertEqual(s["next"]["stage"], "xray")
        self.assertIn("agents --stage xray", s["next"]["command"])

    def test_subset_runs_in_order_and_stops_at_brief(self):
        self.command("init", str(self.source), "--run-id", "test")
        result = json.loads(self.command("run", "--stage", "brief,intake"))
        self.assertEqual(result, {"intake": "passed", "brief": "waiting_for_agent"})
        self.assertFalse(receipts.skill_receipts(cli._ctx(str(self.run)), "brief", "prompt-forge"))
        self.assertNotIn("__/10", (self.run / "0-brief/brief.md").read_text(encoding="utf-8"))

    def test_cached_stage_must_still_have_current_receipt(self):
        ctx = self.context()
        self.assertEqual(runner.run_stage(ctx, "intake"), "passed")
        next((self.run / "receipts/skills").glob("intake-*.json")).unlink()
        self.assertEqual(runner.run_stage(ctx, "intake"), "waiting_for_agent")
        self.assertEqual(ctx.rs.stage("intake")["attempts"], 0)

    def test_changed_receipt_output_and_reissue(self):
        ctx = self.context()
        rel = "2-xray/deep-read.md"
        atomic_write_text(ctx.out(rel), "version A")
        for i in range(9):
            receipts.write_skill_receipt(ctx, "xray", "paper-xray", "manual", [rel], input_paths=[rel])
        atomic_write_text(ctx.out(rel), "version B")
        self.assertTrue(receipts.verify_stage(ctx, "xray"))
        receipts.write_skill_receipt(ctx, "xray", "paper-xray", "manual", [rel])
        self.assertEqual(receipts.verify_stage(ctx, "xray"), [])
        atomic_write_text(ctx.out(rel), "version C")
        self.assertTrue(receipts.verify_stage(ctx, "xray"))

    def test_malformed_receipts_and_empty_reasons_never_pass(self):
        ctx = self.context()
        path = ctx.out("receipts/skills/xray-paper-xray-1.json")
        for body in ('{"status":"passed"}', "[]", "{"):
            atomic_write_text(path, body)
            self.assertTrue(receipts.verify_stage(ctx, "xray"))
        with self.assertRaises(ValueError):
            receipts.record_route_decision(ctx, "figures", "flowchart", "skipped", "   ")

    def test_waiting_exception_never_exhausts_retries(self):
        ctx = self.context()
        ctx.cfg["mode"] = "manual"
        for i in range(5):
            self.assertEqual(runner.run_stage(ctx, "intake"), "waiting_for_agent")
            self.assertEqual(ctx.rs.stage("intake")["attempts"], 0)

    def test_failed_stage_recovers_when_source_appears(self):
        ctx = self.context()
        ctx.cfg["limits"]["retries"] = 1
        ctx.rs.data["source"] = str(self.source / "draft.pdf")
        receipts.record_route_decision(ctx, "acquire", "pdf-to-markdown", "skipped", "read PDF")
        self.assertEqual(runner.run_stage(ctx, "acquire"), "failed_permanent")
        Path(ctx.rs.data["source"]).write_bytes(b"%PDF-1.7")
        self.assertEqual(runner.run_stage(ctx, "acquire"), "passed")

    def test_config_and_publish_fingerprints(self):
        ctx = self.context()
        before = runner.fingerprint(ctx, "intake")
        ctx.cfg["render"] = {"sources": ["4-video/**"]}
        self.assertEqual(runner.fingerprint(ctx, "intake"), before)
        pub = runner.fingerprint(ctx, "publish")
        ctx.rs.data["publish"].update(dry_run=False, enabled=True, confirmed_run_id="test")
        self.assertNotEqual(runner.fingerprint(ctx, "publish"), pub)

    def test_asset_briefs_required_for_model_and_enriched_objects(self):
        ctx = self.context()
        atomic_write_text(ctx.out("3-figures/README.md"), "| k1 | A | visual-explainer | 3-figures/shot_plan.json |")
        atomic_write_json(ctx.out("3-figures/shot_plan.json"), {"shots": [{"chapter": 0, "verdict": "pass"}], "pacing": {"flagged": []}})
        atomic_write_json(ctx.out("3-figures/model_manifest.json"), {
            "scenes": [{"chapter": 0, "module_js": "x", "objects": ["carMesh"]}],
            "fidelity": {"envMap": True, "shadows": True, "detailCount": 6}})
        atomic_write_json(ctx.out("3-figures/enriched_spec.json"), {"enriched_scenes": [{
            "chapter": 0, "camera_path": [{"t": 0.2, "az": 0.3, "elv": 0.2, "r": 10}],
            "objects": [{"fn": "dogMesh"}], "style_ref": {"style_id": "A3"}}]})
        msg = FiguresAdapter().check(ctx).error.message
        self.assertIn("car.md", msg)
        self.assertIn("dog.md", msg)

    def test_log_append_preserves_existing_bytes(self):
        p = self.root / "test.log"
        prefix = b'{"stage":"xray"}\n'
        p.write_bytes(prefix)
        atomic_append_jsonl(str(p), {"stage": "qa"})
        self.assertTrue(p.read_bytes().startswith(prefix))
        self.assertEqual(json.loads(p.read_bytes().splitlines()[-1]), {"stage": "qa"})

    def test_cached_arxiv_archive_runs_real_extractor_and_receipts_tex(self):
        ctx = self.context("md")
        ctx.root = str(Path(__file__).resolve().parents[2])
        ctx.rs.data["source"] = "1706.03762"
        tex = self.source / "paper.tex"
        tex.write_text(r"\documentclass{article}")
        with tarfile.open(self.run / "arXiv-1706.03762.tar.gz", "w:gz") as archive:
            archive.add(tex, arcname="paper.tex")
        self.assertEqual(runner.run_stage(ctx, "acquire"), "passed")
        receipt, = receipts.skill_receipts(ctx, "acquire", "paper-download-arxiv-paper-source")
        self.assertIn("paper_src/paper.tex", receipt["output_paths"])
        self.assertEqual((self.run / "paper_src/paper.tex").read_bytes(), tex.read_bytes())

    def test_physics_each_declared_chapter_has_its_own_sequence(self):
        ctx = self.context()
        atomic_write_json(ctx.out("3-figures/enriched_spec.json"), {"enriched_scenes": [
            {"chapter": 3, "physics_sim": True}, {"chapter": 7, "physics_sim": True}]})
        atomic_write_text(ctx.out("4-video/blender/ch03/frame_0001.png"), "frame")
        self.assertIn("ch07", str(_blender_frame_problems(ctx)))
        atomic_write_text(ctx.out("4-video/blender/ch07/frame_0001.png"), "frame")
        self.assertEqual(_blender_frame_problems(ctx), [])
        (self.run / "4-video/blender/ch07/frame_0001.png").write_bytes(b"")
        self.assertIn("ch07", str(_blender_frame_problems(ctx)))

    def test_render_and_preview_track_sources_without_tracking_their_own_outputs(self):
        from paperpipe import preview
        ctx = self.context()
        ctx.cfg["render"] = {"mode": "hyperframes", "cwd": "4-video/demo",
                             "sources": ["4-video/demo/compositions/**"]}
        def snapshots():
            return runner.fingerprint(ctx, "render"), preview._source_hashes(ctx)
        previous = snapshots()
        for path in ("4-video/demo/index.html", "4-video/demo/assets/sample.png",
                     "4-video/blender/ch08/frame_0001.png"):
            atomic_write_text(ctx.out(path), "input")
            current = snapshots()
            self.assertNotEqual(previous[0], current[0], path)
            self.assertNotEqual(previous[1], current[1], path)
            previous = current
        ctx.cfg["render"]["sources"] = ["4-video/**"]
        before = snapshots()
        for output in ("4-video/preview/index.html", "4-video/preview/frames/ch01.png",
                       "4-video/audio_master.wav", "4-video/render-raw.mp4"):
            atomic_write_text(ctx.out(output), "generated")
        self.assertEqual(before, snapshots())

    def test_cli_md_full_cycle_then_detects_input_change_on_single_stage(self):
        tex = self.source / "main.tex"
        tex.write_text("paper")
        self.command("init", str(self.source), "--target", "md", "--run-id", "test")
        self.command("run")
        draft = "2-xray/deep-read.md"
        for hid, path in (("test-xray-researcher-01", draft),
                          ("test-xray-fact_checker-02", "handoffs/test-xray-fact_checker-02/response.json")):
            self.command("handoff", "show", hid)
            if path == draft:
                atomic_write_text(str(self.run / draft), "# 深读\n## 机制点\n" + "机制点会怎么坏，逐条核对。\n" * 3)
            with self.assertRaises(SystemExit) as finished:
                self.command("handoff", "finish", hid, "--output", path, "--note", "核对完成")
            self.assertEqual(finished.exception.code, 0)
        self.command("receipt", "xray", "paper-xray", "--output", draft)
        self.assertEqual(json.loads(self.command("resume"))["xray"], "passed")
        self.assertIsNone(json.loads(self.command("status", "--json"))["next"])
        tex.write_text("changed")
        with self.assertRaisesRegex(SystemExit, "acquire"):
            self.command("run", "--stage", "xray")
        self.assertEqual(json.loads(self.command("resume"))["xray"], "waiting_for_agent")

    def test_explicit_upload_waits_for_cover_receipt_before_side_effect(self):
        from paperpipe.tests.test_review_publish import write_passing_review
        from paperpipe import handoff
        from paperpipe.adapters import ensure_stage_handoffs, validate_review
        import sys
        ctx = self.context("publish")
        atomic_write_text(ctx.out("4-video/final.mp4"), "local-test")
        atomic_write_text(ctx.out("5-video-final/cover.png"), "cover")
        write_passing_review(ctx)
        ctx.rs.data["review"].update(confirmed=True, hashes=validate_review(ctx)[2])
        marker = self.run / "local-command"
        ctx.cfg["publish"] = {"enabled": True, "command": [
            sys.executable, "-c", "import pathlib,sys;pathlib.Path(sys.argv[1]).touch()", str(marker)]}
        ctx.rs.data["publish"].update(enabled=True, dry_run=False, confirmed_run_id="test")
        ctx.publish_confirmed = True
        reviewer, = ensure_stage_handoffs(ctx, "publish")
        path = "5-video-final/release_checklist.json"
        atomic_write_json(ctx.out(path), {"verdict": "pass"})
        handoff.start(ctx, reviewer)
        handoff.submit_response(ctx, reviewer, {"note": "发布前核对通过"}, [path])
        self.assertTrue(handoff.verify(ctx, reviewer)[0])
        self.assertEqual(runner.run_stage(ctx, "publish"), "waiting_for_agent")
        self.assertFalse(marker.exists())
        receipts.write_skill_receipt(ctx, "publish", "paper-video-cover", "manual", [path])
        self.assertEqual(runner.run_stage(ctx, "publish"), "waiting_for_agent")
        self.assertFalse(marker.exists())
        receipts.write_skill_receipt(ctx, "publish", "paper-video-cover", "manual", ["5-video-final/cover.png"])
        ctx.cfg["publish"]["enabled"] = False
        self.assertEqual(runner.run_stage(ctx, "publish"), "waiting_for_agent")
        self.assertTrue(marker.exists())
        self.assertTrue(ctx.rs.data["publish"]["uploaded"])
        self.assertIn("paper-bilibili-uploader", str(ctx.rs.stage("publish")["error"]))


if __name__ == "__main__":
    unittest.main()
