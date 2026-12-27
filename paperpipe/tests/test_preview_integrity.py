"""Pre-render approval must reflect the current, complete material under review."""
import json
import os
import socketserver
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

from paperpipe import preview as P
from paperpipe import runner
from paperpipe.config import load_config
from paperpipe.state import RunState
from paperpipe.tests.test_preview import make_ctx
from paperpipe.tests.test_preview_images import fake_snap, PNG
from paperpipe.util import atomic_write_json, atomic_write_text


class PreviewIntegrityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.ctx = make_ctx(temp.name)
        self.pack = Path(self.ctx.out("4-video/preview"))
        self.hf = Path(self.ctx.out("4-video/hf"))
        self.narr = Path(self.ctx.out("4-video/narration.json"))

    def generate(self, chapters=None, snap=fake_snap):
        result = P.generate(self.ctx, chapters=chapters, snap_runner=snap)
        self.assertEqual(result["problems"], [])
        return result

    def confirm(self):
        result = P.confirm(self.ctx)
        self.assertTrue(result["ok"], result)
        self.assertEqual(P.gate(self.ctx), (True, "ok"))

    def assert_review_required(self):
        self.assertFalse(P.gate(self.ctx)[0])
        self.assertFalse(P.status(self.ctx)["confirmed"])

    def test_chapter_only_pack_cannot_approve_entire_video(self):
        self.generate([0])
        self.assertFalse(P.confirm(self.ctx)["ok"])
        self.generate([1])
        self.assertIn("frames/ch00_f3.png", (self.pack/"index.html").read_text(encoding="utf-8"))
        self.confirm()

    def test_refresh_only_changed_sources_even_when_mtime_is_preserved(self):
        self.generate()
        self.confirm()
        f = self.hf/"compositions/ch01.html"
        ts = f.stat().st_mtime_ns
        f.write_text("<html>ch2</html>")
        os.utime(f, ns=(ts, ts))
        self.assert_review_required()
        self.assertFalse(P.confirm(self.ctx)["ok"])
        calls = []
        def capture(n, at, out):
            calls.append((n, at))
            fake_snap(n, at, out)
        self.generate([1], capture)
        self.assertEqual(calls, [(1, 5.5), (1, 7.3), (1, 9.1)])
        self.assert_review_required()
        self.confirm()
        self.generate(snap=capture)
        self.assertEqual(len(calls), 3)

    def test_changes_to_shared_inputs_or_preview_pages_require_regeneration(self):
        self.generate()
        self.confirm()
        for f in (self.narr, self.hf/"index.html", self.pack/"index.html", self.pack/"storyboard.md",
                  self.pack/"narration.md", self.pack/"frames/ch00_f2.png"):
            with self.subTest(file=f):
                old = f.read_bytes()
                f.write_bytes(old + b" ")
                self.assert_review_required()
                self.assertFalse(P.confirm(self.ctx)["ok"])
                f.write_bytes(old)
        atomic_write_text(str(self.hf/"assets/vendor/three3d.global.js"), "changed")
        self.assert_review_required()
        self.assertFalse(P.confirm(self.ctx)["ok"])

    def test_bad_or_missing_evidence_never_counts_as_reviewed(self):
        self.generate()
        self.confirm()
        for basename in ("preview_meta.json", "revisions.json"):
            f = self.pack/basename
            old = f.read_bytes()
            for text in ("{", "[]", "{}", '{"items":[{"id":"R001","status":"draft"}]}', None):
                with self.subTest(file=basename, text=text):
                    if text is None:
                        f.unlink()
                    else:
                        f.write_text(text)
                    self.assert_review_required()
                    self.assertFalse(P.confirm(self.ctx)["ok"])
                    f.write_bytes(old)

    def test_metadata_edit_cannot_reapprove_a_different_preview(self):
        self.generate()
        meta = self.pack / "preview_meta.json"
        data = json.loads(meta.read_bytes())
        data["chapters"][0]["title"] = "更新标题"
        atomic_write_json(str(meta), data)
        self.assertFalse(P.confirm(self.ctx)["ok"])

    def test_changed_renderer_script_needs_a_fresh_review(self):
        src = self.hf / "build.py"
        src.write_text("# original")
        self.ctx.cfg["render"]["script"] = str(src)
        self.generate()
        self.confirm()
        src.write_text("# revised")
        self.assert_review_required()

    def test_project_sources_can_be_on_another_drive_than_preview(self):
        self.ctx.cfg["render"]["sources"].append("root:paperpipe/preview.py")
        self.generate()
        self.confirm()

    def test_generated_frame_missing_from_source_snapshot_blocks_review(self):
        # A silent, un-narrated chapter can still be mounted at the run root.
        self.ctx.cfg["render"].update(cwd=".", sources=["compositions/**"])
        atomic_write_text(self.ctx.out("index.html"), (self.hf/"index.html").read_text()
                          + '<div data-composition-id="ch02" data-composition-src="compositions/ch02.html" '
                          'data-start="10" data-duration="1"></div>')
        for n in range(3):
            atomic_write_text(self.ctx.out(f"compositions/ch{n:02d}.html"), f"chapter {n}")
        self.assertEqual(self.generate()["frames_available"], 9)
        self.confirm()
        os.remove(self.ctx.out("compositions/ch02.html"))
        self.assert_review_required()

    def test_only_a_missing_or_changed_frame_is_rerendered(self):
        self.generate()
        f = self.pack / "frames/ch00_f2.png"
        f.unlink()
        calls = []
        def capture(n, at, out):
            calls.append((n, at))
            fake_snap(n, at, out)
        updated = self.generate(snap=capture)
        self.assertEqual(calls, [(0, 2.2)])
        self.assertEqual(updated["frames_rendered"], 1)
        self.assertEqual(updated["frames_available"], 6)
        self.confirm()

    def test_stale_ledger_after_edit_with_unchanged_counts(self):
        self.generate()
        P.revise_add(self.ctx, "camera", "修改运镜")
        P.revise_resolve(self.ctx, "R001", "修改完成")
        self.confirm()
        p = self.pack/"revisions.json"
        revs = json.loads(p.read_bytes())
        revs["items"][0]["wanted"] = "修改数据"
        atomic_write_json(str(p), revs)
        self.assert_review_required()
        self.confirm()

    def test_missing_ledger_cannot_be_reset_by_regeneration(self):
        self.generate()
        P.revise_add(self.ctx, "camera", "修改运镜")
        (self.pack/"revisions.json").unlink()
        self.assertTrue(P.generate(self.ctx, snap_runner=fake_snap)["problems"])
        self.assertFalse(P.confirm(self.ctx)["ok"])

    def test_reapproval_requires_current_package_and_receipt(self):
        self.generate()
        self.confirm()
        receipt = next(Path(self.ctx.out("receipts/tools")).glob("render-preview-confirm-*.json"))
        receipt.unlink()
        self.assert_review_required()
        self.confirm()
        meta = json.loads((self.pack/"preview_meta.json").read_bytes())
        self.assertIn("package_id", meta)
        narration = json.loads(self.narr.read_bytes())
        narration["shots"][1]["sentences"][0]["text"] = "修改后"
        atomic_write_json(str(self.narr), narration)
        self.generate([1])
        self.assertFalse(P.confirm(self.ctx, reviewed=meta["package_id"])["ok"])
        self.confirm()

    def test_offline_form_emits_usable_powershell_arguments(self):
        self.generate()
        html = (self.pack/"index.html").read_text(encoding="utf-8")
        # Execute the page against a minimal offline DOM. No browser or external dependencies.
        script = html.split("<script>")[-1].split("</script>")[0]
        dom = """
        const location = {protocol:'file:'}, elements = [];
        function element(tag) {
          const obj = {tag, children:[], style:{}, classList:{add(){}, remove(){}},
            appendChild(it) {this.children.push(it)}, querySelectorAll() {return []},
            append() {}, setAttribute() {}};
          elements.push(obj); return obj;
        }
        const document = {createElement:element, getElementById:element};
        """
        submit = """
        const btn = elements.find(it=>it.textContent==='提交意见');
        elements.find(it=>it.tag==='textarea').value = "调整 A's 镜头";
        const sels = elements.filter(it=>it.tag==='select');
        sels[0].value='camera'; sels[1].value='minor';
        btn.onclick();
        console.log(elements.find(it=>it.className==='cmd').textContent);
        """
        result = subprocess.check_output(["node", "-"], input=dom + script + submit, encoding="utf-8")
        self.assertIn("revise add --category camera --wanted '调整 A''s 镜头'", result)
        self.assertIn("--chapter 0", result)
        self.assertIn("--severity minor", result)
        self.assertIn("--run-dir '", result)

    def test_http_confirm_serializes_with_cli_and_reloads_state_and_config(self):
        run = self.ctx.run_dir
        config = self.ctx.out("paperpipe.json")
        original = self.ctx.cfg["render"]
        atomic_write_json(config, {"render": original})
        self.ctx.cfg = load_config(self.ctx.root, run)
        self.generate()

        def exercise(server):
            def post():
                with ThreadPoolExecutor(max_workers=1) as pool:
                    job = pool.submit(server.handle_request)
                    conn = HTTPConnection(*server.server_address, timeout=5)
                    try:
                        conn.request("POST", "/api/confirm", b'{"by":"user"}')
                        response = conn.getresponse()
                        return response.status, json.loads(response.read())
                    finally:
                        conn.close()
                        job.result(timeout=5)

            class ImmediateLock(runner.FileLock):
                def acquire(self, wait=0):
                    return super().acquire(wait=0)

            # Only shorten the normal ten-second lock timeout. Use the real file lock.
            with runner.run_lock(run), patch.object(runner, "FileLock", ImmediateLock):
                code, result = post()
                self.assertEqual(code, 409)
                self.assertFalse(result["ok"])
                self.assertTrue(result["problems"])
                self.assertFalse((self.pack / "preview_confirmed.json").exists())
                RunState(run).record_audit("cli_progress", {})
                atomic_write_json(config, {"render": {**original, "fps": 48}})
            code, result = post()
            self.assertEqual(code, 400)
            self.assertFalse(result["ok"])
            self.assertFalse((self.pack / "preview_confirmed.json").exists())
            atomic_write_json(config, {"render": original})
            code, result = post()
            self.assertEqual(code, 200)
            self.assertTrue(result["ok"])
            self.assertEqual(RunState(run).data["audit"][-1]["event"], "cli_progress")
            self.assertTrue(P.gate(self.ctx)[0])

        with patch.object(socketserver.ThreadingTCPServer, "serve_forever", exercise):
            P.serve(self.ctx, 0)

    def test_no_blank_feedback_or_lost_concurrent_edits(self):
        with self.assertRaises(ValueError):
            P.revise_add(self.ctx, "script", "   ")
        with ThreadPoolExecutor(max_workers=4) as workers:
            list(workers.map(lambda i: P.revise_add(self.ctx, "script", str(i)), range(8)))
        self.assertEqual([r["id"] for r in P.revise_list(self.ctx)], [f"R{i:03}" for i in range(1,9)])

    def test_no_composition_or_empty_narration_prevents_confirmation(self):
        (self.hf/"compositions/ch01.html").unlink()
        self.assertTrue(P.generate(self.ctx, snap_runner=fake_snap)["problems"])
        self.assertFalse(P.confirm(self.ctx)["ok"])
        atomic_write_json(str(self.narr), {"shots":[]})
        self.assertTrue(P.generate(self.ctx, snap_runner=fake_snap)["problems"])
        self.assertFalse(P.confirm(self.ctx)["ok"])

    def test_failed_or_non_png_snapshot_does_not_reuse_stale_frames(self):
        self.generate()
        self.confirm()
        (self.hf/"compositions/ch00.html").write_text("new")
        def bad_snap(ch, at, out):
            Path(out).write_bytes(b"")
        result = P.generate(self.ctx, snap_runner=bad_snap)
        self.assertTrue(result["problems"])
        self.assertFalse(P.confirm(self.ctx)["ok"])
        self.generate()
        self.confirm()

    def test_asset_uses_registered_path_and_checks_changed_model_and_views(self):
        asset = Path(self.ctx.out("4-video/hf/assets/models/import.glb"))
        atomic_write_text(str(asset), "car A")
        atomic_write_json(self.ctx.out("3-figures/asset_registry.json"),
                          {"assets":[{"name":"car","glb":"4-video/hf/assets/models/import.glb"}]})
        self.generate()
        self.confirm()
        viewer = self.pack/"assetview/car/assets/models/car.glb"
        self.assertEqual(viewer.read_bytes(), b"car A")
        asset.write_bytes(b"car B")
        self.assertTrue(P.asset_preview_problems(self.ctx))
        self.assert_review_required()
        self.generate()
        self.assertEqual(viewer.read_bytes(), b"car B")
        self.confirm()
        Path(self.ctx.out("3-figures/asset_previews/car/a2.png")).write_bytes(PNG+b"new")
        self.assert_review_required()
        self.assertFalse(P.confirm(self.ctx)["ok"])

    def test_filmstrip_rebuilt_after_timing_or_source_change(self):
        def snap(ch, at, out):
            Path(out).write_bytes(PNG + str(at).encode())
        res = P.filmstrip(self.ctx, 0, runner=snap)
        first = self.pack/res["frames"][0]
        self.assertEqual(first.read_bytes(), PNG+b"0.32")
        root = self.hf/"index.html"
        root.write_text(root.read_text().replace('data-start="0"', 'data-start="1"'))
        P.filmstrip(self.ctx, 0, runner=snap)
        self.assertEqual(first.read_bytes(), PNG+b"1.32")

    def test_remotion_uses_stills_at_absolute_frames_for_all_chapters(self):
        self.ctx.cfg["render"] = {"mode":"remotion", "composition":"Paper", "fps":30, "studio":"remotion-studio"}
        for f in self.hf.glob("compositions/*.html"):
            f.unlink()
        (self.hf/"index.html").unlink()
        def still(cmd, **kw):
            Path(next(p for p in cmd if p.endswith(".png"))).write_bytes(PNG)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        with patch("paperpipe.preview.subprocess.run", side_effect=still) as run:
            result = P.generate(self.ctx)
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["frames_rendered"], 6)
        cmds = [call.args[0] for call in run.call_args_list]
        self.assertTrue(all(c[1:4] == ["remotion","still","Paper"] for c in cmds))
        self.assertIn("--frame=165", cmds[3])
        self.confirm()
