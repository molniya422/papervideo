"""paperpipe.handoff — 子智能体交接信封与阶段溯源。

创建信封时登记合同与输入快照。show 派发时刷新尚未就绪的输入，finish 只核验，
不得用回传时的内容覆盖派发快照。通过后复用同一套核验逻辑检查缓存和调度状态。
"""
from __future__ import annotations

import glob
import json
import os
import re

from . import registry
from .util import atomic_write_json, generated_media, safe_rel_path, sha256_file, sha256_obj, utcnow

HANDOFF_SCHEMA = "paperpipe-handoff/1"
STATES = ("pending", "running", "waiting_for_review", "passed", "failed")
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _dir(ctx, handoff_id: str) -> str:
    # run_id 本身可以有 64 位，后面还要接阶段、角色与序号。查询不能创建空信封。
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", handoff_id):
        raise ValueError(f"非法 handoff_id: {handoff_id}")
    return ctx.out("handoffs", handoff_id)


def _read(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"{os.path.basename(path)} 应为 JSON 对象")
    return data


def stage_plan(ctx, stage: str) -> dict:
    """用同一套命名和路径规则生成信封、派发报告及核验所需的合同。"""
    result = {}
    for i, item in enumerate(registry.stage_contract(stage).get("handoff_plan") or [], 1):
        role = item["role"]
        hid = f"{ctx.rs.data['run_id']}-{stage}-{role}-{i:02d}"
        inputs = list(item.get("input_paths") or [])
        # 与 adapters._final_mp4 的旧版成片路径兼容。
        primary, legacy = "5-video-final/final.mp4", "4-video/final.mp4"
        if primary in inputs and not os.path.isfile(ctx.out(primary)) and os.path.isfile(ctx.out(legacy)):
            inputs[inputs.index(primary)] = legacy
        row = {**item, "stage": stage, "handoff_id": hid, "input_paths": inputs,
               "output_paths": [p.replace("<id>", hid) for p in item["output_paths"]]}
        if item.get("render_root"):
            cfg = ctx.cfg.get("render") or {}
            if ((cfg.get("composition") or ctx.cfg.get("route") == "remotion")
                    and not cfg.get("command") and cfg.get("mode") != "hyperframes"):
                row.update(task=item["remotion_task"], output_paths=item["remotion_output_paths"],
                           output_globs=[], render_sources=cfg.get("sources") or [])
            else:
                root = item["render_root"]
                cwd = safe_rel_path(ctx.run_dir, cfg.get("cwd") or root)
                for key in ("output_paths", "output_globs"):
                    row[key] = [safe_rel_path(ctx.run_dir, p.replace(root + "/", cwd + "/", 1))
                                for p in item.get(key, [])]
        result[role] = row
    return result


def _planned(ctx, hid: str) -> dict | None:
    for stage in registry.stage_names():
        if hid.startswith(f"{ctx.rs.data['run_id']}-{stage}-"):
            return next((h for h in stage_plan(ctx, stage).values() if h["handoff_id"] == hid), None)
    return None


def _digest(path, cache):
    if path not in cache:
        cache[path] = sha256_file(path)
    return cache[path]


def _manifest(ctx, paths, cache):
    """将目录快照展开到文件，避免漏掉 paper_src 下的新增或删除。"""
    out = {}
    for path in paths:
        rel = safe_rel_path(ctx.run_dir, path)
        base = ctx.out(rel)
        matches = glob.glob(rel, root_dir=ctx.run_dir) if glob.has_magic(rel) else [rel]
        if os.path.isdir(base):
            matches = (os.path.relpath(os.path.join(d, f), ctx.run_dir)
                       for d, _, files in os.walk(base) for f in files)
        for name in sorted(matches):
            rel_file = safe_rel_path(ctx.run_dir, name)
            if os.path.isfile(ctx.out(rel_file)):
                out[rel_file] = _digest(ctx.out(rel_file), cache)
    return out


def _reading(role: str, cache: dict) -> list:
    meta = next(a for a in registry.agents() if a["id"] == role)
    out = []
    for sid in meta.get("skills") or []:
        rel = f".zcode/skills/{sid}/SKILL.md"
        out.append({"skill": sid, "path": rel, "sha256": _digest(os.path.join(_ROOT, rel), cache)})
    return out


def _inputs(ctx, paths, reading, cache):
    inputs = _manifest(ctx, paths, cache)
    inputs.update({"skill:" + r["skill"]: r["sha256"] for r in reading})
    return inputs


def _source_snapshot(ctx, item, cache):
    """Remotion 源码可在工作区根目录，单独记录快照，产出清单仍严格相对 run。"""
    out = {}
    for spec in (item or {}).get("render_sources", []):
        prefix = "root:" if spec.startswith("root:") else ""
        base = ctx.root if prefix else ctx.run_dir
        pattern = safe_rel_path(base, spec.removeprefix(prefix))
        for p in glob.iglob(pattern, root_dir=base, recursive=True):
            rel = safe_rel_path(base, p)
            path = os.path.join(base, rel)
            if os.path.isfile(path) and not (not prefix and generated_media(rel)):
                out[prefix + rel] = _digest(path, cache)
    return out


def create(ctx, handoff_id: str, role: str, stage: str, task: str,
           input_paths: list, output_requirement: dict | None = None, *, cache=None) -> str:
    if role not in registry.agent_roles():
        raise ValueError(f"未注册的子智能体角色: {role}（见 registry/agents.yaml）")
    d = _dir(ctx, handoff_id)
    contract = _planned(ctx, handoff_id)
    requirement = dict(output_requirement or {})
    if contract:
        if (role, stage) != (contract["role"], contract["stage"]):
            raise ValueError(f"{handoff_id} 角色或阶段与合同不符")
        input_paths = contract["input_paths"]
        task = contract["task"]
        requirement.update(output=contract["output_paths"][0], outputs=contract["output_paths"])
    outputs = requirement.get("outputs") or ([requirement["output"]] if requirement.get("output") else [])
    agent = next(a for a in registry.agents() if a["id"] == role)
    prompt_path = agent.get("system_prompt")
    prompt_text = None
    if prompt_path:
        with open(os.path.join(os.path.dirname(__file__), prompt_path), encoding="utf-8") as f:
            prompt_text = f.read()
    cache = {} if cache is None else cache
    reading = _reading(role, cache)
    inputs = _inputs(ctx, input_paths, reading, cache)
    atomic_write_json(os.path.join(d, "request.json"), {
        "schema": HANDOFF_SCHEMA, "handoff_id": handoff_id, "role": role, "stage": stage,
        "task": task, "output_requirement": requirement, "output_paths": outputs,
        "output_globs": (contract or {}).get("output_globs", []),
        "render_sources": (contract or {}).get("render_sources", []),
        "input_paths": input_paths, "depends_on": (contract or {}).get("depends_on") or [],
        "system_prompt_file": prompt_path, "system_prompt": prompt_text, "required_reading": reading,
        "created_at": utcnow(), "state": "pending"})
    atomic_write_json(os.path.join(d, "input-manifest.json"), inputs)
    _set_state(d, "pending")
    return os.path.join("handoffs", handoff_id)


def _check_dependencies(ctx, item):
    if not item or not item.get("depends_on"):
        return
    statuses, _ = stage_status(ctx, item["stage"])
    blocked = [r for r in item["depends_on"] if statuses[r] != "passed"]
    if blocked:
        raise ValueError(f"{item['role']} 依赖未通过: {', '.join(blocked)}")


def show(ctx, handoff_id: str) -> dict:
    """派发入口。依赖就绪后绑定实际产物，失效的信封可由同一命令重新派发。"""
    item = _planned(ctx, handoff_id)
    state = get_state(ctx, handoff_id)
    if item and state not in ("running", "waiting_for_review"):
        _check_dependencies(ctx, item)
        if state != "passed" or _review(ctx, handoff_id, item, {}, passed=True)[0]:
            create(ctx, handoff_id, item["role"], item["stage"], item["task"], item["input_paths"])
    return _read(os.path.join(_dir(ctx, handoff_id), "request.json"))


def start(ctx, handoff_id: str) -> None:
    _check_dependencies(ctx, _planned(ctx, handoff_id))
    _set_state(_dir(ctx, handoff_id), "running")


def submit_response(ctx, handoff_id: str, response: dict, output_paths: list) -> None:
    """先落结构化回传，再对实际文件取哈希。fact_checker 的产物即本次 response.json。"""
    d = _dir(ctx, handoff_id)
    try:
        rels = [safe_rel_path(ctx.run_dir, p) for p in output_paths or []]
        if not rels or any(glob.has_magic(p) for p in rels):
            raise ValueError("必须列明产出文件")
        item = _planned(ctx, handoff_id)
        cache = {}
        atomic_write_json(os.path.join(d, "response.json"), {
            "schema": HANDOFF_SCHEMA, "handoff_id": handoff_id,
            "response": response, "render_sources": _source_snapshot(ctx, item, cache),
            "submitted_at": utcnow()})
        missing = [p for p in rels if not os.path.isfile(ctx.out(p))]
        if missing:
            raise FileNotFoundError(f"声明的产出文件不存在: {missing}")
        patterns = (item or {}).get("output_globs", [])
        atomic_write_json(os.path.join(d, "output-manifest.json"), _manifest(ctx, rels + patterns, cache))
    except (OSError, ValueError) as e:
        fail(ctx, handoff_id, str(e))
        raise
    _set_state(d, "waiting_for_review")


def fail(ctx, handoff_id: str, reason: str) -> None:
    d = _dir(ctx, handoff_id)
    atomic_write_json(os.path.join(d, "failure.json"), {"reason": reason, "failed_at": utcnow()})
    _set_state(d, "failed")


def response_problem(body) -> str | None:
    if not isinstance(body, dict) or not any(
            k not in ("verdict", "status") and v is not None and (not isinstance(v, str) or v.strip())
            for k, v in body.items()):
        return "回传须为含结论或证据的 JSON 对象，不能只有 verdict"
    for key in ("verdict", "status"):
        if str(body.get(key, "")).strip().lower() in {
                "fail", "failed", "reject", "rejected", "blocked", "corrections_needed", "needs_revision"}:
            return f"回传未通过: {body[key]}"
    if body.get("corrections") or body.get("failed_items"):
        return "回传仍有待修正项"
    return None


def _evidence(ctx, hid, item, passed):
    """校验交接记录本身，与某一个文件是否后来被修改分开判断。"""
    d = _dir(ctx, hid)
    req = _read(os.path.join(d, "request.json"))
    response = _read(os.path.join(d, "response.json"))
    inputs = _read(os.path.join(d, "input-manifest.json"))
    outputs = _read(os.path.join(d, "output-manifest.json"))
    if any(x.get("handoff_id") != hid or x.get("schema") != HANDOFF_SCHEMA for x in (req, response)):
        raise ValueError("信封 ID 或 schema 不匹配")
    role, stage = req["role"], req["stage"]
    if role not in registry.agent_roles() or (item and (role, stage) != (item["role"], item["stage"])):
        raise ValueError("角色或阶段与合同不符")
    digest = sha256_obj([req, inputs, response, outputs])
    if passed:
        state = _read(os.path.join(d, "state.json"))
        receipt = _read(ctx.out("receipts", "agents", hid + ".json"))
        if state.get("state") != "passed" or state.get("evidence_hash") != digest:
            raise ValueError("交接证据哈希不一致或缺失")
        expected = {"agent_id": hid, "role": role, "stage": stage, "status": "passed",
                    "kind": "agent", "output_paths": list(outputs)}
        if any(receipt.get(k) != v for k, v in expected.items()):
            raise ValueError("agent receipt 与交接不一致")
    return req, response, inputs, outputs, digest


def _review(ctx, hid, item, cache, *, passed=False):
    """返回 (问题、产出清单、证据指纹)。复验只读，不重发凭据。"""
    problems = []
    try:
        req, response, inputs, outputs, digest = _evidence(ctx, hid, item, passed)
        role, stage = req["role"], req["stage"]
        body = response.get("response")
        issue = response_problem(body)
        if issue:
            problems.append(issue)
        elif role == "fact_checker" and "deep_read_snapshot_sha256" in body:
            if body["deep_read_snapshot_sha256"] != inputs.get("2-xray/deep-read.md"):
                problems.append("fact_checker 核对的稿件与派发快照不一致")
        # 在途任务按磁盘技能复核。通过后使用已封存的版本，允许复盘按要求写回技能。
        reading = req["required_reading"] if passed else _reading(role, cache)
        paths = (item or req)["input_paths"]
        if reading != req.get("required_reading") or _inputs(ctx, paths, reading, cache) != inputs:
            problems.append(f"派发后输入或技能哈希变更，请重新 handoff show {hid} 后派发")
        required = set((item or req)["output_paths"])
        required.update(_manifest(ctx, (item or req).get("output_globs", []), cache))
        if not outputs or not required.issubset(outputs):
            problems.append(f"缺少合同产出: {sorted(required - outputs.keys())}")
        if item and "render_sources" in item:
            sources = _source_snapshot(ctx, item, cache)
            if not sources or response.get("render_sources") != sources:
                problems.append("Remotion 合成源码已变更或 render.sources 未匹配到文件")
        for p, h in outputs.items():
            if safe_rel_path(ctx.run_dir, p) != p or not os.path.isfile(ctx.out(p)):
                problems.append(f"产出缺失或路径非法: {p}")
            elif _digest(ctx.out(p), cache) != h:
                if passed and _superseded(ctx, stage, p, cache):
                    continue
                problems.append(f"产出哈希不一致（交接后被改动）: {p}")
        return problems, outputs, digest
    except (OSError, ValueError, KeyError, TypeError) as e:
        return [f"交接证据不完整: {e}"], {}, None


def _superseded(ctx, stage, path, cache):
    """同一路径有后续写入窗口时，仅认可后续合同中已核验的版本（如登记表）。"""
    stages = registry.stage_names()
    for later in stages[stages.index(stage) + 1:]:
        for item in stage_plan(ctx, later).values():
            if path not in item["output_paths"]:
                continue
            try:
                _, _, _, outputs, _ = _evidence(ctx, item["handoff_id"], item, passed=True)
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if outputs.get(path) == _digest(ctx.out(path), cache):
                return True
    return False


def verify(ctx, handoff_id: str) -> tuple[bool, list, list]:
    """核验当前快照与完整合同。失败可重派，成功才写 agent receipt。"""
    d = _dir(ctx, handoff_id)
    item = _planned(ctx, handoff_id)
    state = get_state(ctx, handoff_id)
    if state not in ("waiting_for_review", "passed"):
        return False, ["尚未提交待核验回传"], []
    problems, outputs, digest = _review(ctx, handoff_id, item, {}, passed=state == "passed")
    try:
        _check_dependencies(ctx, item)
    except ValueError as e:
        problems.append(str(e))
    if problems:
        fail(ctx, handoff_id, "；".join(problems))
        return False, problems, []
    if state != "passed":
        from .receipts import write_agent_receipt
        req = _read(os.path.join(d, "request.json"))
        write_agent_receipt(ctx, req["stage"], handoff_id, req["role"], list(outputs),
                            note=f"handoff verified @ {utcnow()}")
        _set_state(d, "passed", evidence_hash=digest)
    return True, [], list(outputs)


def _stage_evidence(ctx, stage):
    """按依赖顺序复核。每次调用只读取一遍共用的源文件或成片，禁止跨调用缓存。"""
    from .dispatch import topo_order
    plan = stage_plan(ctx, stage)
    states, issues, manifests, cache = {}, {}, {}, {}
    for role in topo_order(stage):
        item = plan[role]
        hid = item["handoff_id"]
        try:
            state = get_state(ctx, hid)
        except (OSError, KeyError, ValueError):
            state = "missing"
        if state == "passed":
            problems, outputs, _ = _review(ctx, hid, item, cache, passed=True)
            blocked = [r for r in item.get("depends_on") or [] if states[r] != "passed"]
            if blocked:
                problems.append(f"依赖未通过: {', '.join(blocked)}")
            if problems:
                state = "stale"
                issues[role] = problems
            else:
                manifests[role] = outputs
        states[role] = state
    return states, issues, manifests


def stage_status(ctx, stage: str) -> tuple[dict, dict]:
    """已通过的信封若凭据失效，标为 stale 供重新派发。"""
    states, issues, _ = _stage_evidence(ctx, stage)
    return states, issues


def trace_check(ctx, stage: str, artifacts: list) -> list:
    """按阶段合同、责任角色、精确路径核验，不接受同名文件或其他角色的附加产出。"""
    owners = {path: role for role, item in stage_plan(ctx, stage).items() for path in item["output_paths"]}
    _, issues, manifests = _stage_evidence(ctx, stage)
    problems = []
    for rel in artifacts:
        if not os.path.isfile(ctx.out(rel)):
            continue  # 存在性由 schemas 和阶段合同检查
        owner = owners.get(rel)
        if any(rel in paths and (not owner or owner == role) for role, paths in manifests.items()):
            continue
        details = "；".join(issues.get(owner, [])) or f"请派发 {owner or stage}"
        problems.append(f"{rel} 未溯源到对应 passed handoff（{details}）")
    return problems


def get_state(ctx, handoff_id: str) -> str:
    state = _read(os.path.join(_dir(ctx, handoff_id), "state.json"))["state"]
    if state not in STATES:
        raise ValueError(f"非法 handoff 状态: {state}")
    return state


def list_handoffs(ctx) -> list:
    d = ctx.out("handoffs")
    if not os.path.isdir(d):
        return []
    out, effective = [], {}
    ids = sorted(os.listdir(d))
    for stage in registry.stage_names():
        plan = stage_plan(ctx, stage)
        if not any(h["handoff_id"] in ids for h in plan.values()):
            continue
        states, _ = stage_status(ctx, stage)
        effective.update({h["handoff_id"]: states[role] for role, h in plan.items()})
    for hid in ids:
        if os.path.isfile(os.path.join(d, hid, "state.json")):
            try:
                state = effective.get(hid) or get_state(ctx, hid)
            except (OSError, KeyError, ValueError):
                state = "invalid"
            out.append({"handoff_id": hid, "state": state})
    return out


def _set_state(d: str, state: str, **metadata):
    assert state in STATES, state
    atomic_write_json(os.path.join(d, "state.json"), {"state": state, "updated_at": utcnow(), **metadata})
