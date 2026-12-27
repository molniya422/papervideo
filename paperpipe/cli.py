"""paperpipe.cli — 命令行入口（14 个子命令，v2）。

  paperpipe init <PDF|arXiv> --run-id ID [--target video]   # 建 run（--force 清空重建）
  paperpipe run  [--auto] [--target video] [--stage a,b]    # 执行 DAG 到等待/失败处（--stage 按拓扑序）
  paperpipe resume                                          # 按输入指纹决定重跑范围（不清零失败历史）
  paperpipe retry <stage>                                   # 显式重试（同样过前置门禁）
  paperpipe status [--json]
  paperpipe validate [--target video]                       # 注册表驱动：组件/引擎/技能/差集
  paperpipe review --confirm [--by NAME]                    # 人审门（六维评分+证据+receipt 程序化核对）
  paperpipe publish --dry-run | --confirm <run_id>          # 双门：review --confirm 之后才可 --confirm
  paperpipe agents [--stage s] [--json]                     # 子智能体调度报告（波次/可派/卡点）
  paperpipe handoff list | show <id> | finish <id> --output p1,p2 [--response-file f]
  paperpipe decide <stage> <skill> --decision skipped --reason "..."  # 登记路由决策（未选中条件技能的豁免凭证）
  paperpipe receipt <stage> <skill> --output p1[,p2]     # 登记技能凭据（编排方侧技能真实执行后的合法入口）
  paperpipe preview [--chapters 0,5] [--confirm --by NAME]  # 渲染前人工预览包（生成/过审，渲染人工门凭证）
  paperpipe revise add|list|resolve                          # 分类修改意见（文稿/运镜/转场/建模/…）
"""
from __future__ import annotations
import argparse, json, os, re, shutil, sys

from . import registry
from .adapters import ADAPTERS, RuntimeCtx, VERSION
from .config import load_config
from .runner import run_all, retry_stage, refuse_legacy, topo_sort, verify_previous, run_lock
from .state import RunState, LOCK_FILE, STATE_FILE
from .util import atomic_write_text, atomic_append_jsonl, env_summary, utcnow, normalize_source

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTPUTS = os.path.join(ROOT, "output")

def _safe_run_dir(run_id: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", run_id):
        raise SystemExit(f"非法 run_id: {run_id}（只允许字母数字._-，≤64 字符）")
    run_dir = os.path.realpath(os.path.join(OUTPUTS, run_id))
    base = os.path.realpath(OUTPUTS)
    if os.path.commonpath([run_dir, base]) != base:
        raise SystemExit(f"run 越界: {run_dir}")
    return run_dir

def _resolve_run_dir(run_dir_arg: str | None) -> str:
    rd = run_dir_arg or _latest_run() or sys.exit("没有运行目录；先 paperpipe init")
    rd = os.path.realpath(rd)
    base = os.path.realpath(OUTPUTS)
    if os.path.commonpath([rd, base]) != base:
        raise SystemExit(f"--run-dir 越界（必须在 output/ 内）: {rd}")
    return rd

def _latest_run() -> str | None:
    ds = _run_dirs()
    return max(ds, key=lambda d: os.stat(os.path.join(d, STATE_FILE)).st_mtime_ns, default=None)

def _run_dirs() -> list[str]:
    if not os.path.isdir(OUTPUTS):
        return []
    return [os.path.join(OUTPUTS, d) for d in sorted(os.listdir(OUTPUTS))
            if os.path.isfile(os.path.join(OUTPUTS, d, "pipeline-state.json"))]

def _ctx(run_dir: str, cfg_over: dict | None = None) -> RuntimeCtx:
    rs = RunState(run_dir)
    if rs.data is None:
        sys.exit(f"不是 paperpipe 运行目录（缺 pipeline-state.json）: {run_dir}")
    cfg = load_config(ROOT, run_dir, cfg_over)
    cfg["target"] = rs.data["target"]
    return RuntimeCtx(ROOT, run_dir, cfg, rs)

def cmd_init(args):
    run_dir = _safe_run_dir(args.run_id)
    source = normalize_source(args.source)
    if os.path.isdir(source) and os.path.splitdrive(source)[0].lower() == os.path.splitdrive(run_dir)[0].lower():
        if os.path.commonpath([os.path.realpath(source), run_dir]) in (os.path.realpath(source), run_dir):
            sys.exit("源目录和运行目录不能互相包含，请指定独立论文目录")
    if os.path.exists(os.path.join(run_dir, LOCK_FILE)):
        sys.exit("运行目录已有锁，请先确认当前任务状态")
    if os.path.isfile(source) and os.path.realpath(source).startswith(run_dir + os.sep):
        sys.exit("请将输入文件保存在运行目录之外")
    if os.path.normcase(run_dir) != os.path.normcase(os.path.join(os.path.realpath(OUTPUTS), args.run_id)):
        sys.exit("拒绝通过链接重建其他运行目录")
    if os.path.exists(os.path.join(run_dir, "pipeline-state.json")):
        if not args.force:
            sys.exit(f"run 已存在: {run_dir}（--force = 清空重建，旧产物将删除）")
        shutil.rmtree(run_dir)
        print(f"已清空重建: {run_dir}")
    os.makedirs(run_dir, exist_ok=True)
    cfg = load_config(ROOT, run_dir, {"target": args.target})
    title = args.title or None
    rs = RunState.create(run_dir, args.run_id, source, args.target, cfg, title)
    if not os.path.exists(os.path.join(run_dir, "paperpipe.yaml")):
        _write_config(run_dir, args.target, cfg)
    atomic_append_jsonl(os.path.join(run_dir, "run.log.jsonl"),
                        {"ts": utcnow(), "level": "info", "stage": "init", "event": "created",
                         "env": env_summary(ROOT), "run_id": args.run_id, "source": source,
                         "executor": f"paperpipe/{VERSION}"})
    print(json.dumps(rs.summary(), ensure_ascii=False, indent=2))

def _write_config(run_dir, target, cfg):
    atomic_write_text(os.path.join(run_dir, "paperpipe.yaml"),
                      f"# paperpipe 运行级配置（覆盖全局默认）\ntarget: {target}\nmode: {cfg['mode']}\n"
                      "render:\n"
                      "  composition: \"\"          # Remotion 合成 ID（如 MechLong）\n"
                      "  script: \"\"               # TTS/时间轴构建脚本路径（相对工作区根）\n"
                      "  sources: []              # 参与指纹的合成源码 glob（默认 run 相对，root: 前缀为工作区根；空=拒绝渲染）\n"
                      "  studio: remotion-studio\n"
                      "  # —— hyperframes 路线（/paper-video 默认）改用以下配置：\n"
                      "  # mode: hyperframes\n"
                      "  # command: [npx, hyperframes, render, --browser-timeout, \"180\", -o, 4-video/render-raw.mp4]\n"
                      "  # cwd: 4-video/hf          # 工程目录（含 index.html/compositions）\n"
                      "  # sources: [4-video/hf/**] # 指纹白名单：合成/资产/音频/字体全部入列\n"
                      "  # loudnorm: {I: -16, TP: -1.5, LRA: 11}  # 音频母带目标（默认即此，须为负值）\n"
                      "publish:\n"
                      "  enabled: false\n"
                      "  dry_run: true\n"
                      "  command: []              # 真实上传命令（未配置时 --confirm 只置 upload_ready）\n")

def cmd_run(args):
    run_dir = _resolve_run_dir(args.run_dir)
    ctx = _ctx(run_dir, {"mode": "auto"} if args.auto else None)
    refuse_legacy(ctx.rs, "run")
    only = topo_sort([v.strip() for v in args.stage.split(",")]) if args.stage else None
    if args.target and args.target != ctx.rs.data["target"]:
        old = ctx.rs.data["target"]
        ctx.rs.data["target"] = ctx.cfg["target"] = args.target
        for name in set(registry.target_stages(args.target)) - set(registry.target_stages(old)):
            ctx.rs.stage(name).update(status="pending", attempts=0, error=None, cached=False, input_hash=None)
        ctx.rs.record_audit("target_changed", {"old": old, "target": args.target})
    if only:
        verify_previous(ctx, only)
    _print_results(run_all(ctx, only=only))

def _print_results(results):
    print(json.dumps(results, ensure_ascii=False, indent=2))
    if any(v.startswith("failed_") or v == "skipped_by_prerequisite" for v in results.values()):
        sys.exit(1)

def cmd_resume(args):
    ctx = _ctx(_resolve_run_dir(args.run_dir))
    refuse_legacy(ctx.rs, "resume")
    # 由 runner 按拓扑序一次计算指纹，停在首个卡点。避免预扫全片且遗漏上游变化。
    _print_results(run_all(ctx))

def cmd_retry(args):
    run_dir = _resolve_run_dir(args.run_dir)
    ctx = _ctx(run_dir)
    refuse_legacy(ctx.rs, "retry")
    verify_previous(ctx, [args.stage])
    _print_results({args.stage: retry_stage(ctx, args.stage)})

def _next_action(ctx):
    if ctx.rs.is_legacy:
        return None
    for name in registry.target_stages(ctx.rs.data["target"]):
        st = ctx.rs.stage(name)
        status = st["status"]
        if status == "passed":
            continue
        cmd = "resume"
        if status.startswith("failed_"):
            cmd = f"retry {name}"
        elif status == "waiting_for_agent" and registry.stage_contract(name).get("handoff_plan"):
            from .dispatch import report
            if not report(ctx, name)["all_passed"]:
                cmd = f"agents --stage {name}"
        elif status == "waiting_for_human":
            cmd = {"render": "preview", "retrospective": "review", "publish": "publish --dry-run"}.get(name, cmd)
        elif status == "running":
            cmd = "status"
        action = {"stage": name, "status": status, "reason": (st.get("error") or {}).get("message"),
                  "command": f'python -m paperpipe {cmd} --run-dir "{ctx.run_dir}"'}
        if status in ("waiting_for_agent", "waiting_for_human"):
            from . import receipts
            action["evidence_needed"] = receipts.verify_stage(
                ctx, name, before_upload=name == "publish" and not ctx.rs.data["publish"].get("uploaded"))
        return action
    return None

def cmd_status(args):
    run_dir = _resolve_run_dir(args.run_dir)
    ctx = _ctx(run_dir)
    s = ctx.rs.summary()
    s["next"] = _next_action(ctx)
    if args.json:
        print(json.dumps(s, ensure_ascii=False, indent=2))
        return
    legacy = " [LEGACY 只读]" if s["legacy"] else ""
    print("\n".join(f"{k:<14} {v['status']:<20} attempts={v['attempts']}"
                    f"{' [人审门]' if v['human_gate'] else ''}"
                    f"{' WARN:' + str(v['warnings']) if v['warnings'] else ''}"
                    f"{' ERR:' + v['error'] if v['error'] else ''}"
                    for k, v in s["stages"].items())
          + f"\nrun_id={s['run_id']} target={s['target']} schema={s['schema']}{legacy} "
            f"review_confirmed={s['review']['confirmed']} "
            f"publish={ {k: s['publish'][k] for k in ('upload_ready','uploading','uploaded')} }")

    if s["next"]:
        print(f"下一步 [{s['next']['stage']}] {s['next']['command']}")

def _skills_dir() -> str:
    """技能目录：工作区布局 .zcode/skills 优先；工作区包安装布局 skills/ 兜底。"""
    c1 = os.path.join(ROOT, ".zcode", "skills")
    c2 = os.path.join(ROOT, "skills")
    return c1 if os.path.isdir(c1) else c2

def cmd_validate(args):
    target = args.target or "video"
    if target not in registry.targets():
        sys.exit(f"未知 target: {target}（可选: {', '.join(registry.targets())}）")
    env = env_summary(ROOT)
    ok, bad = [], []
    for k in ("python", "platform", "paperpipe_root"):
        ok.append(f"{k}={env[k]}")
    # ffmpeg/ffprobe 只有音视频 target 才必需（md/figures 不需要）
    if target in ("video", "publish"):
        for k in ("ffmpeg", "ffprobe"):
            (ok if env[k] != "MISSING" else bad).append(f"{k}={env[k]}")
    if target != "md":
        for k in ("node", "uv"):
            (ok if env[k] != "MISSING" else bad).append(f"{k}={env[k]}")
    # 注册表自检（含与本地技能目录双向差集）
    reg_problems = registry.validate_registry(ROOT)
    ok.append(f"registry=stages:{len(registry.stage_names())} skills:{len(registry.skill_ids())} "
              f"agents:{len(registry.agent_roles())} routes:{len(registry.routes())}")
    bad.extend(reg_problems)
    # 技能文件存在性（注册表声明的每个技能必须有 SKILL.md）
    skills_dir = _skills_dir()
    for s in sorted(registry.skill_ids()):
        if not os.path.isfile(os.path.join(skills_dir, s, "SKILL.md")):
            bad.append(f"skill:{s}=MISSING SKILL.md")
    # target 终止阶段与路线组件
    ok.append(f"target={target} terminal={registry.terminal_stage(target)} "
              f"stages={','.join(registry.target_stages(target))}")
    if target in ("video", "publish"):
        studio = os.path.join(ROOT, "remotion-studio", "package.json")
        (ok if os.path.isfile(studio) else bad).append(f"remotion-studio={'OK' if os.path.isfile(studio) else 'MISSING'}")
        if os.path.isdir(OUTPUTS):
            for d in _run_dirs():
                rs = RunState(d)
                if rs.is_legacy:
                    ok.append(f"run:{rs.data['run_id']}=LEGACY({rs.data.get('schema')})")
                    continue
                if rs.data and rs.data.get("target") in ("video", "publish") and \
                        os.path.isfile(os.path.join(d, "4-video", "narration.json")):
                    render = load_config(ROOT, d).get("render", {})
                    if render.get("mode") == "hyperframes" or render.get("command"):
                        if not render.get("command") or not render.get("sources"):
                            bad.append(f"run:{rs.data['run_id']} 未配置 render.command / sources")
                    elif not render.get("composition"):
                        bad.append(f"run:{rs.data['run_id']} 未配置 render.composition")
    print("OK:\n  " + "\n  ".join(ok))
    if bad:
        print("PROBLEM:\n  " + "\n  ".join(bad))
        sys.exit(1)

def cmd_review(args):
    run_dir = _resolve_run_dir(args.run_dir)
    ctx = _ctx(run_dir)
    refuse_legacy(ctx.rs, "review")
    if not args.confirm:
        print("人审清单（逐项确认后加 --confirm；确认时程序化核对）：\n"
              "  1) QA 阶段 passed\n"
              "  2) 复盘六维全部有分且每项有证据（低分合法但 <8 项须附整改决定）、无占位符\n"
              "  3) lessons.md ≥1 条具体规则且指明写回目标技能\n"
              "  4) video-retrospective 技能 receipt 存在\n"
              "  5) 事实确认（数字/结论 vs 论文）与听审（人工责任）")
        sys.exit(2)
    verify_previous(ctx, ["retrospective"])
    from .adapters import validate_review
    ok, problems, hashes = validate_review(ctx, compare_saved=False)   # 重新确认=重建基线
    if not ok:
        print("人审门未通过，拒绝确认：")
        for p in problems:
            print("  -", p)
        sys.exit(1)
    ctx.rs.data["review"] = {"confirmed": True, "confirmed_by": args.by or "human",
                             "confirmed_at": utcnow(), "hashes": hashes, "invalidated_reason": None}
    ctx.rs.save()
    print(json.dumps(ctx.rs.data["review"], ensure_ascii=False, indent=2))

def cmd_publish(args):
    run_dir = _resolve_run_dir(args.run_dir)
    ctx = _ctx(run_dir)
    refuse_legacy(ctx.rs, "publish")
    if args.confirm and not ctx.rs.data["review"].get("confirmed"):
        sys.exit("真实上传被门禁拦下：review 未确认（先 paperpipe review --confirm）")
    if ctx.rs.data["target"] != "publish":
        sys.exit("当前目标不含发布，请明确需要发布后先运行 run --target publish")
    verify_previous(ctx, ["publish"])
    if args.confirm:
        if ctx.rs.data["run_id"] != args.confirm:
            sys.exit(f"run_id 不匹配: 期望 {ctx.rs.data['run_id']}")
        # 双门 2：哈希有效期（确认后产物变更 → 失效）
        from .adapters import validate_review, _find_cover
        ok, problems, _ = validate_review(ctx)
        if not ok:
            print("真实上传被门禁拦下：")
            for p in problems:
                print("  -", p)
            sys.exit(1)
        if not _find_cover(ctx):
            sys.exit("真实上传被门禁拦下：封面缺失（先跑 paper-video-cover 产出 5-video-final/cover.*）")
        ctx.publish_confirmed = True
        ctx.rs.data["publish"].update({"enabled": True, "dry_run": False, "confirmed_run_id": args.confirm})
        ctx.rs.save()
    ctx.rs.data["publish"]["dry_run"] = not bool(args.confirm)
    ctx.rs.save()
    results = retry_stage(ctx, "publish") if args.confirm else run_all(ctx, only=["publish"])["publish"]
    print(json.dumps({"stage": "publish", "status": results}, ensure_ascii=False, indent=2))
    pub = ctx.rs.data["publish"]
    print(f"状态: upload_ready={pub['upload_ready']} uploading={pub['uploading']} uploaded={pub['uploaded']}")

    if results.startswith("failed_") or results == "skipped_by_prerequisite":
        sys.exit(1)
    if args.confirm and results != "passed":
        sys.exit(2)

def cmd_decide(args):
    """登记路由决策：未触发/未选中的条件技能必须留 skipped+理由（route-decision），
    硬触发（contracts hard:true）不接受豁免——这里直接拒绝并说明。"""
    from . import receipts as RC
    from .adapters import RuntimeCtx
    run_dir = _resolve_run_dir(args.run_dir)
    ctx = _ctx(run_dir)
    if not registry.is_skill(args.skill):
        sys.exit(f"skill 未注册: {args.skill}（见 paperpipe/registry/skills.yaml）")
    if args.stage not in registry.stage_names():
        sys.exit(f"未知阶段: {args.stage}（可选: {', '.join(registry.stage_names())}）")
    entries = [e for e in registry.conditional_skills(args.stage) if e["skill"] == args.skill]
    if not entries:
        sys.exit(f"{args.skill} 不是 {args.stage} 阶段的条件技能（见 contracts.yaml）")
    # 同一技能可有不同分支，例如可选的写实镜头与必须烘焙的物理模拟。
    active = [e for e in entries if RC.evaluate_trigger(ctx, e.get("trigger_when"))]
    hard = next((e for e in (active or entries) if e.get("hard")), None)
    if hard and args.decision == "skipped":
        sys.exit(f"{args.skill} 是硬触发技能（contracts hard:true）——不可 route-decision 豁免，"
                 f"必须真实产出并写 receipt: {hard.get('required_output')}")
    RC.record_route_decision(ctx, args.stage, args.skill, args.decision, args.reason,
                             decided_by=args.by or "director")
    print(json.dumps({"stage": args.stage, "skill": args.skill, "decision": args.decision,
                      "reason": args.reason, "decided_by": args.by or "director"},
                     ensure_ascii=False, indent=2))

def cmd_receipt(args):
    """登记技能凭据（与 decide 对称的合法入口）：编排方侧技能（video-technical-review /
    layout-safety-review / content-mapping-review / paper-video-cover / humanize-writing 等）
    真实执行后用本命令落 receipt——杜绝"编排方手写凭据 JSON"这种不可审计路径。"""
    from . import receipts as RC
    run_dir = _resolve_run_dir(args.run_dir)
    ctx = _ctx(run_dir)
    if not registry.is_skill(args.skill):
        sys.exit(f"skill 未注册: {args.skill}（见 paperpipe/registry/skills.yaml）")
    if args.stage not in registry.stage_names():
        sys.exit(f"未知阶段: {args.stage}（可选: {', '.join(registry.stage_names())}）")
    entries = [e for e in registry.conditional_skills(args.stage) if e["skill"] == args.skill]
    if not entries:
        sys.exit(f"{args.skill} 不是 {args.stage} 阶段的条件技能（见 contracts.yaml）——"
                 f"凭据挂在声明了它的阶段上")
    outs = [p.strip().replace("\\", "/") for p in (args.output or "").split(",") if p.strip()]
    if not outs:
        sys.exit("receipt 需要至少一个 --output 产物路径（运行目录相对）——无产物的凭据不构成证据")
    inputs = sorted({p for e in entries for p in e.get("receipt_inputs", [])})
    rel = RC.write_skill_receipt(ctx, args.stage, args.skill, args.trigger or "manual_cli",
                                 outs, evidence=list(args.evidence or []),
                                 input_paths=inputs,
                                 agent_id=args.by or "orchestrator", note=args.note or "")
    print(json.dumps({"receipt": rel, "stage": args.stage, "skill": args.skill,
                      "outputs": outs}, ensure_ascii=False, indent=2))

def cmd_agents(args):
    """子智能体调度报告：派发波次 / 状态 / 下一步可派 / 卡点。"""
    from . import dispatch
    run_dir = _resolve_run_dir(args.run_dir)
    ctx = _ctx(run_dir)
    stages = [args.stage] if args.stage else [s for s in registry.target_stages(ctx.rs.data["target"])
                                              if registry.stage_contract(s).get("handoff_plan")]
    reps = [dispatch.report(ctx, s) for s in stages]
    if args.json:
        print(json.dumps(reps, ensure_ascii=False, indent=2))
    else:
        print("\n\n".join(dispatch.format_report(r) for r in reps))
    if any(not r["all_passed"] for r in reps):
        sys.exit(2)     # 有未完成 handoff：编排方据此决定是否继续派发

def cmd_handoff(args):
    """子智能体信封操作：list（状态一览）/ show（读任务）/ finish（回传+核验，一条命令闭环）。

    派发环（编排方 = 主 agent）：
      run --stage <s>            # 生成信封（幂等）
      handoff list / agents      # 看波次与状态
      handoff show <hid>         # 取 task + system_prompt + 输入清单 → 派发 Agent
      handoff finish <hid> --output p1,p2 [--response-file f.json | --note "..."]
      run --stage <s>            # 全部 passed 后重跑过机器门
    """
    from . import handoff as H
    run_dir = _resolve_run_dir(args.run_dir)
    ctx = _ctx(run_dir)
    if args.action == "list":
        items = H.list_handoffs(ctx)
        if args.json:
            print(json.dumps(items, ensure_ascii=False, indent=2))
        else:
            for it in items:
                print(f"{it['state']:<18} {it['handoff_id']}")
            print(f"共 {len(items)} 个信封" if items else "（无信封：先 python -m paperpipe run --stage <stage>）")
        return
    hid = args.handoff_id
    if not hid:
        sys.exit("show/finish 需要 <handoff_id>（用 `paperpipe handoff list` 查）")
    try:
        H.get_state(ctx, hid)
    except (OSError, ValueError, KeyError):
        sys.exit(f"handoff 不存在: {hid}（先 python -m paperpipe run --stage <stage> 生成信封）")
    if args.action == "show":
        try:
            print(json.dumps(H.show(ctx, hid), ensure_ascii=False, indent=2))
        except (OSError, KeyError, ValueError) as e:
            sys.exit(f"show 失败: {e}")
        return
    # finish：start → submit_response → verify 一条命令闭环
    if not args.response_file and not (args.note or "").strip():
        sys.exit('finish 拒绝零内容回传（体检 P1）：需要 --response-file <json> 或 --note "一句话结论"'
                 "——空壳 verdict:pass 不构成子智能体完成证据")
    outs = [p.strip().replace("\\", "/") for p in (args.output or "").split(",") if p.strip()]
    if not outs:
        sys.exit("finish 需要 --output p1,p2,...（相对 run 目录的产出路径）")
    if args.response_file:
        try:
            if args.response_file == "-":
                response = json.load(sys.stdin)
            else:
                with open(args.response_file, encoding="utf-8-sig") as f:
                    response = json.load(f)
        except (OSError, ValueError) as e:
            sys.exit(f"--response-file 读取失败: {e}")
    else:
        response = {"verdict": "pass", "note": args.note or ""}
    try:
        H.start(ctx, hid)
        H.submit_response(ctx, hid, response, outs)
    except (OSError, ValueError) as e:
        sys.exit(f"finish 失败: {e}")
    ok, problems, verified = H.verify(ctx, hid)
    print(json.dumps({"handoff_id": hid, "state": H.get_state(ctx, hid),
                      "verified_outputs": verified, "problems": problems},
                     ensure_ascii=False, indent=2))
    sys.exit(0 if ok else 2)

def cmd_preview(args):
    """渲染前人工预览：生成预览包（逐章实渲帧 + 每资产预览图）/ 起审批服务 / 确认过审。"""
    from . import preview as P
    run_dir = _resolve_run_dir(args.run_dir)
    ctx = _ctx(run_dir)
    if args.serve is not None:
        P.serve(ctx, int(args.serve or 8765))
        return
    if args.assets_only:
        done, problems = P.generate_asset_previews(ctx)
        if not problems and done:
            from . import receipts as RC
            outs = [f"3-figures/asset_previews/{n}/a{k}.png" for n in done for k in (1, 2, 3)
                    if os.path.exists(ctx.out("3-figures", "asset_previews", n, f"a{k}.png"))]
            RC.write_tool_receipt(ctx, "figures", "assetview-snapshot", outs, 0,
                                  output_paths=outs,
                                  note=f"资产转台预览 x{len(done)}（三机位/资产，3d-asset-pipeline S4）")
        print(json.dumps({"rendered": done, "problems": problems}, ensure_ascii=False, indent=2))
        if problems:
            sys.exit("\n".join(problems))
        return
    if args.confirm:
        res = P.confirm(ctx, by=args.by or "user")
        print(json.dumps(res, ensure_ascii=False, indent=2))
        sys.exit(0 if res.get("ok") else 2)
    chs = [int(x) for x in args.chapters.split(",") if x.strip()] if args.chapters else None
    res = P.generate(ctx, chs)
    res.update(P.status(ctx))
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if res.get("problems"):
        print("图像证据不齐，预览包不完整:")
        for x in res["problems"]:
            print("  - " + x)
        sys.exit(2)
    print(f"预览包: {os.path.join(res['dir'], 'index.html')}\n"
          f"审批: python -m paperpipe preview --serve 8765 → 浏览器打开工作台，页面内直接提交意见\n"
          f"     （或审看后 python -m paperpipe revise add 登记）→ 修复 → revise resolve → preview --confirm")

def cmd_revise(args):
    """分类修改意见：add / list / resolve（意见路由到唯一责任角色，见 paperpipe/preview.py CATEGORIES）。"""
    from . import preview as P
    run_dir = _resolve_run_dir(args.run_dir)
    ctx = _ctx(run_dir)
    if args.action == "add":
        if not args.category or not args.wanted:
            sys.exit("add 需要 --category <十类之一> --wanted \"改成什么\"（可选 --chapter --target --severity minor|major）")
        it = P.revise_add(ctx, args.category, args.wanted, target=args.target or "",
                          chapter=(int(args.chapter) if args.chapter not in (None, "") else None),
                          severity=args.severity or "major", note=args.note or "")
        print(json.dumps(it, ensure_ascii=False, indent=2))
    elif args.action == "resolve":
        if not args.id:
            sys.exit("resolve 需要 <意见id>（如 R003，用 revise list 查）")
        try:
            it = P.revise_resolve(ctx, args.id, note=args.note or "")
        except ValueError as e:
            sys.exit(str(e))
        print(json.dumps(it, ensure_ascii=False, indent=2))
    else:
        items = P.revise_list(ctx, status=args.status)
        if not items:
            print("（无意见）")
        for it in items:
            ch = f" ch{it['chapter']:02d}" if it.get("chapter") is not None else ""
            print(f"{it['id']}  [{it['status']:<8}] {it['severity']:<5} {it['label']}({it['category']}){ch}  {it['wanted'][:56]}")

def main(argv=None):
    ap = argparse.ArgumentParser(prog="paperpipe", description=f"paperpipe {VERSION} — 论文讲解流水线执行器（v2：registry/8 态/receipt/handoff）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init"); p.add_argument("source"); p.add_argument("--target", default="video", choices=registry.targets())
    p.add_argument("--run-id", required=True); p.add_argument("--title")
    p.add_argument("--force", action="store_true", help="清空重建（旧产物删除）")
    p.set_defaults(fn=cmd_init)
    p = sub.add_parser("run"); p.add_argument("--auto", action="store_true")
    p.add_argument("--target", choices=registry.targets()); p.add_argument("--stage"); p.add_argument("--run-dir"); p.set_defaults(fn=cmd_run)
    p = sub.add_parser("resume"); p.add_argument("--run-dir"); p.set_defaults(fn=cmd_resume)
    p = sub.add_parser("retry"); p.add_argument("stage"); p.add_argument("--run-dir"); p.set_defaults(fn=cmd_retry)
    p = sub.add_parser("status"); p.add_argument("--json", action="store_true"); p.add_argument("--run-dir"); p.set_defaults(fn=cmd_status)
    p = sub.add_parser("validate"); p.add_argument("--target", default="video"); p.set_defaults(fn=cmd_validate)
    p = sub.add_parser("review"); p.add_argument("--confirm", action="store_true"); p.add_argument("--by"); p.add_argument("--run-dir"); p.set_defaults(fn=cmd_review)
    p = sub.add_parser("publish")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--confirm", metavar="RUN_ID")
    p.add_argument("--run-dir"); p.set_defaults(fn=cmd_publish)
    p = sub.add_parser("decide"); p.add_argument("stage"); p.add_argument("skill")
    p.add_argument("--decision", choices=["chosen", "skipped"], default="skipped")
    p.add_argument("--reason", required=True); p.add_argument("--by")
    p.add_argument("--run-dir"); p.set_defaults(fn=cmd_decide)
    p = sub.add_parser("receipt"); p.add_argument("stage"); p.add_argument("skill")
    p.add_argument("--output", required=True, help="产物路径（运行目录相对，逗号分隔）")
    p.add_argument("--trigger"); p.add_argument("--evidence", action="append")
    p.add_argument("--note"); p.add_argument("--by")
    p.add_argument("--run-dir"); p.set_defaults(fn=cmd_receipt)
    p = sub.add_parser("agents"); p.add_argument("--stage", choices=registry.stage_names()); p.add_argument("--json", action="store_true"); p.add_argument("--run-dir"); p.set_defaults(fn=cmd_agents)
    p = sub.add_parser("handoff"); p.add_argument("action", choices=["list", "show", "finish"])
    p.add_argument("handoff_id", nargs="?"); p.add_argument("--output")
    p.add_argument("--response-file", help="finish: 结构化回传 JSON（- = stdin）")
    p.add_argument("--note"); p.add_argument("--stage"); p.add_argument("--json", action="store_true")
    p.add_argument("--run-dir"); p.set_defaults(fn=cmd_handoff)
    p = sub.add_parser("preview"); p.add_argument("--chapters")
    p.add_argument("--confirm", action="store_true"); p.add_argument("--by")
    p.add_argument("--serve", nargs="?", const="8765", metavar="PORT",
                   help="起本地审批服务（页面内提交意见），如 --serve 8765")
    p.add_argument("--assets-only", action="store_true",
                   help="只生成资产转台预览图（3-figures/asset_previews/，figures 门要求）")
    p.add_argument("--run-dir"); p.set_defaults(fn=cmd_preview)
    p = sub.add_parser("revise"); p.add_argument("action", choices=["add", "list", "resolve"])
    p.add_argument("id", nargs="?"); p.add_argument("--category"); p.add_argument("--wanted")
    p.add_argument("--chapter"); p.add_argument("--target"); p.add_argument("--severity")
    p.add_argument("--status"); p.add_argument("--note")
    p.add_argument("--run-dir"); p.set_defaults(fn=cmd_revise)
    args = ap.parse_args(argv)
    try:
        if (args.cmd in ("init", "validate", "status", "agents")
                or (args.cmd in ("revise", "handoff") and args.action == "list")):
            return args.fn(args)
        args.run_dir = _resolve_run_dir(args.run_dir)
        if not os.path.isfile(os.path.join(args.run_dir, STATE_FILE)):
            sys.exit(f"缺少 {STATE_FILE}: {args.run_dir}")
        if args.cmd == "preview" and args.serve is not None:
            refuse_legacy(RunState(args.run_dir), args.cmd)
            return args.fn(args)
        with run_lock(args.run_dir):
            refuse_legacy(RunState(args.run_dir), args.cmd)
            return args.fn(args)
    except (ValueError, KeyError, FileNotFoundError) as exc:
        sys.exit(f"{args.cmd} 失败: {exc}")

if __name__ == "__main__":
    main()
