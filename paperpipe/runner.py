"""paperpipe.runner — DAG 执行 v2：前置门禁 / 输入指纹缓存 / 新状态停机规则 / receipt 验证。

停机规则（不可越过的门）：
- 阶段启动前：所有 requires ∈ {passed, not_applicable}，否则 skipped_by_prerequisite 审计事件并停止；
- waiting_for_agent / waiting_for_human / failed_retryable / failed_permanent 一律停止下游；
- target 不含的阶段 → not_applicable（一次性，含审计事件）；
- 阶段 passed 前：receipts.verify_stage() 验证技能凭据，缺失 → waiting_for_agent（补凭据后 resume）。
指纹 = sha256(阶段名 + 执行器版本 + 配置切片 + 阶段输入文件实时哈希 + 上游阶段指纹)。
"""
from __future__ import annotations
import glob as globmod
import os, time, traceback
from contextlib import contextmanager
from contextvars import ContextVar

from . import registry, receipts
from .adapters import (ADAPTERS, RuntimeCtx, StageError, VERSION,
                       ensure_stage_handoffs, stage_handoffs_passed)
from .state import RunState, LOCK_FILE, LOG_FILE
from .util import (FileLock, atomic_append_jsonl, utcnow, sha256_file, sha256_obj,
                   env_summary, generated_media, source_files, source_kind)

def log(rs: RunState, level: str, stage: str, event: str, **data):
    atomic_append_jsonl(os.path.join(rs.run_dir, LOG_FILE),
                        {"ts": utcnow(), "level": level, "stage": stage, "event": event, **data})

def _glob_hash(ctx: RuntimeCtx, pattern: str, out: dict, *, render=False) -> None:
    base = ctx.root if pattern.startswith("root:") else ctx.run_dir
    pat = pattern[5:] if pattern.startswith("root:") else pattern
    matches = sorted(globmod.glob(os.path.join(base, pat), recursive=True)) if any(c in pat for c in "*?[") else (
        [os.path.join(base, pat)] if os.path.exists(os.path.join(base, pat)) else [])
    for p in matches:
        if os.path.isfile(p):
            try:
                rel = os.path.relpath(p, ctx.run_dir).replace("\\", "/")
            except ValueError:  # Windows 的外部素材可能位于另一盘符
                rel = os.path.abspath(p).replace("\\", "/")
            if rel not in out and not (render and generated_media(rel)):
                out[rel] = sha256_file(p)

def input_hashes(ctx: RuntimeCtx, name: str) -> dict:
    hashes = {}
    for pattern in ADAPTERS[name].inputs(ctx):
        _glob_hash(ctx, pattern, hashes, render=name == "render")
    return hashes

def fingerprint(ctx: RuntimeCtx, name: str) -> str:
    inputs = input_hashes(ctx, name)
    active = registry.target_stages(ctx.rs.data["target"])
    up = {u: ctx.rs.stage(u)["input_hash"] for u in registry.requires(name) if u in active}
    cfg = ctx.cfg
    if name == "acquire" and source_kind(ctx.rs.data["source"]) != "arxiv":
        files = source_files(ctx.rs.data["source"])
        inputs = {rel: sha256_file(p) for rel, p in files.items()}
    if name == "publish":
        pub = ctx.rs.data["publish"]
        cfg_slice = {"publish": cfg.get("publish"), "review": ctx.rs.data["review"],
                     "intent": {k: pub.get(k) for k in ("enabled", "dry_run", "confirmed_run_id")}}
    elif name == "render":
        cfg_slice = {"render": cfg.get("render"), "route": cfg.get("route")}
    elif name == "qa":
        cfg_slice = {"qa": cfg.get("qa")}
    else:
        cfg_slice = {k: v for k, v in cfg.items() if k not in ("publish", "render", "qa", "limits", "target")}
    if name == "brief":
        cfg_slice["title"] = ctx.rs.data.get("title")
    return sha256_obj({"stage": name, "ver": VERSION, "source": ctx.rs.data["source"],
                       "contract": registry.stage_contract(name),
                       "inputs": inputs, "upstream": up, "cfg": cfg_slice})

def topo_sort(stages: list[str]) -> list[str]:
    """按注册表拓扑序重排（忽略用户传入顺序）。"""
    order = registry.stage_names()
    requested = set(stages)
    known = [s for s in order if s in requested]
    unknown = [s for s in stages if s not in order]
    if unknown:
        raise KeyError(f"未知阶段: {', '.join(unknown)}（可选: {', '.join(order)}）")
    return known

def check_prerequisites(ctx: RuntimeCtx, name: str) -> None:
    ok, unmet = _prereq_ok(ctx, name)
    if not ok:
        raise SystemExit(f"阶段 {name} 前置不满足: {', '.join(unmet)}，先完成前置或 resume")

def refuse_legacy(rs: RunState, command: str):
    if rs.is_legacy:
        raise SystemExit(
            f"拒绝执行 {command}：这是旧 schema（{rs.data.get('schema')}）的 legacy run，"
            f"缺少 receipt/handoff 数据，无法满足 v2 门禁。"
            f"保留旧版，使用新的 --run-id 初始化。")

_held = ContextVar("paperpipe_run_lock", default=None)

@contextmanager
def run_lock(run_dir: str):
    """CLI 在读状态前获取锁，阶段可复用同一次调用的锁。竞争者不能写回旧状态。"""
    path = os.path.realpath(os.path.join(run_dir, LOCK_FILE))
    if _held.get() == path:
        yield
        return
    lock = FileLock(path)
    if not lock.acquire(wait=10):
        raise SystemExit("此 run 正在执行，未修改状态。稍后 resume")
    token = _held.set(path)
    try:
        yield
    finally:
        _held.reset(token)
        lock.release()

def evidence_problems(ctx: RuntimeCtx, name: str) -> list[str]:
    ok, bad = stage_handoffs_passed(ctx, name)
    problems = [] if ok else ["子智能体 handoff 未完成: " + "; ".join(bad)]
    dry_run = name == "publish" and not ctx.rs.data["publish"].get("uploaded")
    return problems + receipts.verify_stage(ctx, name, before_upload=dry_run)

def verify_previous(ctx: RuntimeCtx, selected: list[str]):
    """只读核对单跑命令没有重走的祖先，防止引用旧状态跨过已变化的前置门。"""
    required = set()
    active = registry.target_stages(ctx.rs.data["target"])
    for stage in reversed(active):
        if stage in selected or stage in required:
            required.update(registry.requires(stage))
    for stage in active:
        if stage not in required or stage in selected:
            continue
        st = ctx.rs.stage(stage)
        reason = None
        if st["status"] != "passed":
            reason = st["status"]
        elif st["input_hash"] != fingerprint(ctx, stage):
            reason = "输入已变更"
        else:
            check = ADAPTERS[stage].check(ctx)
            if check.status != "passed":
                reason = check.error.message if check.error else check.status
            else:
                reason = "; ".join(evidence_problems(ctx, stage))
        if reason:
            raise SystemExit(f"前置阶段 {stage} 需要复验（{reason}），请先 resume")

def run_stage(ctx: RuntimeCtx, name: str) -> str:
    with run_lock(ctx.run_dir):
        return _run_stage(ctx, name)

def _run_stage(ctx: RuntimeCtx, name: str) -> str:
    ad, rs = ADAPTERS[name], ctx.rs
    st = rs.stage(name)
    if not ad.for_target(ctx):
        if st["status"] != "not_applicable":
            st.update(input_hash=None, attempts=0, cached=False)
            rs.set_status(name, "not_applicable")
            rs.record_audit("not_applicable", {"stage": name, "target": rs.data["target"]})
            log(rs, "info", name, "not_applicable", target=rs.data["target"])
        return "not_applicable"
    fp = fingerprint(ctx, name)
    retries = ctx.cfg["limits"]["retries"]
    st["max_attempts"] = retries
    explicit_upload = name == "publish" and ctx.publish_confirmed

    def waiting(status, err):
        st.update(input_hash=fp, attempts=0, cached=False)
        rs.set_status(name, status, {"cls": err.cls, "message": err.message} if err else None)
        return status

    if st["status"] == "passed" and st["input_hash"] == fp and not explicit_upload:
        chk = ad.check(ctx)
        if chk.status == "passed":
            problems = evidence_problems(ctx, name)
            if problems:
                ensure_stage_handoffs(ctx, name)
                log(rs, "warn", name, "cache_evidence_stale", problems=problems)
                return waiting("waiting_for_agent", StageError("agent", "; ".join(problems)))
            if not st["cached"]:
                st["cached"] = True
                rs.save()
            log(rs, "info", name, "cache_hit")
            return "passed"
        log(rs, "warn", name, "stale_pass_downgrade", check=chk.status,
            message=chk.error.message if chk.error else None)
        st.update(status="pending", attempts=0)
    if st["input_hash"] != fp or st["status"] in ("running", "not_applicable", "passed"):
        if st["input_hash"] and st["input_hash"] != fp:
            st["history"].append({"ts": utcnow(), "event": "invalidated",
                                  "old_hash": st["input_hash"], "new_hash": fp})
            log(rs, "info", name, "invalidated_by_input_change")
        st.update(status="pending", attempts=0, error=None)
    if st["status"].startswith("failed_") and st["attempts"] >= retries:
        log(rs, "warn", name, "attempts_exhausted_no_reevaluation")
        return st["status"]
    if st["status"] in ("waiting_for_agent", "waiting_for_human", "pending"):
        st["attempts"] = 0
    st.update(input_hash=fp, cached=False)
    while True:
        try:
            rs.set_status(name, "running")
            log(rs, "info", name, "plan", plan=ad.plan(ctx))
            ensure_stage_handoffs(ctx, name)
            if name in ("render", "publish"):
                # 渲染、上传有外部副作用，必须先验证派发结果。
                ok, bad = stage_handoffs_passed(ctx, name)
                if not ok and (name == "render" or explicit_upload):
                    raise StageError("agent", "子智能体 handoff 未完成: " + "; ".join(bad))
                if name == "render" or explicit_upload:
                    problems = receipts.verify_stage(ctx, name, before_render=name == "render",
                                                     before_upload=explicit_upload)
                    if problems:
                        raise StageError("agent", "; ".join(problems))
            result = ad.run(ctx)
            log(rs, "info", name, "run", status=result.status, data=result.data)
            if result.status == "passed":
                result = ad.check(ctx)
                log(rs, "info", name, "check", status=result.status,
                    error=result.error.message if result.error else None)
            if result.status == "passed":
                problems = evidence_problems(ctx, name)
                if problems:
                    log(rs, "warn", name, "evidence_missing", problems=problems)
                    return waiting("waiting_for_agent", StageError("agent", "; ".join(problems)))
                rs.set_status(name, "passed")
                return "passed"
            if result.status in ("waiting_for_agent", "waiting_for_human"):
                return waiting(result.status, result.error)
            last_err = result.error or StageError("permanent", "阶段检查失败")
        except StageError as e:
            last_err = e
            log(rs, "error", name, "stage_error", cls=e.cls, message=e.message)
            if e.cls in ("agent", "human"):
                return waiting("waiting_for_" + e.cls, e)
        except Exception as e:
            last_err = StageError("transient", f"{type(e).__name__}: {e}")
            log(rs, "error", name, "unhandled", message=str(e), trace=traceback.format_exc()[-1500:])
        # 上传可能已在远端完成，不能在超时或本地写盘失败时自动重发。
        if last_err.cls != "transient" or st["attempts"] >= retries or explicit_upload:
            break
        wait = 2 ** st["attempts"]
        log(rs, "warn", name, "retry_backoff", wait_s=wait)
        time.sleep(wait)
    status = "failed_retryable" if last_err.cls == "transient" else "failed_permanent"
    rs.set_status(name, status, {"cls": last_err.cls, "message": last_err.message})
    return status

def _prereq_ok(ctx: RuntimeCtx, name: str) -> tuple[bool, list]:
    active = registry.target_stages(ctx.rs.data["target"])
    unmet = [f"{r}={ctx.rs.stage(r)['status']}" for r in registry.requires(name)
             if name in active and r in active and ctx.rs.stage(r)["status"] != "passed"]
    return (not unmet), unmet

def run_all(ctx: RuntimeCtx, only: list[str] | None = None, stop_on_fail: bool = True) -> dict:
    log(ctx.rs, "info", "runner", "env", env=env_summary(ctx.root))
    results = {}
    stages = topo_sort(only) if only else registry.stage_names()
    for name in stages:
        ok, unmet = _prereq_ok(ctx, name)
        if not ok:
            ctx.rs.record_audit("skipped_by_prerequisite", {"stage": name, "unmet": unmet})
            log(ctx.rs, "warn", name, "skipped_by_prerequisite", unmet=unmet)
            results[name] = "skipped_by_prerequisite"
            if stop_on_fail:
                log(ctx.rs, "warn", "runner", "stop_by_prerequisite", blocked_stage=name)
            break
        results[name] = run_stage(ctx, name)
        if results[name] in ("waiting_for_agent", "waiting_for_human",
                             "failed_retryable", "failed_permanent"):
            log(ctx.rs, "warn", name, "runner_stop_on_state", state=results[name])
            break
    log(ctx.rs, "info", "runner", "done", results=results)
    return results

def retry_stage(ctx: RuntimeCtx, name: str) -> str:
    """显式重试：同样过前置门禁；只重置目标阶段。"""
    if name not in ADAPTERS:
        raise SystemExit(f"未知阶段: {name}（可选: {', '.join(ADAPTERS)}）")
    check_prerequisites(ctx, name)
    st = ctx.rs.stage(name)
    st["status"] = "pending"
    st["attempts"] = 0
    st["error"] = None
    ctx.rs.save()
    return run_stage(ctx, name)
