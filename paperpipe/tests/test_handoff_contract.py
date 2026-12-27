"""Exercise dispatch and review against real run directories and registry plans."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from paperpipe import cli, dispatch, handoff
from paperpipe.adapters import ensure_stage_handoffs, stage_handoffs_passed
from paperpipe.tests.test_dispatch import pass_role
from paperpipe.tests.test_handoff import make_ctx
from paperpipe.util import atomic_write_json, atomic_write_text


class ContractTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ctx = make_ctx(folder.name)
        self.run = Path(self.ctx.run_dir)
        self.enterContext(patch.object(cli, "OUTPUTS", folder.name))
        self.paper = "paper_src/sections/intro.tex"
        self.draft = "2-xray/deep-read.md"
        self.write(self.paper, "version 1")
        self.writer, self.checker = ensure_stage_handoffs(self.ctx, "xray")

    def write(self, rel, text):
        atomic_write_text(self.ctx.out(rel), text)

    def file(self, hid, name):
        return self.run / "handoffs" / hid / (name + ".json")

    def read(self, hid, name):
        return json.loads(self.file(hid, name).read_text(encoding="utf-8"))

    def submit(self, hid, outputs, response=None):
        handoff.start(self.ctx, hid)
        handoff.submit_response(self.ctx, hid, {"note": "检查完毕"} if response is None else response, outputs)
        return handoff.verify(self.ctx, hid)[0]

    def show(self, hid):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(["handoff", "show", hid, "--run-dir", str(self.run)])
        return json.loads(out.getvalue())

    def test_listing_uncreated_roles_has_no_side_effects_and_supports_long_run_ids(self):
        before = set((self.run / "handoffs").iterdir())
        self.assertIn("example_writer", dispatch.report(self.ctx, "figures")["next_actionable"])
        self.assertEqual(before, set((self.run / "handoffs").iterdir()))
        self.ctx.rs.data["run_id"] = "x" * 64
        ids = ensure_stage_handoffs(self.ctx, "figures")
        self.assertEqual(handoff.get_state(self.ctx, ids[0]), "pending")

    def test_dispatch_uses_the_completed_draft_and_refreshes_only_for_redispatch(self):
        self.assertEqual(dispatch.next_actionable(self.ctx, "xray"), ["researcher"])
        with self.assertRaises((ValueError, SystemExit)):
            self.show(self.checker)
        self.write(self.draft, "complete")
        self.assertTrue(self.submit(self.writer, [self.draft]))
        request = self.show(self.checker)
        output = "handoffs/" + self.checker + "/response.json"
        self.assertEqual(request["output_paths"], [output])
        self.assertIn(self.draft, request["input_paths"])
        self.assertEqual(self.read(self.checker, "input-manifest")[self.draft],
                         self.read(self.writer, "output-manifest")[self.draft])
        self.assertTrue(self.submit(self.checker, [output]))
        self.assertTrue(stage_handoffs_passed(self.ctx, "xray")[0])
        self.write(self.draft, "revised")
        self.assertFalse(stage_handoffs_passed(self.ctx, "xray")[0])
        self.assertEqual(dispatch.next_actionable(self.ctx, "xray"), ["researcher"])
        self.show(self.writer)
        self.assertTrue(self.submit(self.writer, [self.draft]))
        self.assertEqual(dispatch.next_actionable(self.ctx, "xray"), ["fact_checker"])
        self.show(self.checker)
        self.assertTrue(self.submit(self.checker, [output]))
        self.assertTrue(stage_handoffs_passed(self.ctx, "xray")[0])

    def test_source_directory_and_skill_drift_block_approval(self):
        for change in ("existing", "new", "skill"):
            with self.subTest(change=change):
                self.show(self.writer)
                handoff.start(self.ctx, self.writer)
                handoff.submit_response(self.ctx, self.writer, {"note": "原文核验完成"}, [self.draft])
                if change == "skill":
                    manifest = self.read(self.writer, "input-manifest")
                    manifest["skill:paper-xray"] = "0" * 64
                    atomic_write_json(str(self.file(self.writer, "input-manifest")), manifest)
                else:
                    self.write(self.paper if change == "existing" else "paper_src/new.tex", "version 2")
                self.assertFalse(handoff.verify(self.ctx, self.writer)[0])
                self.assertIn("researcher", dispatch.next_actionable(self.ctx, "xray"))
                self.assertFalse((self.run / "receipts/agents" / (self.writer + ".json")).exists())

    def test_missing_output_in_multi_output_role_never_passes(self):
        editor = ensure_stage_handoffs(self.ctx, "render")[0]
        self.write("4-video/hf/index.html", "index")
        self.assertFalse(self.submit(editor, ["4-video/hf/index.html"]))
        self.assertIn("aggregator", dispatch.next_actionable(self.ctx, "render"))

    def test_empty_or_negative_responses_do_not_issue_receipts(self):
        for response in ({}, {"verdict": "pass"}, {"verdict": "fail", "note": "缺失"},
                         {"verdict": "corrections_needed", "corrections": ["fix"]}):
            with self.subTest(response=response):
                self.assertFalse(self.submit(self.writer, [self.draft], response))
                self.assertEqual(handoff.get_state(self.ctx, self.writer), "failed")

    def test_corrupt_evidence_requires_reassignment(self):
        for name in ("request", "response", "input-manifest", "output-manifest", "receipt"):
            with self.subTest(name=name):
                self.assertTrue(self.submit(self.writer, [self.draft]))
                path = (self.run / "receipts/agents" / (self.writer + ".json")
                        if name == "receipt" else self.file(self.writer, name))
                path.write_text("[]", encoding="utf-8")
                self.assertEqual(dispatch.next_actionable(self.ctx, "xray"), ["researcher"])
                self.assertTrue(handoff.trace_check(self.ctx, "xray", [self.draft]))
                ensure_stage_handoffs(self.ctx, "xray")
                self.show(self.writer)

    def test_trace_requires_exact_path_stage_and_owner(self):
        example = ensure_stage_handoffs(self.ctx, "figures")[0]
        spec = "3-figures/examples_spec.json"
        other = "3-figures/dataviz_spec.json"
        self.write(spec, "identical")
        self.write(other, "identical")
        self.write("dataviz_spec.json", "identical")
        self.assertTrue(self.submit(example, [spec, "dataviz_spec.json"]))
        self.assertFalse(handoff.trace_check(self.ctx, "figures", [spec]))
        self.assertFalse(handoff.trace_check(self.ctx, "figures", ["dataviz_spec.json"]))
        self.assertTrue(handoff.trace_check(self.ctx, "render", [spec]))
        self.assertTrue(handoff.trace_check(self.ctx, "figures", [other]))
        self.assertTrue(self.submit(example, [spec, other]))
        self.assertTrue(handoff.trace_check(self.ctx, "figures", [other]))

    def test_only_verified_successor_may_refresh_the_shared_catalog(self):
        for role in dispatch.topo_order("figures"):
            pass_role(self.ctx, "figures", role)
        table = "3-figures/README.md"
        self.write(table, "final catalog")
        self.assertFalse(stage_handoffs_passed(self.ctx, "figures")[0])
        pass_role(self.ctx, "render", "aggregator", {table: "final catalog"})
        self.assertTrue(stage_handoffs_passed(self.ctx, "figures")[0])
        self.write("4-video/hf/index.html", "revised composition")
        self.assertEqual(dispatch.states(self.ctx, "render")["aggregator"], "stale")
        self.assertTrue(stage_handoffs_passed(self.ctx, "figures")[0])
        self.write(table, "unverified revision")
        self.assertFalse(stage_handoffs_passed(self.ctx, "figures")[0])

    def test_custom_render_folder_and_chapter_changes_are_traced(self):
        self.ctx.cfg["render"] = {"cwd": "4-video/show", "mode": "hyperframes"}
        editor = ensure_stage_handoffs(self.ctx, "render")[0]
        paths = ["4-video/show/index.html", "4-video/show/compositions/captions.html", "3-figures/README.md"]
        self.assertEqual(handoff.show(self.ctx, editor)["output_paths"], paths)
        for path in paths:
            self.write(path, "output")
        chapter = "4-video/show/compositions/ch00.html"
        self.write(chapter, "chapter 0")
        self.assertTrue(self.submit(editor, paths))
        self.assertIn(chapter, self.read(editor, "output-manifest"))
        self.write(chapter, "changed")
        self.assertEqual(dispatch.states(self.ctx, "render")["aggregator"], "stale")
        self.assertTrue(self.submit(editor, paths))
        self.write("4-video/show/compositions/ch01.html", "new chapter")
        self.assertEqual(dispatch.states(self.ctx, "render")["aggregator"], "stale")

    def test_remotion_tracks_real_source_without_html_placeholders(self):
        self.ctx.root = str(self.run.parent)
        self.ctx.cfg["render"] = {"composition": "Paper", "sources": ["root:studio/src/**"]}
        editor = ensure_stage_handoffs(self.ctx, "render")[0]
        outputs = handoff.show(self.ctx, editor)["output_paths"]
        self.assertEqual(outputs, ["3-figures/README.md"])
        self.write(outputs[0], "Paper / scene 1")
        src = self.run.parent / "studio/src/Paper.tsx"
        src.parent.mkdir(parents=True)
        src.write_text("scene 1")
        self.assertTrue(self.submit(editor, outputs))
        self.assertEqual(dispatch.states(self.ctx, "render")["aggregator"], "passed")
        src.write_text("scene 2")
        self.assertEqual(dispatch.states(self.ctx, "render")["aggregator"], "stale")

    def test_stale_first_wave_blocks_indirect_dependents(self):
        for role in ("example_writer", "data_viz_builder", "style_director", "spec_enricher"):
            pass_role(self.ctx, "figures", role)
        self.write("0-brief/design-intake.md", "design changed")
        self.assertEqual(dispatch.next_actionable(self.ctx, "figures"), ["style_director"])
        self.assertNotEqual(next(h["state"] for h in handoff.list_handoffs(self.ctx)
                                 if h["handoff_id"] == "t-figures-style_director-03"), "passed")

    def test_fact_checker_cannot_report_against_a_different_snapshot(self):
        self.assertTrue(self.submit(self.writer, [self.draft]))
        request = self.show(self.checker)
        self.assertFalse(self.submit(self.checker, request["output_paths"], {
            "verdict": "pass", "checked": [{"claim": "A"}], "deep_read_snapshot_sha256": "0" * 64}))

    def test_skill_edits_block_inflight_work_but_retrospectives_preserve_history(self):
        root = self.run.parent
        skill = root / ".zcode/skills/paper-xray/SKILL.md"
        skill.parent.mkdir(parents=True)
        with patch.object(handoff, "_ROOT", str(root)):
            skill.write_text("edition 1")
            self.show(self.writer)
            skill.write_text("edition 2")
            self.assertFalse(self.submit(self.writer, [self.draft]))
            self.show(self.writer)
            self.assertTrue(self.submit(self.writer, [self.draft]))
            skill.write_text("retrospective update")
            self.assertEqual(dispatch.states(self.ctx, "xray")["researcher"], "passed")

    def test_cli_reports_invalid_responses_then_recovers(self):
        args = ["handoff", "finish", self.writer, "--run-dir", str(self.run), "--output", self.draft]
        malformed = self.run / "response.json"
        malformed.write_text("[]")
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as rejected:
            cli.main(args + ["--response-file", str(malformed)])
        self.assertNotEqual(rejected.exception.code, 0)
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as retried:
            cli.main(args + ["--note", "已核对所有机制和论文来源"])
        self.assertEqual(retried.exception.code, 0)
        self.assertEqual(dispatch.next_actionable(self.ctx, "xray"), ["fact_checker"])

    def test_qa_uses_actual_final_and_binds_only_the_selected_version(self):
        legacy = "4-video/final.mp4"
        final = "5-video-final/final.mp4"
        self.write(legacy, "old")
        technical, visual = ensure_stage_handoffs(self.ctx, "qa")
        self.assertIn(legacy, self.show(technical)["input_paths"])
        self.write(final, "current")
        self.assertIn(final, self.show(visual)["input_paths"])
        self.write("5-video-final/visual_qa.md", "report")
        self.assertTrue(self.submit(visual, ["5-video-final/visual_qa.md"]))
        self.write(legacy, "obsolete")
        self.assertEqual(dispatch.states(self.ctx, "qa")["visual_qa"], "passed")
        self.write(final, "new")
        self.assertEqual(dispatch.states(self.ctx, "qa")["visual_qa"], "stale")

    def test_publish_review_is_stable_across_status_writes_but_bound_to_the_video(self):
        self.write("5-video-final/final.mp4", "video")
        self.write("5-video-final/cover.png", "cover")
        self.write("5-video-final/release_checklist.json", "review")
        reviewer = ensure_stage_handoffs(self.ctx, "publish")[0]
        self.assertTrue(self.submit(reviewer, ["5-video-final/release_checklist.json"]))
        self.ctx.rs.set_status("publish", "running")
        self.write("5-video-final/publish_plan.json", "dry-run")
        self.assertTrue(stage_handoffs_passed(self.ctx, "publish")[0])
        self.write("5-video-final/final.mp4", "different")
        self.assertFalse(stage_handoffs_passed(self.ctx, "publish")[0])


if __name__ == "__main__":
    unittest.main()
