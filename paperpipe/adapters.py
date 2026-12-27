"""paperpipe.adapters — 阶段适配器协议与 9 阶段实现（v2）。

协议：每个适配器实现 plan(ctx) / inputs(ctx) / run(ctx) / check(ctx) / repair(ctx, err)。
状态语义（v2）：
- run()/check() 返回 passed / waiting_for_agent / waiting_for_human；
- StageError.cls: transient（退避重试）/ permanent（需改内容或配置）/ agent（等 agent）/ human（等人工）；
- 执行器负责命令、骨架和证据核验。技能由上层编排调用，人审与交接未完成时停止下游。
- 阶段级技能凭据在 runner 中用 receipts.verify_stage() 验证（替换旧的字符串匹配）。
"""
from __future__ import annotations
import glob as globmod
import json, os, re, shutil, subprocess, time
import sys
from pathlib import Path

from . import registry, receipts, handoff
from . import schemas as _schemas
from .util import atomic_write_text, atomic_write_json, env_summary, sha256_file, utcnow
from .state import RunState

VERSION = "2.0.0"


def ensure_stage_handoffs(ctx: RuntimeCtx, stage: str) -> list:
    """按 contracts.yaml handoff_plan 创建该阶段全部子智能体 handoff 信封。
    已存在（同名）的信封跳过 —— 幂等。返回 handoff_id 列表。"""
    plan = handoff.stage_plan(ctx, stage)
    cache = {}
    for h in plan.values():
        hid = h["handoff_id"]
        try:
            handoff.get_state(ctx, hid)
        except (FileNotFoundError, ValueError, KeyError):
            handoff.create(ctx, hid, h["role"], stage, h["task"], h["input_paths"], cache=cache)
    return [h["handoff_id"] for h in plan.values()]


def stage_handoffs_passed(ctx: RuntimeCtx, stage: str) -> tuple[bool, list]:
    """按 depends_on 拓扑序检查：每个 handoff 自身 passed 且其依赖也 passed。返回 (all_passed, 问题列表)。"""
    states, issues = handoff.stage_status(ctx, stage)
    bad = []
    for h in handoff.stage_plan(ctx, stage).values():
        role = h["role"]
        state = states.get(role, "missing")
        if state == "passed":
            continue
        # 依赖尚未 passed 的 handoff 标 blocked_by —— 编排方据此决定分派顺序
        unmet = [d for d in (h.get("depends_on") or []) if states.get(d) != "passed"]
        reason = f"（{issues[role][0]}）" if role in issues else ""
        bad.append(f"{role}=blocked_by({', '.join(unmet)})" if unmet else f"{role}={state}{reason}")
    return (not bad), bad

class StageError(Exception):
    def __init__(self, cls: str, message: str):
        super().__init__(message)
        self.cls = cls      # transient | permanent | agent | human
        self.message = message

class RuntimeCtx:
    def __init__(self, root: str, run_dir: str, cfg: dict, rs: RunState):
        self.root = root
        self.run_dir = run_dir
        self.cfg = cfg
        self.rs = rs
        self.publish_confirmed = False  # 单次命令授权，不从磁盘状态恢复

    def out(self, *parts) -> str:
        return os.path.join(self.run_dir, *parts)

    def tool(self, *parts) -> str:
        return os.path.join(self.root, *parts)

class StageResult:
    def __init__(self, status: str, data: dict | None = None, error: StageError | None = None):
        self.status = status    # passed | waiting_for_agent | waiting_for_human | failed
        self.data = data or {}
        self.error = error

def _write(ctx: RuntimeCtx, relpath: str, text: str) -> str:
    p = ctx.out(relpath)
    atomic_write_text(p, text)
    return p

def _read(ctx: RuntimeCtx, relpath: str) -> str | None:
    p = ctx.out(relpath)
    return Path(p).read_text(encoding="utf-8") if os.path.exists(p) else None

class Adapter:
    name = "base"
    inputs_spec: list = []

    def plan(self, ctx: RuntimeCtx) -> dict:
        return {"stage": self.name}

    def inputs(self, ctx: RuntimeCtx) -> list:
        return list(self.inputs_spec)

    def run(self, ctx: RuntimeCtx) -> StageResult:
        raise NotImplementedError

    def check(self, ctx: RuntimeCtx) -> StageResult:
        return StageResult("passed")

    def repair(self, ctx: RuntimeCtx, err: StageError) -> StageResult:
        return StageResult("failed", error=StageError("permanent", f"{self.name}: 无修复策略: {err.message}"))

    def for_target(self, ctx: RuntimeCtx) -> bool:
        return self.name in registry.target_stages(ctx.rs.data["target"])

# ════════════════ intake ════════════════
class IntakeAdapter(Adapter):
    name = "intake"
    def run(self, ctx: RuntimeCtx) -> StageResult:
        p = ctx.out("0-brief/design-intake.md")
        if os.path.exists(p):
            return StageResult("passed", {"source": "existing"})
        if ctx.cfg.get("mode") != "auto":
            raise StageError("agent", "mode!=auto：设计访谈需人工回答；用 AskUserQuestion 或手写 design-intake.md")
        d = ctx.cfg["defaults"]
        rp = ctx.cfg["reader_profile"]
        assums = [
            f"- 视觉语言: {d['visual_language']}（默认）",
            f"- 主色: {d['accent']}（默认）",
            f"- 运动性格: {d['motion']}（默认）",
            f"- 旁白: {d['voice']}（默认）",
            f"- 时长: {d['duration']}（默认）",
            f"- 画幅: {d['aspect']}（默认）",
            f"- 受众: {ctx.cfg.get('audience')}（默认）",
            f"- 阅读画像: math={rp.get('math','basic')}, hands_on={rp.get('hands_on','basic')}（默认）",
        ]
        text = (f"# 设计访谈（auto 模式自动生成）\n\n"
                f"> 来源: paperpipe intake @ {VERSION}；所有假设来自 paperpipe.yaml defaults，可手工修订后重跑。\n\n"
                f"## 一句话风格内核\n以 {d['visual_language']} 为基调，用 {d['accent']} 强调重点，"
                f"采用 {d['motion']} 动效解释机制。\n\n"
                f"## 选择\n" + "\n".join(assums) + "\n\n## 与上一版差异\n（首次运行，无）\n")
        p = _write(ctx, "0-brief/design-intake.md", text)
        ctx.rs.register_artifact("intake", p, "design")
        # 明确默认假设路径也落 receipt（触发条件"有视频目标"的可验证凭据）
        receipts.write_skill_receipt(ctx, "intake", "design-intake", "video_target",
                                     ["0-brief/design-intake.md"], agent_id="paperpipe-auto",
                                     note="用户不在线：defaults 显式假设（见文件逐项'默认'标注）")
        return StageResult("passed", {"auto_assumptions": len(assums)})

    def check(self, ctx: RuntimeCtx) -> StageResult:
        txt = _read(ctx, "0-brief/design-intake.md")
        if not txt:
            return StageResult("failed", error=StageError("permanent", "design-intake.md 缺失"))
        probs = _schemas.validate_text("design-intake.md", txt)
        if probs:
            return StageResult("waiting_for_human",
                               error=StageError("human", "design-intake 谓词未过: " + "; ".join(probs)))
        return StageResult("passed")

# ════════════════ brief ════════════════
class BriefAdapter(Adapter):
    name = "brief"
    inputs_spec = ["0-brief/design-intake.md"]
    def run(self, ctx: RuntimeCtx) -> StageResult:
        p = ctx.out("0-brief/brief.md")
        if os.path.exists(p):
            return StageResult("passed", {"source": "existing"})
        d = ctx.cfg["defaults"]
        forbid = ["深色底居中大字当默认页", "无动机粒子爆炸", "匀速运动",
                  "3D 上叠长文", "AI 套话（赋能/助力/引领）", "截断坐标轴不标注"]
        from xml.sax.saxutils import escape
        design = ctx.cfg.get("design") or {}
        forbid = design.get("forbidden", forbid)
        subject = ctx.rs.data.get("title") or design.get("title") or ctx.rs.data["source"]
        style = " / ".join(str(d[k]) for k in ("visual_language", "accent", "motion", "voice"))
        text = (f'<brief schema="paperpipe-brief/1">\n  <role>论文讲解动画导演</role>\n'
                f'  <subject>{escape(str(subject))}</subject>\n'
                f'  <audience>{escape(str(ctx.cfg.get("audience")))}</audience>\n'
                f'  <duration>{escape(str(d["duration"]))}</duration>\n  <style>{escape(style)}</style>\n'
                f'  <forbidden>\n' + "\n".join(f"    - {escape(str(x))}" for x in forbid) +
                '\n  </forbidden>\n  <storyboard>TODO 按 prompt-forge 写明三套方案的取舍和分镜</storyboard>\n'
                f'  <tech>route={escape(str(ctx.cfg.get("route")))}</tech>\n  <pitfalls>字幕与音频同源；三区隔离；单镜头一个点</pitfalls>\n'
                '  <acceptance>\n    - 开头能否看出要解释的问题？\n    - 关键标签是否清晰且没有遮挡？\n'
                '    - 数值、坐标轴和原文是否一致？\n    - 每次运镜是否帮助观众定位变化？\n'
                '    - 字幕与讲解是否逐句同步？\n    - 输出规格和布局检查是否通过？\n  </acceptance>\n</brief>\n')
        p = _write(ctx, "0-brief/brief.md", text)
        ctx.rs.register_artifact("brief", p, "brief")
        return StageResult("waiting_for_agent", error=StageError(
            "agent", "请按 prompt-forge 完成三套方案取舍与分镜，定稿后登记 receipt brief prompt-forge --output 0-brief/brief.md"))

    def check(self, ctx: RuntimeCtx) -> StageResult:
        txt = _read(ctx, "0-brief/brief.md") or ""
        if "<acceptance>" not in txt:
            return StageResult("failed", error=StageError("permanent", "brief 缺 <acceptance>"))
        probs = _schemas.validate_text("brief.md", txt)
        if probs:
            return StageResult("waiting_for_agent",
                               error=StageError("agent", "brief 谓词未过（修后 resume）: " + "; ".join(probs)))
        tprobs = receipts.verify_triggered_acceptance(ctx, "brief")
        if tprobs:
            return StageResult("waiting_for_agent",
                               error=StageError("agent", "brief 落点谓词未过（修后 resume）: " + "; ".join(tprobs)))
        return StageResult("passed")

# ════════════════ acquire ════════════════
class AcquireAdapter(Adapter):
    name = "acquire"

    def plan(self, ctx: RuntimeCtx) -> dict:
        from .util import source_kind
        return {"stage": self.name, "kind": source_kind(ctx.rs.data["source"])}
    def run(self, ctx: RuntimeCtx) -> StageResult:
        plan = self.plan(ctx)
        src = ctx.rs.data["source"]
        dst_dir = ctx.out("paper_src")
        os.makedirs(dst_dir, exist_ok=True)
        if plan["kind"] == "arxiv":
            skill = "paper-download-arxiv-paper-source"
            root = Path(ctx.root)
            skills = root / ".zcode/skills" if (root / ".zcode/skills").is_dir() else root / "skills"
            script = skills / skill / "scripts/download_source.py"
            if not script.is_file():
                raise StageError("permanent", f"缺少源码获取脚本: {script}")
            cmd = [sys.executable, "-X", "utf8", str(script), src, "--output", ctx.run_dir]
            result = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=180)
            note = (result.stderr or result.stdout).strip()[-600:]
            if result.returncode:
                receipts.write_tool_receipt(ctx, "acquire", "arxiv-download", cmd, result.returncode, note=note)
                cls = "transient" if "download failed" in note else "permanent"
                raise StageError(cls, f"arXiv 源码获取失败: {note}")
            root_src = Path(dst_dir)
            if "TEX_SOURCES:" in result.stdout:
                sources = sorted(root_src.rglob("*.tex"))
            else:
                # 单文件提交由脚本放在 output 根下。只采用本次明确报告的结果。
                ext = ".pdf" if "PDF_ONLY:" in result.stdout else ".tex"
                single = Path(ctx.run_dir) / f"arXiv-{src}{ext}"
                if str(single) not in result.stdout or not single.is_file():
                    raise StageError("permanent", "arXiv 下载结果未指明可用的 TeX 或 PDF")
                sources = [root_src / single.name]
                shutil.copy2(single, sources[0])
            if not sources or any(not p.stat().st_size for p in sources):
                raise StageError("permanent", "arXiv 下载完成，但缺少有效的 TeX 或 PDF 文件")
            outputs = [_rel(ctx, p) for p in sources]
            receipts.write_tool_receipt(ctx, "acquire", "arxiv-download", cmd, 0,
                                        output_paths=outputs, note=note)
            receipts.write_skill_receipt(ctx, "acquire", skill, "arxiv_input", outputs,
                                         agent_id="paperpipe-auto", note="已执行 download_source.py 并核对输出")
            meta = _write(ctx, "paper_src/arxiv_meta.json", json.dumps({
                "id": src, "abs": f"https://arxiv.org/abs/{src}", "sources": outputs,
                "pdf": outputs[0] if outputs[0].endswith(".pdf") else None}, ensure_ascii=False))
            ctx.rs.register_artifact("acquire", meta, "meta")
            return StageResult("passed", {"kind": "arxiv", "sources": outputs})
        from .util import source_files, sha256_file, safe_rel_path
        files = source_files(src)
        if not files:
            raise StageError("permanent", f"source 不存在或没有可用文件: {src}")
        data = ctx.rs.stage("acquire")["data"]
        previous = data.get("source_files", {})
        current = {}
        copies, obsolete = [], []
        for rel, path in files.items():
            dest = os.path.join(dst_dir, safe_rel_path(dst_dir, rel))
            digest = sha256_file(path)
            current[rel] = digest
            if os.path.exists(dest):
                old = sha256_file(dest)
                if old == digest:
                    continue
                if old != previous.get(rel):
                    raise StageError("human", f"paper_src/{rel} 有本地修改，先备份或合并再续跑")
            copies.append((path, dest))
        for rel in previous.keys() - current.keys():
            dest = os.path.join(dst_dir, safe_rel_path(dst_dir, rel))
            if os.path.isfile(dest):
                if sha256_file(dest) != previous[rel]:
                    raise StageError("human", f"源文件已移除，paper_src/{rel} 有本地修改，请先确认保留位置")
                obsolete.append(dest)
        # 全部冲突检查完成后才改工作副本。中断不能把半份文件留在正式路径。
        import tempfile
        for path, dest in copies:
            folder = os.path.dirname(dest)
            os.makedirs(folder, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=folder, suffix=".partial")
            os.close(fd)
            try:
                shutil.copy2(path, tmp)
                os.replace(tmp, dest)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
        for dest in obsolete:
            os.unlink(dest)  # 仅清理已由本阶段复制、哈希未变的副本
        data["source_files"] = current
        if os.path.isfile(src):
            ctx.rs.register_artifact("acquire", os.path.join(dst_dir, os.path.basename(src)), "paper-pdf")
        return StageResult("passed", {"kind": plan["kind"], "files": len(current)})
    def check(self, ctx: RuntimeCtx) -> StageResult:
        d = ctx.out("paper_src")
        if not os.path.isdir(d) or not any(files for _, _, files in os.walk(d)):
            return StageResult("failed", error=StageError("permanent", "paper_src 为空"))
        from .util import sha256_file
        for rel, digest in ctx.rs.stage("acquire")["data"].get("source_files", {}).items():
            path = os.path.join(d, rel)
            if not os.path.isfile(path) or sha256_file(path) != digest:
                return StageResult("waiting_for_human", error=StageError("human", f"源文件副本已变更: {rel}"))
        return StageResult("passed")

def _rel(ctx, p: str) -> str:
    return os.path.relpath(os.path.realpath(p), os.path.realpath(ctx.run_dir)).replace("\\", "/")

def _final_mp4(ctx: RuntimeCtx) -> str | None:
    """成片路径解析（Round 4 统一双路径）：5-video-final/final.mp4 为主（交付与发布路径），
    4-video/final.mp4 兼容旧 run。qa/render/publish 三处共用，不再各查各的。"""
    p5 = ctx.out("5-video-final", "final.mp4")
    if os.path.exists(p5):
        return p5
    p4 = ctx.out("4-video", "final.mp4")
    return p4 if os.path.exists(p4) else None

def _blender_frame_problems(ctx: RuntimeCtx) -> list:
    """Blender 帧序列确定性检查（render machine_gate"确定性且无丢帧"的机器化）：
    逐章 frame_NNNN.png 必须连续——丢帧 = 不确定性渲染，混入成片就是硬伤。"""
    problems = []
    bdir = ctx.out("4-video", "blender")
    spec = ctx.out("3-figures/enriched_spec.json")
    required = set()
    if os.path.isfile(spec):
        try:
            with open(spec, encoding="utf-8") as f:
                scenes = json.load(f)["enriched_scenes"]
            required = {sc["chapter"] for sc in scenes if sc.get("physics_sim") is True}
        except (ValueError, KeyError, TypeError, AttributeError):
            return ["enriched_spec.json 无法核对物理模拟声明"]
    for chapter in required:
        if type(chapter) is not int or chapter < 0:
            problems.append(f"物理模拟章节编号非法: {chapter}")
            continue
        names = (f"ch{chapter:02d}", f"ch{chapter}", f"{chapter:02d}", str(chapter))
        if not any(globmod.glob(os.path.join(bdir, d, "frame_*.png")) for d in names):
            problems.append(f"ch{chapter:02d} 已声明 physics_sim，但缺对应 Blender 帧序列")
    if not os.path.isdir(bdir):
        return problems
    for ch in sorted(os.listdir(bdir)):
        cdir = os.path.join(bdir, ch)
        if not os.path.isdir(cdir):
            continue
        frames = sorted(f for f in os.listdir(cdir) if f.lower().endswith(".png"))
        if not frames:
            continue
        nums, badname = [], False
        for f in frames:
            path = os.path.join(cdir, f)
            if not os.path.isfile(path) or not os.path.getsize(path):
                problems.append(f"blender/{ch}: 空帧或非文件 {f}")
            m = re.fullmatch(r"frame_(\d{4,})\.png", f, re.I)
            if not m:
                badname = True
                continue
            nums.append(int(m.group(1)))
        if badname:
            problems.append(f"blender/{ch}: 帧文件名不合 frame_NNNN.png 约定（确定性序列）")
            continue
        nums.sort()
        gaps = int(nums[0] not in (0, 1)) + sum(1 for a, b in zip(nums, nums[1:]) if b != a + 1)
        if gaps:
            problems.append(f"blender/{ch}: 帧序列丢帧 {gaps} 处（{nums[0]}..{nums[-1]} 应连续；"
                            "物理模拟须 bake 后确定性输出）")
    return problems

def _has_blender_frames(ctx: RuntimeCtx) -> bool:
    bdir = ctx.out("4-video", "blender")
    if not os.path.isdir(bdir):
        return False
    for c in os.listdir(bdir):
        cdir = os.path.join(bdir, c)
        if os.path.isdir(cdir) and any(f.lower().endswith(".png") for f in os.listdir(cdir)):
            return True
    return False

def _loudnorm_args(ln: dict) -> str:
    """loudnorm 滤镜参数串（Round 13）：I/TP 必须为负——配置写成正数时自动取负，
    非数值（如 "-14.3" 字符串）原样使用。"""
    I, TP, LRA = ln.get("I", -16), ln.get("TP", -1.5), ln.get("LRA", 11)
    if isinstance(I, (int, float)) and not isinstance(I, bool):
        I = -abs(I)
    if isinstance(TP, (int, float)) and not isinstance(TP, bool):
        TP = -abs(TP)
    return f"I={I}:TP={TP}:LRA={LRA}"

def _post_audio(ctx: RuntimeCtx, ff: str) -> str:
    """渲染后音频后处理（执行器真实执行——此前 final.mp4 无生产者，check() 引用的
    encode_final.py 并不存在）：① audio_master.wav = loudnorm 母带（QA 响度以 WAV 为基准）；
    ② remux 出 5-video-final/final.mp4（视频流直拷 + aac 192k + faststart）。
    无音轨 → StageError(agent)。返回 final 相对 run 目录路径。"""
    import time as _t
    raw = ctx.out("4-video", "render-raw.mp4")
    master = ctx.out("4-video", "audio_master.wav")
    final = ctx.out("5-video-final", "final.mp4")
    os.makedirs(os.path.dirname(final), exist_ok=True)
    env = env_summary(ctx.root)
    fp = env["ffprobe"]
    if fp == "MISSING":
        raise StageError("permanent", "找不到 ffprobe（音频后处理必需）")
    r = subprocess.run([fp, "-v", "error", "-select_streams", "a", "-show_entries",
                        "stream=codec_type", "-of", "csv=p=0", raw],
                       capture_output=True, text=True, timeout=120)
    if r.returncode != 0 or not r.stdout.strip():
        raise StageError("agent", "render-raw.mp4 无音轨（讲解片必须有音轨——TTS/BGM 未合入就渲了？）")
    ln = (ctx.cfg.get("render") or {}).get("loudnorm") or {}
    cmd1 = [ff, "-y", "-i", raw, "-vn", "-af", f"loudnorm={_loudnorm_args(ln)}", "-ar", "48000", master]
    t0 = _t.time()
    r1 = subprocess.run(cmd1, capture_output=True, text=True, timeout=3600)
    receipts.write_tool_receipt(ctx, "render", "ffmpeg-loudnorm", cmd1, r1.returncode,
                                seconds=round(_t.time() - t0, 1), output_paths=["4-video/audio_master.wav"],
                                note=(r1.stderr or "")[-300:])
    if r1.returncode != 0:
        raise StageError("transient", f"audio_master 母带失败({r1.returncode}): {(r1.stderr or '')[-400:]}")
    if not os.path.exists(master):
        raise StageError("permanent", "母带命令成功但 4-video/audio_master.wav 缺失")
    cmd2 = [ff, "-y", "-i", raw, "-i", master, "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", final]
    t0 = _t.time()
    r2 = subprocess.run(cmd2, capture_output=True, text=True, timeout=3600)
    receipts.write_tool_receipt(ctx, "render", "remux", cmd2, r2.returncode,
                                seconds=round(_t.time() - t0, 1), output_paths=["5-video-final/final.mp4"],
                                note=(r2.stderr or "")[-300:])
    if r2.returncode != 0:
        raise StageError("transient", f"remux 失败({r2.returncode}): {(r2.stderr or '')[-400:]}")
    if not os.path.exists(final):
        raise StageError("permanent", "remux 成功但 5-video-final/final.mp4 缺失")
    ctx.rs.register_artifact("render", master, "audio-master")
    ctx.rs.register_artifact("render", final, "video-final")
    return os.path.relpath(final, ctx.run_dir).replace("\\", "/")

# ════════════════ xray（waiting_for_agent：骨架 + handoff → agent 补全） ════════════════
class XrayAdapter(Adapter):
    name = "xray"
    inputs_spec = ["paper_src/**"]
    def run(self, ctx: RuntimeCtx) -> StageResult:
        p = ctx.out("2-xray/deep-read.md")
        if os.path.exists(p):
            return StageResult("passed")
        tpl = """# 深度解读（paper-xray 产物骨架）

> 由 paperpipe 生成骨架。请按 paper-xray 技能完成：还原作者思路、每个公式给可手算例子、
> 怀疑式核对数字、标注【文中有据/推断/猜测】。完成后删除本行提示，并写 paper-xray 的 skill receipt。
> 注意：这是 waiting_for_agent——本状态机不调用模型，内容由 agent/人工产出。

## 机制点（每条驱动一个图解/镜头）
1. 【文中有据】机制 A —— 它会怎么坏：…

## 可手算例子
- 例 1: …

## 数字核对
| 论文数值 | 来源 | 核对 |
|---|---|---|
"""
        _write(ctx, "2-xray/deep-read.md", tpl)
        # handoff 信封由 runner 的 ensure_stage_handoffs 统一创建（Round 4：
        # 删除带外 "-xray-researcher" 信封——命名不合 dispatch 规则、不受 gate 检查的影子信封）
        return StageResult("waiting_for_agent",
                           error=StageError("agent", "deep-read.md 为骨架（waiting_for_agent），需 agent 补全 + paper-xray receipt"))
    def check(self, ctx: RuntimeCtx) -> StageResult:
        txt = _read(ctx, "2-xray/deep-read.md") or ""
        if not txt:
            return StageResult("failed", error=StageError("permanent", "deep-read.md 缺失"))
        if "请按 paper-xray 技能完成" in txt:
            return StageResult("waiting_for_agent", error=StageError("agent", "deep-read.md 仍是骨架"))
        probs = _schemas.validate_text("deep-read.md", txt)
        if probs:
            return StageResult("waiting_for_agent", error=StageError("agent",
                               "deep-read 谓词未过（修后 resume）: " + "; ".join(probs)))
        return StageResult("passed")

# ════════════════ figures（waiting_for_agent） ════════════════
class FiguresAdapter(Adapter):
    name = "figures"
    inputs_spec = ["2-xray/deep-read.md"]
    ROUTE = [("AI/ML 模型机制", "flowchart"), ("工程系统架构", "dynamic-archify"),
             ("通用概念", "visual-explainer"), ("物理直觉", "anatomy"), ("笔记页", "scholar-notes")]
    def run(self, ctx: RuntimeCtx) -> StageResult:
        p = ctx.out("3-figures/README.md")
        if not os.path.exists(p):
            routes = "\n".join(f"- {k} → `{v}`" for k, v in self.ROUTE)
            _write(ctx, "3-figures/README.md",
                   f"# 图解路由（paperpipe figures @ {VERSION}）\n\n按内容形态选技能：\n{routes}\n\n"
                   f"每张图必须对应 deep-read.md 的一个机制点；Remotion 动效先查 wise-motion，"
                   f"HTML/CSS 动效先查 motion-lab（命中导出、缺口写 route-decision）。完成后在此登记：\n\n"
                   f"| 图 | 对应机制点 | 技能 | 产物路径 |\n|---|---|---|---|\n")
            # 登记表初版由 visual_planner handoff 产出（contracts figures handoff_plan 已声明）；
            # render 阶段 aggregator 按最终合成刷新——不再创建带外 "-figures-planner" 影子信封。
        readme = _read(ctx, "3-figures/README.md") or ""
        rows = [ln for ln in readme.splitlines()
                if ln.strip().startswith("|") and "对应机制点" not in ln and not re.match(r"^\|[\s\-|]*$", ln)]
        if not rows:
            return StageResult("waiting_for_agent",
                               error=StageError("agent", "图解登记表为空（waiting_for_agent），需 agent 产出并登记"))
        return StageResult("passed", {"figures": len(rows)})

    def check(self, ctx: RuntimeCtx) -> StageResult:
        import json as _json
        reg_ids = registry.skill_ids()
        readme = _read(ctx, "3-figures/README.md") or ""
        rows = [ln for ln in readme.splitlines()
                if ln.strip().startswith("|") and not re.match(r"^[\s\-|]*$", ln.strip())]
        rows = [ln for ln in rows if "对应机制点" not in ln]
        if not rows:
            return StageResult("waiting_for_agent", error=StageError("agent", "登记表为空（复验）"))
        cwd = (ctx.cfg.get("render") or {}).get("cwd") or "4-video/hf"
        _jcache: dict = {}
        def _json_has_chapter(rel: str, n: int) -> bool:
            """锚点真实验证：path#chNN → 该 JSON 里必须真有 chapter==NN 的条目。"""
            if rel not in _jcache:
                try:
                    _jcache[rel] = _json.loads(Path(ctx.out(rel)).read_text(encoding="utf-8"))
                except Exception:
                    _jcache[rel] = None
            data = _jcache[rel]
            if data is None:
                return False
            stack = [data]
            while stack:
                cur = stack.pop()
                if isinstance(cur, dict):
                    if cur.get("chapter") == n:
                        return True
                    stack.extend(cur.values())
                elif isinstance(cur, list):
                    stack.extend(cur)
            return False
        for ln in rows:
            cells = [c.strip() for c in ln.strip().strip("|").split("|")]
            if len(cells) >= 2 and cells[0] in ("图", "章", "ID", "No", "序号"):
                continue  # 表头行（v5 用"章"，模板用"图"——按首列标记识别）
            if len(cells) < 4:
                return StageResult("failed", error=StageError("permanent", "登记表行列数<4: " + ln[:60]))
            if not any(s in c for c in cells for s in reg_ids):
                return StageResult("failed", error=StageError("permanent", "登记表行无已注册技能: " + ln[:60]))
            # 产物格：可含多路径（· 分隔）+ 锚点（#chNN）/中文注记（…（chapter=N 组件组））
            for tok in re.split(r"\s*·\s*", cells[-1]):
                m = re.match(r"^([\w\-./\\]+?\.(?:json|md|html|js|png|mp4))"
                             r"(?:#ch(\d+)|（chapter=(\d+))?", tok)
                if not m:
                    if tok.strip():
                        return StageResult("failed", error=StageError(
                            "permanent", "登记表产物无法解析: " + tok[:60]))
                    continue
                rel, anch = m.group(1).replace("\\", "/"), (m.group(2) or m.group(3))
                if not any(os.path.exists(ctx.out(x)) for x in
                           (rel, cwd + "/" + rel, "4-video/hf/" + rel)):
                    return StageResult("failed", error=StageError("permanent", "登记表产物不存在: " + rel))
                if anch and not _json_has_chapter(rel, int(anch)):
                    return StageResult("failed", error=StageError(
                        "permanent", f"登记表锚点落空: {rel}#ch{anch}（JSON 内无 chapter=={anch} 条目）"))
        probs = []
        for rel in ("3-figures/examples_spec.json", "3-figures/dataviz_spec.json", "3-figures/enriched_spec.json"):
            fp2 = ctx.out(rel)
            if os.path.exists(fp2):
                try:
                    data = _json.loads(Path(fp2).read_text(encoding="utf-8"))
                except _json.JSONDecodeError as e:
                    probs.append(rel.split("/")[-1] + ": JSON 损坏 " + str(e)); continue
                pr = _schemas.validate_json(rel, data)
                if rel.endswith("enriched_spec.json") and any("style_ref" in x for x in pr)                         and os.path.exists(ctx.out("3-figures/style_refs.json")):
                    pr = [x for x in pr if "style_ref" not in x]  # 兼容口：style_refs.json 整体落章（v1 产物）
                probs += [rel.split("/")[-1] + ": " + x for x in pr]
        sp = ctx.out("3-figures", "shot_plan.json")
        if not os.path.exists(sp):
            probs.append("shot_plan.json 缺失（visual_planner 镜头规划层）")
        else:
            try:
                spd = _json.loads(Path(sp).read_text(encoding="utf-8"))
                probs += ["shot_plan: " + x for x in _schemas.validate_json("shot_plan.json", spd)]
                for fl in (spd.get("pacing") or {}).get("flagged") or []:
                    if isinstance(fl, dict) and not str(fl.get("decision") or "").strip():
                        probs.append("shot_plan.flagged[%s] 缺导演裁定 decision" % fl.get("chapter"))
            except _json.JSONDecodeError as e:
                probs.append("shot_plan.json: JSON 损坏 " + str(e))
        mm = ctx.out("3-figures", "model_manifest.json")
        if os.path.exists(mm):
            try:
                probs += ["manifest: " + x for x in _schemas.validate_json(
                    "model_manifest.json", _json.loads(Path(mm).read_text(encoding="utf-8")))]
            except _json.JSONDecodeError as e:
                probs.append("model_manifest.json: JSON 损坏 " + str(e))
        else:
            probs.append("model_manifest.json 缺失（model_builder 场景清单）")
        probs += _blender_frame_problems(ctx)
        cprobs = receipts.verify_chosen_artifacts(ctx, "figures")
        probs += ["触发产物: " + x for x in cprobs]
        probs += ["brief 落点: " + x for x in receipts.verify_triggered_acceptance(ctx, "figures")]
        # 资产 brief 强制门（model-asset-brief，Round 18）：manifest/规格引用的模型
        # 必须在 3-figures/asset_briefs/ 有对应 brief 且 12 字段过谓词——无描述不建模
        ab_dir = ctx.out("3-figures", "asset_briefs")
        fns = set()
        for path, field in ((mm, "scenes"), (ctx.out("3-figures/enriched_spec.json"), "enriched_scenes")):
            if not os.path.isfile(path):
                continue
            try:
                with open(path, encoding="utf-8") as f:
                    spec = json.load(f)
            except json.JSONDecodeError:
                continue  # JSON 错误已在规格验证中报告
            for sc in (spec.get(field) or []) if isinstance(spec, dict) else []:
                for obj in (sc.get("objects") or []) if isinstance(sc, dict) else []:
                    fn = obj.get("fn") if isinstance(obj, dict) else obj
                    if isinstance(fn, str) and fn.strip():
                        fns.add(fn.strip())
        for fn in sorted(fns):
            asset = re.sub(r"(Mesh|Model|V2|V3)+$", "", fn).lower() or fn.lower()
            bp = os.path.join(ab_dir, asset + ".md")
            if not os.path.exists(bp):
                probs.append(f"资产 brief 缺失: 3-figures/asset_briefs/{asset}.md"
                             f"（模型 {fn} 无建模描述——model-asset-brief 强制网关）")
            else:
                pr2 = _schemas.validate_text("asset_brief.md", Path(bp).read_text(encoding="utf-8"))
                probs += [f"资产 brief {asset}.md: " + x for x in pr2]
        # 资产注册表门（3d-asset-pipeline S5）：hf/assets/models/*.glb 必须登记 +
        # R1/R2 路线必须有许可证存证——未登记/未存证的 GLB 不进场景
        models_dir = ctx.out(cwd, "assets", "models")
        if os.path.isdir(models_dir):
            glbs = [f for f in sorted(os.listdir(models_dir)) if f.lower().endswith(".glb")]
            if glbs:
                reg_p = ctx.out("3-figures", "asset_registry.json")
                try:
                    reg = json.loads(Path(reg_p).read_text(encoding="utf-8")) if os.path.exists(reg_p) else {}
                except Exception:
                    reg = {}
                    probs.append("asset_registry.json 损坏（重写）")
                known = {a.get("name"): a for a in (reg.get("assets") or []) if isinstance(a, dict)}
                for gfn in glbs:
                    name = gfn[:-4].lower()
                    e = known.get(name)
                    if not e:
                        probs.append(f"GLB 未登记: {gfn} → asset_registry.json 缺 {name} 条目（3d-asset-pipeline S5）")
                        continue
                    if not str(e.get("license") or "").strip():
                        probs.append(f"GLB {gfn} 注册表缺 license")
                    if e.get("route") in ("R1", "R2") and not os.path.exists(
                            ctx.out(cwd, "assets", "LICENSES", name + ".md")):
                        probs.append(f"外部/AI 资产 {gfn} 缺许可证存证: assets/LICENSES/{name}.md")
                    if not str(e.get("brief") or "").strip():
                        probs.append(f"GLB {gfn} 注册表缺 brief 关联")
                # 资产层预览图门（2026-11-07，3d-asset-pipeline S4）：每个登记 GLB 必须有
                # 用户可审的转台预览图——"审批系统没起作用"修复的一半（另一半在预览工作台）
                from . import preview as _pv
                probs += _pv.asset_preview_problems(ctx)
        # 风格帧小样门机器化（Round 4，P0）：model_manifest 已产出 = 批量生成已发生——
        # 三帧风格帧必须存在且有导演过审凭据，否则"批量先于小样"静默发生
        if os.path.exists(ctx.out("3-figures", "model_manifest.json")):
            missing = [f for f in ("entity", "mechanism", "data")
                       if not os.path.exists(ctx.out("3-figures", "style_frames", f + ".png"))]
            if missing:
                probs.append("风格帧小样门缺失: 3-figures/style_frames/{" + ",".join(missing) +
                             "}.png（三帧真实渲染，导演过审后才许批量生成章节）")
            if not any(r.get("status") == "passed"
                       for r in receipts.skill_receipts(ctx, "figures", "preview-review")):
                probs.append("已到批量生成阶段但缺 preview-review 过审凭据（导演过审风格帧后写 receipt）")
        tprobs = handoff.trace_check(ctx, "figures", [
            "3-figures/examples_spec.json", "3-figures/dataviz_spec.json", "3-figures/style_refs.json",
            "3-figures/enriched_spec.json", "3-figures/shot_plan.json", "3-figures/model_manifest.json"])
        probs += ["溯源: " + x for x in tprobs]
        if probs:
            return StageResult("waiting_for_agent",
                               error=StageError("agent", "figures 产物谓词未过（修后 resume）: " + "; ".join(probs[:6])))
        return StageResult("passed")



# ════════════════ render ════════════════
def _artifact_current(ctx: RuntimeCtx, rel: str) -> bool:
    """缓存必须对应当前文件，避免 A → B → A 时拿 B 的媒体匹配 A 的历史凭据。"""
    path = ctx.out(rel)
    entry = next((a for a in ctx.rs.data["artifacts"] if a["path"] == rel), None)
    return bool(entry and os.path.isfile(path) and entry["sha256"] == sha256_file(path))


def _post_audio_current(ctx: RuntimeCtx, raw: str) -> bool:
    return all(_artifact_current(ctx, rel) and os.path.getmtime(ctx.out(rel)) >= os.path.getmtime(raw)
               for rel in ("4-video/audio_master.wav", "5-video-final/final.mp4"))


def _ensure_bgm(ctx: RuntimeCtx, ff: str, out_raw: str) -> None:
    """BGM 自动合入（round26）：hyperframes 输出纯视频——design 合同的 BGM 床
    （cfg render.bgm）在 raw 缺音轨时由执行器自动混入。缓存/非缓存两条路径
    统一走这里（此前只挂非缓存路径，重渲后的缓存复跑静默丢音轨）。"""
    bgm_rel = (ctx.cfg.get("render") or {}).get("bgm")
    if not bgm_rel:
        return
    fp = env_summary(ctx.root)["ffprobe"]
    if fp == "MISSING":
        raise StageError("permanent", "缺 ffprobe，无法判断原片是否已有音轨")
    _ar = subprocess.run([fp, "-v", "error", "-select_streams", "a", "-show_entries",
                          "stream=codec_type", "-of", "csv=p=0", out_raw],
                         capture_output=True, text=True, timeout=120)
    if _ar.returncode:
        raise StageError("permanent", f"ffprobe 读取原片失败: {_ar.stderr[-300:]}")
    if _ar.stdout.strip():
        return    # 已有音轨（TTS 已合入或此前混过）
    bgm = ctx.out(bgm_rel)
    if not os.path.isfile(bgm):
        raise StageError("agent", f"render.bgm 指向的音床缺失: {bgm_rel}（先合成 BGM）")
    _t1 = time.time()
    tmp = out_raw + ".bgm.mp4"
    # apad 只补静音，配合 -shortest 使短音床不截断视频、长音床不延长成片。
    cmd = [ff, "-y", "-i", out_raw, "-i", bgm, "-map", "0:v:0", "-map", "1:a:0",
           "-c:v", "copy", "-af", "apad", "-c:a", "aac", "-b:a", "192k",
           "-shortest", "-movflags", "+faststart", tmp]
    _m = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=1800)
    receipts.write_tool_receipt(ctx, "render", "bgm-mix", cmd, _m.returncode,
                                seconds=round(time.time() - _t1, 1),
                                note=("ok" if _m.returncode == 0 else _m.stderr[-200:])
                                + "（渲染后自动混入 BGM 床）")
    if _m.returncode != 0:
        raise StageError("transient", f"BGM 合入失败: {_m.stderr[-300:]}")
    os.replace(tmp, out_raw)


class RenderAdapter(Adapter):
    name = "render"
    def inputs(self, ctx: RuntimeCtx) -> list:
        spec = ["4-video/narration.json", "3-figures/README.md", "3-figures/enriched_spec.json",
                "3-figures/asset_registry.json", "4-video/blender/*/frame_*.png"]
        rcfg = ctx.cfg.get("render") or {}
        if not rcfg.get("composition") or rcfg.get("command") or rcfg.get("mode") == "hyperframes":
            cwd = rcfg.get("cwd") or "4-video/hf"
            spec.extend(os.path.join(cwd, p) for p in ("index.html", "compositions/**", "assets/**"))
        if rcfg.get("bgm"):
            spec.append(rcfg["bgm"])
        if rcfg.get("script"):
            spec.append("root:" + rcfg["script"])
        for g in rcfg.get("sources", []):
            # sources 原样使用：root: 前缀=工作区根相对，无前缀=运行目录相对（调用方自己定）
            spec.append(g)
        return spec
    def plan(self, ctx: RuntimeCtx) -> dict:
        rcfg = ctx.cfg.get("render") or {}
        return {"stage": self.name, "route": ctx.cfg.get("route"),
                "composition": rcfg.get("composition"), "script": rcfg.get("script")}
    def run(self, ctx: RuntimeCtx) -> StageResult:
        rcfg = ctx.cfg.get("render") or {}
        script = rcfg.get("script")
        composition = rcfg.get("composition")
        narration = ctx.out("4-video/narration.json")
        if not os.path.exists(narration):
            _write(ctx, "4-video/narration.README.md",
                   "# 渲染输入\n\n需要 agent 依据 deep-read.md 与 brief 产出：\n"
                   "1. `4-video/narration.json`（shots[].sentences[] 结构，样例见既有项目；"
                   "旁白先过 humanize-writing，产 receipt；无旁白纯音乐片也用本文件承载逐句字幕时间轴）\n"
                   "2. 在 paperpipe.yaml 配置 render.composition / render.script / render.sources"
                   "（或路线 D：render.mode=hyperframes + render.command/cwd）\n\n"
                   "就绪后重跑：`paperpipe resume` —— 渲染自动执行并按输入指纹缓存。\n")
            return StageResult("waiting_for_agent",
                               error=StageError("agent", "缺 4-video/narration.json（agent 产出 + humanize-writing receipt 后 resume 自动渲染）"))
        try:
            _nd = json.loads(Path(narration).read_text(encoding="utf-8"))
        except Exception as e:
            return StageResult("waiting_for_agent",
                               error=StageError("agent", f"narration.json 解析失败: {e}"))
        _nprobs = _schemas.validate_json("narration.json", _nd)
        if _nprobs:
            return StageResult("waiting_for_agent",
                               error=StageError("agent", "narration.json 谓词未过（体检 P1-2，修后 resume）: "
                                                + "; ".join(_nprobs[:4])))
        # 路线 D：render.mode=hyperframes —— 通用命令模式（执行器只跑命令+写 tool receipt+断言产物）
        if rcfg.get("mode") == "hyperframes" or rcfg.get("command"):
            if not rcfg.get("sources"):
                raise StageError("agent", "render.sources 未配置——指纹白名单为空会让源码改动不触发重渲（体检 C2）。"
                                         "在 paperpipe.yaml render.sources 声明合成/资产/音频/字体 glob 后 resume")
            cmd = rcfg.get("command")
            if not cmd:
                raise StageError("agent", "render.mode=hyperframes 需配置 render.command（如 npx hyperframes render -o …）")
            cwd = ctx.out(rcfg.get("cwd", ".")) if not os.path.isabs(rcfg.get("cwd", ".")) else rcfg["cwd"]
            from shutil import which
            npx = which("npx") or which("npx.cmd")
            run_cmd = [npx] + cmd[1:] if cmd[0] == "npx" and npx else cmd
            # -o/--output 相对路径按 run 目录解析（yaml 路径约定 run 相对；
            # hyperframes 按自身 cwd 解析——实测产物落到 hf/4-video/ 错层，2026-11-07）
            _rc = list(run_cmd)
            for _i, _a in enumerate(_rc):
                if _a in ("-o", "--output", "-out") and _i + 1 < len(_rc) \
                        and not os.path.isabs(_rc[_i + 1]):
                    _rc[_i + 1] = os.path.join(ctx.run_dir, _rc[_i + 1])
            run_cmd = _rc
            # 与阶段共用指纹，包含命令、配置及上游输入。只认最近一次渲染。
            from .runner import fingerprint
            out_raw = ctx.out("4-video", "render-raw.mp4")
            src_fp = fingerprint(ctx, "render")
            history = receipts.list_tool_receipts(ctx, "render", "hyperframes-render")
            cached_ok = (history and history[-1].get("status") == "passed"
                         and history[-1].get("src_fp") == src_fp
                         and _artifact_current(ctx, "4-video/render-raw.mp4"))
            from . import preview
            approved, reason = preview.gate(ctx)
            if not approved:
                suffix = "（缓存命中同门）" if cached_ok else ""
                return StageResult("waiting_for_human", error=StageError(
                    "human", f"渲染预览门未过{suffix}：{reason}。请生成预览、处理意见并由用户审核后执行 preview --confirm"))
            if cached_ok:
                # 缓存仅复用已登记的原片。母带或成片过期时补跑后处理，不补签渲染技能。
                if not _post_audio_current(ctx, out_raw):
                    ff = env_summary(ctx.root)["ffmpeg"]
                    if ff == "MISSING":
                        raise StageError("permanent", "找不到 ffmpeg（渲染后音频后处理必需）")
                    _post_audio(ctx, ff)
                return StageResult("passed", {"mode": "hyperframes", "cached": True})
            import time as _t
            t0 = _t.time()
            # 渲染子进程注入工作区捆绑的 ffmpeg/ffprobe（hyperframes 自检 PATH，
            # 系统未装时用 tools/node_modules 捆绑版——2026-11-07 渲染实测缺失被拒）
            _renv = dict(os.environ)
            _bundled = [os.path.join(ctx.root, "tools", "node_modules", pkg, "win32-x64")
                        for pkg in ("@ffmpeg-installer", "@ffprobe-installer")]
            _bundled = [p for p in _bundled if os.path.isdir(p)]
            if _bundled:
                _renv["PATH"] = os.pathsep.join(_bundled) + os.pathsep + _renv.get("PATH", "")
            prior = os.stat(out_raw) if os.path.isfile(out_raw) else None
            r = subprocess.run(run_cmd, capture_output=True, text=True, errors="replace", timeout=21600, cwd=cwd,
                               env=_renv)
            current = os.stat(out_raw) if os.path.isfile(out_raw) else None
            fresh = current and current.st_size and (not prior or current.st_mtime_ns != prior.st_mtime_ns
                                                       or current.st_ino != prior.st_ino or current.st_size != prior.st_size)
            receipts.write_tool_receipt(ctx, "render", "hyperframes-render", run_cmd, r.returncode,
                                        seconds=round(_t.time() - t0, 1), note=(r.stderr or "")[-300:],
                                        extra={"src_fp": src_fp if fresh else None})
            if r.returncode != 0:
                raise StageError("transient", f"hyperframes 渲染失败({r.returncode}): {(r.stderr or r.stdout or '')[-600:]}")
            if not fresh:
                raise StageError("permanent", "渲染命令成功但 4-video/render-raw.mp4 缺失或未更新")
            ff = env_summary(ctx.root)["ffmpeg"]
            if ff == "MISSING":
                raise StageError("permanent", "找不到 ffmpeg（渲染后音频后处理必需）")
            _ensure_bgm(ctx, ff, out_raw)
            ctx.rs.register_artifact("render", out_raw, "video-raw")
            receipts.write_skill_receipt(ctx, "render", "hyperframes", "route_render",
                                         [os.path.relpath(out_raw, ctx.run_dir).replace("\\", "/")],
                                         input_paths=["4-video/narration.json"], agent_id="paperpipe-auto",
                                         note="路线 D 渲染由执行器真实执行（tool receipt: hyperframes-render）")
            final_rel = _post_audio(ctx, ff)
            return StageResult("passed", {"mode": "hyperframes", "cwd": rcfg.get("cwd"), "final": final_rel})
        if not script or not os.path.exists(os.path.join(ctx.root, script) if not os.path.isabs(script) else script):
            raise StageError("agent", f"render.script 未配置或不存在（拒绝拿示例工程代跑）：{script}")
        if not composition:
            raise StageError("agent", "render.composition 未配置（Remotion 合成 ID）")
        if not rcfg.get("sources"):
            # Round 16：remotion 路线同样强制指纹白名单——否则改 Remotion 工程源码不触发重渲（体检 C2）
            raise StageError("agent", "render.sources 未配置——指纹白名单为空会让源码改动不触发重渲（体检 C2）。"
                                     "在 paperpipe.yaml render.sources 声明 remotion-studio 源码 glob 后 resume")
        script_path = script if os.path.isabs(script) else os.path.join(ctx.root, script)
        studio = ctx.tool(*(rcfg.get("studio", "remotion-studio").split("/")))
        cmds = []
        from shutil import which
        npx = which("npx") or which("npx.cmd")
        def run_cmd(cmd, timeout=3600, cwd=None, tool=""):
            if cmd and cmd[0] == "npx" and npx:
                cmd = [npx] + cmd[1:]
            cmds.append(" ".join(cmd))
            ctx.rs.stage("render")["commands"] = cmds
            ctx.rs.save()
            import time as _t
            t0 = _t.time()
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd or ctx.root)
            receipts.write_tool_receipt(ctx, "render", tool or os.path.basename(cmd[0]), cmd, r.returncode,
                                        seconds=round(_t.time() - t0, 1),
                                        note=(r.stderr or "")[-300:])
            if r.returncode != 0:
                raise StageError("transient", f"命令失败({r.returncode}): {' '.join(cmd)}\n{r.stderr[-800:]}")
        # 渲染前人工预览门（Round 4：两条路线同门——此前 Remotion 路线绕过预览门直渲）
        from . import preview as _prev
        pok, preason = _prev.gate(ctx)
        if not pok:
            return StageResult(
                "waiting_for_human",
                error=StageError(
                    "human",
                    "渲染预览门未过（渲染前人工预览 P0，Remotion 路线同样强制）：" + preason +
                    "。流程：python -m paperpipe preview → 用户逐章审看 → revise add → 修复 → "
                    "revise resolve → preview --confirm 过审"))
        # 1) TTS + 时间轴（脚本自带重试与 mp3 级缓存）
        run_cmd(["uv", "run", "--no-project", "--with", "edge-tts", "python", script_path], tool="tts-build")
        # 2) 渲染
        out_raw = ctx.out("4-video", "render-raw.mp4")
        run_cmd(["npx", "remotion", "render", composition, os.path.relpath(out_raw, studio), "--log=error"],
                timeout=14400, cwd=studio, tool="remotion-render")
        if not os.path.exists(out_raw):
            raise StageError("permanent", "渲染命令成功但产物缺失")
        ff = env_summary(ctx.root)["ffmpeg"]
        if ff == "MISSING":
            raise StageError("permanent", "找不到 ffmpeg（渲染后音频后处理必需）")
        _ensure_bgm(ctx, ff, out_raw)
        ctx.rs.register_artifact("render", out_raw, "video-raw")
        final_rel = _post_audio(ctx, ff)
        receipts.write_skill_receipt(ctx, "render", "remotion-video", "route_render",
                                     [os.path.relpath(out_raw, ctx.run_dir).replace("\\", "/")],
                                     input_paths=["4-video/narration.json"], agent_id="paperpipe-auto",
                                     note="路线 C 渲染由执行器真实执行（tool receipt: remotion-render + remux）")
        return StageResult("passed", {"composition": composition, "final": final_rel})
    def check(self, ctx: RuntimeCtx) -> StageResult:
        raw = ctx.out("4-video", "render-raw.mp4")
        final = _final_mp4(ctx)
        narr = ctx.out("4-video", "narration.json")
        probs = _blender_frame_problems(ctx)
        if _has_blender_frames(ctx) and not any(
                rc.get("status") == "passed" for rc in receipts.list_tool_receipts(ctx, "render", "remux")):
            probs.append("混合管线（4-video/blender 帧序列）缺 remux tool receipt——"
                         "帧序列必须以视频层 remux 合入 final.mp4（执行器后处理自动写）")
        if probs:
            return StageResult("waiting_for_agent",
                               error=StageError("agent", "render 复验未过（修后 resume）: " + "; ".join(probs)))
        if not final:
            if not os.path.exists(narr):
                return StageResult("waiting_for_agent", error=StageError("agent", "等待 4-video/narration.json"))
            if os.path.exists(raw):
                return StageResult("waiting_for_agent", error=StageError(
                    "agent", "raw 已渲，缺 final.mp4——resume 重跑 render：执行器自动 audio_master+remux 出 final.mp4"))
            return StageResult("waiting_for_agent",
                               error=StageError("agent", "narration 就绪但尚未渲染（resume 继续或配置 render.composition）"))
        # Round 26：final 新鲜度断言——final 必须不旧于 raw（重渲/重混 BGM 后旧 final 不得
        # 借阶段缓存蒙混；runner 缓存命中走 check()，在此拦下并降级重跑后处理）
        if os.path.exists(raw) and os.path.getmtime(final) < os.path.getmtime(raw):
            return StageResult("waiting_for_agent", error=StageError(
                "agent", "final.mp4 落后于 render-raw.mp4（重渲/重混 BGM 后未重新母带+remux）"
                         "——resume 重跑 render，执行器自动补齐 audio_master+remux"))
        from . import preview
        approved, reason = preview.gate(ctx)
        if not approved:
            return StageResult("waiting_for_human", error=StageError("human", "渲染预览门未过：" + reason))
        if not _artifact_current(ctx, "4-video/render-raw.mp4") or not _post_audio_current(ctx, raw):
            return StageResult("waiting_for_agent", error=StageError(
                "agent", "原片、母带或成片缺失/已改变，请 resume 重建并复验"))
        return StageResult("passed")

# ════════════════ qa（硬校验：任何不达标 → failed_permanent） ════════════════
def _layout_audit_path(ctx: RuntimeCtx) -> str:
    """复用同一个报告选择规则，保证 QA 指纹覆盖实际读取的布局证据。"""
    primary = "5-video-final/layout_audit.json"
    cwd = (ctx.cfg.get("render") or {}).get("cwd")
    if os.path.exists(ctx.out(primary)) or not cwd:
        return primary
    checks = os.path.join(cwd, ".hyperframes", "artifacts", "checks")
    if not os.path.isdir(ctx.out(checks)):
        return primary
    return max((os.path.join(checks, name) for name in os.listdir(ctx.out(checks))
                if name.endswith(".json")), default=primary,
               key=lambda rel: (os.stat(ctx.out(rel)).st_mtime_ns, rel))


def _layout_errors(path: str) -> list[str]:
    """HyperFrames 在浏览器被跳过时也会给出 ok=true 和空 findings。"""
    with open(path, encoding="utf-8-sig") as f:
        audit = json.load(f)
    layout = audit.get("layout") if isinstance(audit, dict) else None
    if not isinstance(layout, dict) or audit.get("browserSkipped") or layout.get("enabled") is False:
        raise ValueError("缺 layout 段或未运行布局检查")
    findings = layout.get("findings")
    if not isinstance(findings, list) or not all(
        isinstance(item, dict) and item.get("severity") in ("error", "warning", "info")
        for item in findings
    ):
        raise ValueError("layout.findings 格式无效")
    count = layout.get("errorCount", 0)
    if type(count) is not int or count < 0 or type(layout.get("ok", True)) is not bool:
        raise ValueError("layout.errorCount 或 layout.ok 格式无效")
    errors = [str(item.get("message") or item.get("code") or "error")
              for item in findings if item["severity"] == "error"]
    if count > len(errors) or (layout.get("ok") is False and not errors):
        errors.append(f"布局审计未过（ok={layout.get('ok')}, errorCount={count}）")
    return errors


class QaAdapter(Adapter):
    name = "qa"
    inputs_spec = ["5-video-final/final.mp4", "4-video/final.mp4", "4-video/audio_master.wav"]

    def inputs(self, ctx: RuntimeCtx) -> list:
        return [*self.inputs_spec, _layout_audit_path(ctx)]

    def _technical_report_current(self, ctx: RuntimeCtx) -> bool:
        """内容验收等待期间可复用技术报告。只有命令、凭据与当前输入都齐备时复用。"""
        path = "5-video-final/qa_report.json"
        if not _artifact_current(ctx, path):
            return False
        proof = receipts.skill_receipts(ctx, "qa", "video-qa-frameproof")
        if (not proof or proof[-1].get("status") != "passed"
                or proof[-1].get("output_hashes", {}).get(path) != sha256_file(ctx.out(path))):
            return False
        for tool in ("ffprobe", "ffmpeg-loudness", "ffmpeg-frames"):
            history = receipts.list_tool_receipts(ctx, "qa", tool)
            if not history or history[-1].get("status") != "passed":
                return False
        try:
            with open(ctx.out(path), encoding="utf-8") as f:
                report = json.load(f)
            master = ctx.out("4-video/audio_master.wav")
            final = _final_mp4(ctx)
            return bool(isinstance(report, dict) and report.get("issues") == [] and final
                        and report.get("expect") == (ctx.cfg.get("qa") or {}).get("expect", {})
                        and report.get("layout_audit", {}).get("sha256") == sha256_file(ctx.out(_layout_audit_path(ctx)))
                        and report.get("master_sha256") == (sha256_file(master) if os.path.isfile(master) else None)
                        and report.get("final_sha256") == sha256_file(final))
        except (OSError, ValueError, AttributeError):
            return False

    def run(self, ctx: RuntimeCtx) -> StageResult:
        final = _final_mp4(ctx)
        if not final:
            return StageResult("waiting_for_agent", error=StageError(
                "agent", "缺 final.mp4（先完成渲染+编码——resume render：执行器自动 audio_master+remux）"))
        if self._technical_report_current(ctx):
            return self._content_result(ctx)
        env = env_summary(ctx.root)
        ff, fp = env["ffmpeg"], env["ffprobe"]
        if ff == "MISSING" or fp == "MISSING":
            raise StageError("permanent", "找不到 ffmpeg/ffprobe")
        issues = []
        probe_cmd = [fp, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", final]
        r = subprocess.run(probe_cmd, capture_output=True, text=True, errors="replace", timeout=120)
        if r.returncode != 0:
            issues.append(f"ffprobe 失败(退出码 {r.returncode})：文件损坏或非媒体")
        try:
            info = json.loads(r.stdout or "{}") if r.returncode == 0 else {}
        except ValueError:
            info = {}
            issues.append("ffprobe 输出不是合法 JSON")
        streams = info.get("streams", [])
        v = next((s for s in streams if s.get("codec_type") == "video"), None)
        a = next((s for s in streams if s.get("codec_type") == "audio"), None)
        if v is None: issues.append("缺视频流")
        if a is None: issues.append("缺音轨（讲解片必须有音轨）")
        fmt = info.get("format", {})
        try:
            dur = float(fmt.get("duration", 0))
            if dur <= 0: issues.append(f"时长异常: {dur}")
        except (TypeError, ValueError):
            issues.append("时长不可解析")
        expect = (ctx.cfg.get("qa") or {}).get("expect", {})
        if v:
            if v.get("codec_name") != "h264": issues.append(f"视频编码 {v.get('codec_name')} != h264")
            if v.get("pix_fmt") != "yuv420p": issues.append(f"像素格式 {v.get('pix_fmt')} != yuv420p")
            for key, exp in (("width", expect.get("width", 1920)), ("height", expect.get("height", 1080))):
                if int(v.get(key, 0) or 0) != exp: issues.append(f"{key}={v.get(key)} != {exp}")
            rate = v.get("avg_frame_rate", "0/1")
            try:
                num, den = rate.split("/"); fps = float(num) / float(den or 1)
                if abs(fps - float(expect.get("fps", 30))) > 0.5: issues.append(f"帧率 {fps:.2f} != {expect.get('fps', 30)}")
            except Exception:
                issues.append(f"帧率不可解析: {rate}")
        if a:
            if a.get("codec_name") != "aac": issues.append(f"音频编码 {a.get('codec_name')} != aac")
            if str(a.get("sample_rate")) not in ("48000", "44100"): issues.append(f"采样率 {a.get('sample_rate')} 异常")
        with open(final, "rb") as f:
            head = f.read(300000)
        faststart = 0 <= head.find(b"moov") < (head.find(b"mdat") if b"mdat" in head else 1 << 60)
        if not faststart: issues.append("faststart 不达标（moov 不在 mdat 前）")
        # 响度/TP 以音频母带（WAV）为基准 —— 转码器（aac 版本/实现）的真峰行为不参与验收
        loud_src = final
        master = ctx.out("4-video", "audio_master.wav")
        if os.path.exists(master):
            loud_src = master
        loud_cmd = [ff, "-nostats", "-i", loud_src, "-vn", "-af",
                    "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"]
        r = subprocess.run(loud_cmd, capture_output=True, text=True, errors="replace", timeout=3600)
        if r.returncode != 0:
            issues.append(f"响度测量失败(退出码 {r.returncode})")
        loud = {}
        m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", r.stderr, re.S)
        if m:
            loud = json.loads(m.group(0))
            try:
                i_val, tp_val = float(loud["input_i"]), float(loud["input_tp"])
                if not (-18.0 <= i_val <= -14.0): issues.append(f"响度 I={i_val} 超出 [-18,-14]")
                if tp_val > -1.0: issues.append(f"真峰值 TP={tp_val} > -1.0")
            except (KeyError, ValueError):
                issues.append("响度字段不可解析")
        else:
            issues.append("未获得响度数据")
        # 音画一致性四项（体检 P1-3）：时长差 / 容器偏移 / 码率下限 / 帧数一致
        if v:
            try:
                vd = float(v.get("duration") or fmt.get("duration") or 0)
                adur = float(a.get("duration") or fmt.get("duration") or 0) if a else vd
                if vd > 0 and adur > 0 and abs(vd - adur) > 0.5:
                    issues.append("音画时长差 %.2fs > 0.5s（音轨截断或垫底）" % abs(vd - adur))
                vs0 = float(v.get("start_time") or 0)
                as0 = float(a.get("start_time") or 0) if a else vs0
                if abs(vs0 - as0) > 0.05:
                    issues.append("容器级音画偏移 %.3fs > 0.05s" % abs(vs0 - as0))
                br = int(fmt.get("bit_rate") or v.get("bit_rate") or 0)
                if br and br < 500000 and vd >= 5:
                    issues.append("总码率 %dkbps < 500kbps 下限（低码率花屏风险）" % (br // 1000))
                nf = v.get("nb_frames")
                try:
                    _n, _d2 = (v.get("avg_frame_rate") or "0/1").split("/")
                    fps_v = float(_n) / float(_d2 or 1)
                except Exception:
                    fps_v = 0.0
                if nf and fps_v > 0 and vd > 0 and abs(int(nf) - vd * fps_v) > max(2, vd * fps_v * 0.01):
                    issues.append("帧数不一致 nb_frames=%s vs duration×fps=%.0f" % (nf, vd * fps_v))
            except (TypeError, ValueError):
                issues.append("音画时长、起点、码率或帧数字段不可解析")
        report = {"duration": fmt.get("duration"), "faststart": faststart,
                  "loudness": loud, "loudness_source": os.path.basename(loud_src),
                  "streams": {"video": (v or {}).get("codec_name"), "audio": (a or {}).get("codec_name")},
                  "pix_fmt": (v or {}).get("pix_fmt"), "issues": issues}
        rp = ctx.out("5-video-final/qa_report.json")
        if issues:
            atomic_write_json(rp, report)
            ctx.rs.register_artifact("qa", rp, "qa-report")
            return StageResult("failed", data={"issues": issues},
                               error=StageError("permanent", "QA 不达标: " + "; ".join(issues)))
        audit_path = ctx.out(_layout_audit_path(ctx))
        try:
            layout_errors = _layout_errors(audit_path)
        except (OSError, ValueError) as exc:
            return StageResult("waiting_for_agent", error=StageError(
                "agent", f"缺有效布局审计报告（{exc}）。请运行 hyperframes check --json 或 layout-safety-review，"
                         "将含 layout.findings 的报告保存到 5-video-final/layout_audit.json"))
        if layout_errors:
            issues.append("布局审计 %d 处 error（遮挡/溢出，零遮挡硬门槛）: %s" % (
                len(layout_errors), "; ".join(msg[:46] for msg in layout_errors[:3])))
        # 两个只读滤镜串联，共用一次解码。n=0.0008 避免慢速运镜误报。
        frame_ev = {"blackdetect": [], "freezedetect": []}
        frame_cmd = [ff, "-nostats", "-xerror", "-i", final, "-an", "-vf",
                     "blackdetect=d=0.5:pix_th=0.10,freezedetect=n=0.0008:d=3", "-f", "null", "-"]
        r = subprocess.run(frame_cmd, capture_output=True, text=True, errors="replace", timeout=3600)
        if r.returncode != 0:
            issues.append(f"帧级检测失败（blackdetect/freezedetect 退出码 {r.returncode}）: {(r.stderr or '')[-300:]}")
        for m in re.finditer(r"black_start:\s*([\d.]+)[^\n]*black_end:\s*([\d.]+)", r.stderr or ""):
            frame_ev["blackdetect"].append({"start": round(float(m.group(1)), 2),
                                            "end": round(float(m.group(2)), 2)})
        fz_start = None
        for line in (r.stderr or "").splitlines():
            m = re.search(r"freeze_start:\s*([\d.]+)", line)
            if m:
                fz_start = float(m.group(1))
            m = re.search(r"freeze_duration:\s*([\d.]+)", line)
            if m and fz_start is not None:
                frame_ev["freezedetect"].append({"start": round(fz_start, 2),
                                                 "duration": round(float(m.group(1)), 2)})
                fz_start = None
        # FFmpeg 遇到片尾静止时只发出 freeze_start，等不到下一帧触发 freeze_duration。
        if fz_start is not None:
            frame_ev["freezedetect"].append({"start": round(fz_start, 2),
                                             "duration": round(max(0, vd - fz_start), 2)})
        if frame_ev["blackdetect"]:
            issues.append(f"黑帧 {len(frame_ev['blackdetect'])} 段（≥0.5s，帧级检查）: "
                          + str(frame_ev["blackdetect"][:3]))
        # 冻结帧门槛（2026-11-07 实测校准）：motion-doctrine 允许读数/比较长时间停住
        # （≤8s 的设计性静止合法，入报告不入 issues）；≥8s 全静止=死帧缺陷
        fz_big = [f for f in frame_ev["freezedetect"] if f.get("duration", 0) >= 8]
        if fz_big:
            issues.append(f"死帧 {len(fz_big)} 段（全静止≥8s，帧级检查；设计性停住≤8s 合法）: "
                          + str(fz_big[:3]))
        # 技术报告是 technical_qa 的输入，须在等待内容验收之前落盘。
        report.update(frame_checks=frame_ev, final_sha256=sha256_file(final), expect=expect,
                      master_sha256=sha256_file(master) if os.path.isfile(master) else None,
                      layout_audit={"errors": len(layout_errors), "sha256": sha256_file(audit_path),
                                    "messages": [msg[:80] for msg in layout_errors[:6]]})
        atomic_write_json(rp, report)
        ctx.rs.register_artifact("qa", rp, "qa-report")
        if issues:
            # 布局/帧级缺陷属于内容不合格 —— 写完报告后必须 failed，不得带病 passed
            return StageResult("failed", data={"issues": issues},
                               error=StageError("permanent", "QA 不达标（布局/帧级）: " + "; ".join(issues)))
        for tool, cmd in (("ffprobe", probe_cmd), ("ffmpeg-loudness", loud_cmd), ("ffmpeg-frames", frame_cmd)):
            receipts.write_tool_receipt(ctx, "qa", tool, cmd, 0, output_paths=["5-video-final/qa_report.json"])
        receipts.write_skill_receipt(ctx, "qa", "video-qa-frameproof", "video_rendered",
                                     ["5-video-final/qa_report.json"], agent_id="paperpipe-auto",
                                     evidence=["blackdetect 0 段", f"freezedetect {len(frame_ev['freezedetect'])} 段（均小于 8s）",
                                               "layout error 0", f"I={loud.get('input_i')} TP={loud.get('input_tp')}"],
                                     note="技术验收真实执行：流/规格/faststart/响度/布局审计/黑帧/冻结帧；"
                                          "内容验收（数值→图形映射）看 qa-content-mapping-review receipt；"
                                          "观看验收由导演与用户完成（带时间码问题清单）")
        return self._content_result(ctx)

    def _content_result(self, ctx: RuntimeCtx) -> StageResult:
        reviews = receipts.skill_receipts(ctx, "qa", "content-mapping-review")
        if reviews and reviews[-1].get("status") == "failed":
            return StageResult("failed", error=StageError("permanent", "内容验收失败：请修复数据映射并重新验收"))
        if not reviews or reviews[-1].get("status") != "passed":
            return StageResult("waiting_for_agent", error=StageError(
                "agent", "缺内容验收 receipt：核对数值、图形与轴刻度后运行 paperpipe receipt qa content-mapping-review"))
        return StageResult("passed", {"checks": ["ffprobe", "streams", "specs", "faststart", "loudness",
                                                 "layout", "blackdetect", "freezedetect"]})

    def check(self, ctx: RuntimeCtx) -> StageResult:
        if not self._technical_report_current(ctx):
            return StageResult("waiting_for_agent", error=StageError(
                "agent", "技术报告、检测凭据或输入缺失/已变化，需重新执行 QA"))
        review = self._content_result(ctx)
        if review.status != "passed":
            return review
        cprobs = receipts.verify_chosen_artifacts(ctx, "qa")
        if cprobs:
            return StageResult("waiting_for_agent", error=StageError(
                "agent", "qa 已触发条件技能产物缺失（复验）: " + "; ".join(cprobs)))
        for rel in ("5-video-final/technical_qa.md", "5-video-final/visual_qa.md"):
            fp2 = ctx.out(rel)
            if os.path.exists(fp2):
                with open(fp2, encoding="utf-8") as f:
                    report_text = f.read()
                if rel.endswith("technical_qa.md") and "[FAIL]" in report_text:
                    return StageResult("failed", error=StageError(
                        "permanent", "technical_qa.md 有未解决的 [FAIL] 项，请修复并重新验收"))
                probs2 = _schemas.validate_text(rel, report_text)
                if probs2:
                    return StageResult("waiting_for_agent", error=StageError(
                        "agent", rel.split("/")[-1] + " 谓词未过: " + "; ".join(probs2)))
        tprobs = handoff.trace_check(ctx, "qa", ["5-video-final/technical_qa.md", "5-video-final/visual_qa.md"])
        if tprobs:
            return StageResult("waiting_for_agent", error=StageError(
                "agent", "qa 报告溯源失败: " + "; ".join(tprobs)))
        tprobs = handoff.trace_check(ctx, "render", ["4-video/narration.json"])
        if tprobs:
            return StageResult("failed", error=StageError("permanent", "narration 溯源失败（复验）: "
                                                          + "; ".join(tprobs)))
        return StageResult("passed")

# ════════════════ retrospective（waiting_for_human） ════════════════
class RetroAdapter(Adapter):
    name = "retrospective"
    inputs_spec = ["5-video-final/final.mp4", "4-video/final.mp4", "5-video-final/qa_report.json",
                   "6-review/retrospective.md", "6-review/lessons.md"]

    def check(self, ctx: RuntimeCtx) -> StageResult:
        if not ctx.rs.data["review"].get("confirmed"):
            return StageResult("waiting_for_human", error=StageError(
                "human", "填写复盘评分和证据，运行 video-retrospective 登记凭据后执行 paperpipe review --confirm"))
        ok, problems, _ = validate_review(ctx)
        if not ok:
            return StageResult("waiting_for_human", error=StageError("human", "；".join(problems)))
        return StageResult("passed", {"review_confirmed": True})

    def run(self, ctx: RuntimeCtx) -> StageResult:
        tpl_dir = ctx.out("6-review")
        os.makedirs(tpl_dir, exist_ok=True)
        retro = os.path.join(tpl_dir, "retrospective.md")
        if not os.path.exists(retro):
            atomic_write_text(retro, f"""# Retrospective（paperpipe @ {VERSION}）

> 人工/agent 填写。完成后运行 video-retrospective 技能并写 receipt，再 `paperpipe review --confirm`。

## 一句话结论
（填写）
## 六维打分
每项按 0–10 分如实评分，列出可核查证据。低于 8 分时在证据列写明整改决定。
| 维度 | 分 | 证据 |
|---|---|---|
| 解释力 | | |
| 视觉表现 | | |
| 音画同步 | | |
| 技术卫生 | | |
| 内容密度 | | |
| 节奏 | | |
## 有效做法 / 无效做法
- [无效] 现象→根因→修复→固化为规则
## 写回技能
- 至少 1 条硬规则写回 prompt-forge / remotion-video / paper-explain
""")
        lessons = os.path.join(tpl_dir, "lessons.md")
        if not os.path.exists(lessons):
            atomic_write_text(lessons, "# Lessons（可迁移规则，格式 `- [类别] 规则 —— 来源`）\n")
        result = self.check(ctx)
        if result.error and ctx.rs.data["review"].get("confirmed"):
            ctx.rs.data["publish"]["upload_ready"] = False
            ctx.rs.invalidate_review(result.error.message)
        return result

# ════════════════ 人审与发布（收紧版） ════════════════
SIX_DIMS = ["解释力", "视觉表现", "音画同步", "技术卫生", "内容密度", "节奏"]
COVER_EXTS = (".png", ".jpg", ".jpeg", ".webp")

def _find_cover(ctx: RuntimeCtx) -> str | None:
    d = ctx.out("5-video-final")
    if not os.path.isdir(d):
        return None
    for fn in sorted(os.listdir(d)):
        if fn.startswith("cover") and fn.lower().endswith(COVER_EXTS) and os.path.isfile(os.path.join(d, fn)):
            return _rel(ctx, os.path.join(d, fn))
    return None

def validate_review(ctx: RuntimeCtx, compare_saved: bool = True) -> tuple[bool, list, dict]:
    """可验证人审门（v2 收紧）：QA passed；复盘六维全部有分且有证据（低分合法但须附整改决定，
    不强制作者给高分）；无占位符；lessons ≥1 条规则；video-retrospective receipt 存在；
    已确认过的哈希与当前产物一致。返回 (ok, problems, hashes)。"""
    problems = []
    if ctx.rs.stage("qa")["status"] != "passed":
        problems.append("QA 阶段未 passed")
    retro = ctx.out("6-review", "retrospective.md")
    lessons = ctx.out("6-review", "lessons.md")
    if not os.path.isfile(retro):
        problems.append("retrospective.md 缺失")
    if not os.path.isfile(lessons):
        problems.append("lessons.md 缺失")
    hashes = {}
    if problems:
        return False, problems, hashes
    with open(retro, encoding="utf-8") as f:
        rtxt = f.read()
    with open(lessons, encoding="utf-8") as f:
        ltxt = f.read()
    for ph in ("待人工填写", "（填写）", "__/10"):
        if ph in rtxt:
            problems.append(f"复盘仍含占位符: {ph}")
    for dim in SIX_DIMS:
        m = re.search(rf"\|[ \t]*{dim}[ \t]*\|([^|\n]*)\|([^|\n]*)\|", rtxt)
        if not m:
            problems.append(f"评分项缺失: {dim}")
            continue
        score, ev = m.group(1).strip(), m.group(2).strip()
        if not re.fullmatch(r"(?:10|[0-9])", score):
            problems.append(f"{dim} 评分需为 0–10 的整数")
        elif int(score) < 8 and not re.search(r"整改|退回|拒收|删除|重做", ev):
            # 低分合法（不诱导作者自证合格），但低分项必须带整改决定：退回哪/删哪/怎么改
            problems.append(f"{dim} 评分 {score} < 8 且无整改决定（证据列须写明 整改/退回/拒收/删除/重做）")
        if not ev or ev in ("证据", "—", "-"):
            problems.append(f"{dim} 缺证据")
    rules = [ln for ln in ltxt.splitlines() if re.match(r"^- \[.+?\]\s*\S", ln)]
    if not rules:
        problems.append("lessons.md 无具体规则（需 ≥1 条 `- [类别] …`）")
    # 写回目标可核（Round 6）："至少 1 条硬规则写回相关技能"此前零验证——lessons 里
    # 不提任何已注册技能也能过 review 门。现在要求规则指向具体技能（可 grep 的落点）。
    if rules and not any(sid in rule for sid in registry.skill_ids() for rule in rules):
        problems.append("lessons.md 未指明写回目标技能（规则须写回具体已注册技能，如 prompt-forge / remotion-video）")
    if not any(r.get("status") == "passed" for r in receipts.skill_receipts(ctx, "retrospective", "video-retrospective")):
        problems.append("缺 video-retrospective 技能 receipt（复盘须实际按技能执行）")
    else:
        problems.extend(receipts.verify_stage(ctx, "retrospective"))
    qa_path = ctx.out("5-video-final/qa_report.json")
    try:
        with open(qa_path, encoding="utf-8") as f:
            qa = json.load(f)
        if not isinstance(qa, dict) or qa.get("issues") != []:
            problems.append("qa_report.json 不完整或存在未解决的问题，请重新 QA")
    except (OSError, ValueError):
        problems.append("qa_report.json 缺失或损坏，请重新 QA")
    fpath = _final_mp4(ctx)
    if not fpath or not os.path.isfile(fpath):
        problems.append("final.mp4 缺失（渲染+音频后处理未完成）")
    if not problems:
        hashes = {"retrospective": sha256_file(retro),
                  "lessons": sha256_file(lessons),
                  "final": sha256_file(fpath), "qa_report": sha256_file(qa_path)}
        if "final_sha256" in qa and qa["final_sha256"] != hashes["final"]:
            problems.append("final.mp4 与技术验收时的成片不一致，请重新 QA")
        for name in ("technical_qa", "visual_qa", "content_mapping_review"):
            path = ctx.out("5-video-final", name + ".md")
            if os.path.isfile(path):
                hashes[name] = sha256_file(path)
        # 已生效确认的哈希与当前产物比对：publish 门传 compare_saved=True 强制哈希绑定；
        # review --confirm 传 False —— 重新确认=重建基线（否则旧哈希会永久死锁重确认）
        if compare_saved and ctx.rs.data["review"].get("confirmed"):
            saved = ctx.rs.data["review"].get("hashes") or {}
            for k in sorted(set(saved) | set(hashes)):
                if saved.get(k) != hashes.get(k):
                    problems.append(f"确认后产物已变更: {k}（重新 review --confirm）")
    return (not problems), problems, hashes

class PublishAdapter(Adapter):
    name = "publish"
    inputs_spec = [*RetroAdapter.inputs_spec, "5-video-final/cover*"]
    plan_path = "5-video-final/publish_plan.json"
    receipt_path = "5-video-final/upload_receipt.json"

    def _preflight(self, ctx: RuntimeCtx) -> tuple[list, dict]:
        _, problems, hashes = validate_review(ctx)
        if not ctx.rs.data["review"].get("confirmed"):
            problems.append("review 未确认（先 paperpipe review --confirm）")
        cover, video = _find_cover(ctx), _final_mp4(ctx)
        if not cover:
            problems.append("封面缺失（paper-video-cover 产物 5-video-final/cover.*）")
        media = {"run_id": ctx.rs.data["run_id"], "video": _rel(ctx, video) if video else None,
                 "cover": cover, "final_sha256": hashes.get("final"),
                 "cover_sha256": sha256_file(ctx.out(cover)) if cover else None}
        return problems, media

    def _previous_upload(self, ctx: RuntimeCtx, media: dict) -> StageResult | None:
        # 任何已上传记录都不得触发重复投递。即使本地回执丢失，也只能停下并核查。
        pub = ctx.rs.data["publish"]
        if pub.get("uploading"):
            return StageResult("waiting_for_human", error=StageError(
                "human", "上次上传中断，远端状态未知。请先核对平台记录，避免重复上传"))
        if not (pub.get("uploaded") or pub.get("receipt")):
            return None
        try:
            if not pub.get("uploaded") or pub.get("receipt") != self.receipt_path:
                raise ValueError("发布状态与回执路径不匹配")
            with open(ctx.out(self.receipt_path), encoding="utf-8") as f:
                receipt = json.load(f)
            if (not isinstance(receipt, dict) or receipt.get("exit") != 0
                    or any(receipt.get(k) != v for k, v in media.items())
                    or not _artifact_current(ctx, self.receipt_path)):
                raise ValueError("成功回执与当前成片、封面或登记哈希不匹配")
        except (OSError, ValueError) as exc:
            return StageResult("waiting_for_human", error=StageError(
                "human", f"已有上传记录，停止重复上传。请核查回执和平台记录（{exc}）"))
        return StageResult("passed", {"mode": "already-uploaded"})

    def check(self, ctx: RuntimeCtx) -> StageResult:
        problems, media = self._preflight(ctx)
        if problems:
            return StageResult("waiting_for_human", error=StageError("human", "；".join(problems)))
        previous = self._previous_upload(ctx, media)
        if previous and previous.status != "passed":
            return previous
        if not ctx.rs.data["publish"].get("upload_ready") or not _artifact_current(ctx, self.plan_path):
            return StageResult("waiting_for_human", error=StageError("human", "发布计划缺失或已变更，请重新生成"))
        return previous or StageResult("passed", {"mode": "dry-run"})

    def run(self, ctx: RuntimeCtx) -> StageResult:
        pub = ctx.rs.data["publish"]
        problems, media = self._preflight(ctx)
        previous = self._previous_upload(ctx, media) if not problems else None
        if previous and previous.error:
            problems.append(previous.error.message)
        if problems:
            pub["upload_ready"] = False
            atomic_write_json(ctx.out(self.plan_path), {**media, "mode": "dry-run", "blocked_by": problems})
            ctx.rs.register_artifact("publish", ctx.out(self.plan_path), "publish-plan")
            return StageResult("waiting_for_human", error=StageError(
                "human", "发布计划已生成，发布受阻：" + "；".join(problems)))

        cmd = (ctx.cfg.get("publish") or {}).get("command")
        # 只有本次命令的显式确认能授权外部操作，不能沿用上次写入状态文件的开关。
        upload = bool(ctx.publish_confirmed and pub.get("confirmed_run_id") == media["run_id"]
                      and pub.get("enabled") and not pub.get("dry_run") and cmd)
        mode = "confirmed-upload" if upload else "dry-run"
        pub["upload_ready"] = True
        plan = {**media, "mode": previous.data["mode"] if previous else mode, "upload_ready": True,
                "uploader_configured": bool(cmd)}
        if not upload and not previous:
            plan["next"] = f"paperpipe publish --confirm {media['run_id']}"
        atomic_write_json(ctx.out(self.plan_path), plan)
        ctx.rs.register_artifact("publish", ctx.out(self.plan_path), "publish-plan")
        if previous:
            return previous
        if not upload:
            return StageResult("passed", {"mode": mode, "note": "未上传，真实上传需 --confirm + publish.command"})

        pub["uploading"] = True
        ctx.rs.save()
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=7200, cwd=ctx.root)
            receipt = {**media, "ts": utcnow(), "exit": r.returncode,
                       "stdout": r.stdout[-2000:], "stderr": r.stderr[-2000:]}
        except (OSError, subprocess.TimeoutExpired) as exc:
            # 命令没有返回退出码。单独记录，不能报作成功上传。
            receipt = {**media, "ts": utcnow(), "exit": None, "error": str(exc)}
        # 先写回执，再更新状态。提交后本地写盘失败时保留 uploading，阻止自动重发。
        atomic_write_json(ctx.out(self.receipt_path), receipt)
        ctx.rs.register_artifact("publish", ctx.out(self.receipt_path), "upload-receipt")
        receipts.write_tool_receipt(ctx, "publish", "upload-command", cmd, receipt["exit"],
                                    output_paths=[self.receipt_path], note=receipt.get("error"))
        pub["uploading"] = False
        if receipt["exit"] != 0:
            ctx.rs.save()
            reason = receipt.get("error") or f"退出码 {receipt['exit']}"
            raise StageError("transient", f"上传命令未成功（{reason}）。先核对平台结果，再显式确认重试")
        pub.update(uploaded=True, receipt=self.receipt_path)
        ctx.rs.save()
        return StageResult("passed", {"mode": mode})

ADAPTERS = {a.name: a for a in (IntakeAdapter(), BriefAdapter(), AcquireAdapter(), XrayAdapter(),
                                FiguresAdapter(), RenderAdapter(), QaAdapter(), RetroAdapter(), PublishAdapter())}
