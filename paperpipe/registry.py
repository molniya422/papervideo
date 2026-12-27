"""paperpipe.registry — 单一注册表（routes/skills/agents/contracts.yaml）。

所有路由、技能合法性、阶段合同（requires/技能/产物/机器门/人工门/子智能体）、
target 终止阶段都以本目录四份 YAML 为唯一事实源；文档与 validate 从这里读取。

YAML 解析为自研子集（零第三方依赖）：支持嵌套映射、`- ` 列表（标量/映射）、
行内列表 `[a, b]`、引号、# 注释。缩进必须用空格。
"""
from __future__ import annotations
import functools, json, os, re

REG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "registry")

# ────────────────────────── YAML 子集解析 ──────────────────────────
def _scalar(v: str):
    v = v.strip()
    if v.startswith("[") and v.endswith("]"):
        inner = v[1:-1].strip()
        return [_scalar(x) for x in _split_inline(inner)] if inner else []
    if v.startswith("{") and v.endswith("}"):
        inner = v[1:-1].strip()
        out = {}
        for part in _split_inline(inner):
            k, _, val = part.partition(":")
            out[k.strip()] = _scalar(val)
        return out
    if v.startswith('"') and v.endswith('"'):
        # 设计器使用 JSON 字符串转义，旧配置可能含未转义的 Windows 路径。
        try:
            return json.loads(v)
        except json.JSONDecodeError:
            return v[1:-1]
    if v.startswith("'") and v.endswith("'"):
        return v[1:-1]
    if v.lower() in ("true", "false"):
        return v.lower() == "true"
    if v in ("null", "~", ""):
        return None
    if re.fullmatch(r"-?\d+", v):
        return int(v)
    if re.fullmatch(r"-?\d+\.\d+", v):
        return float(v)
    return v

def _split_inline(s: str) -> list:
    out, buf, q = [], "", None
    escaped = False
    for ch in s:
        if q:
            buf += ch
            if escaped:
                escaped = False
            elif ch == "\\" and q == '"':
                escaped = True
            elif ch == q:
                q = None
        elif ch in "\"'":
            q = ch; buf += ch
        elif ch == ",":
            out.append(buf.strip()); buf = ""
        else:
            buf += ch
    if buf.strip():
        out.append(buf.strip())
    return out

def _strip_comment(line: str) -> str:
    out, q = "", None
    escaped = False
    for ch in line:
        if q:
            out += ch
            if escaped:
                escaped = False
            elif ch == "\\" and q == '"':
                escaped = True
            elif ch == q:
                q = None
        elif ch in "\"'":
            q = ch; out += ch
        elif ch == "#" and (not out or out[-1].isspace()):
            break
        else:
            out += ch
    return out.rstrip()

def _parse_block(lines: list[tuple[int, str]], i: int, indent: int):
    """解析 indent 层的块（映射或列表），返回 (obj, next_i)。"""
    if i < len(lines) and lines[i][0] == indent and lines[i][1].startswith("- "):
        lst = []
        while i < len(lines) and lines[i][0] == indent and lines[i][1].startswith("- "):
            item = lines[i][1][2:].strip()
            i += 1
            m = re.match(r"^([\w.\-]+):(.*)$", item)
            if m and m.group(2).strip() == "":
                d, sub = {}, _parse_block(lines, i, indent + 2)[0] if i < len(lines) and lines[i][0] > indent else None
                if sub is not None:
                    d[m.group(1)] = sub
                    i = _skip_subtree(lines, i, indent)
                else:
                    d[m.group(1)] = None
                # 同一条目的后续键（缩进 > indent 的映射行）
                while i < len(lines) and lines[i][0] > indent and not lines[i][1].startswith("- "):
                    ind2, txt2 = lines[i]
                    k2, _, v2 = txt2.partition(":")
                    if v2.strip() == "":
                        sub2, i = _parse_block(lines, i + 1, ind2 + 1)
                        d[k2] = sub2
                    else:
                        d[k2.strip()] = _scalar(v2)
                        i += 1
                lst.append(d)
            elif m:
                d = {m.group(1): _scalar(m.group(2))}
                while i < len(lines) and lines[i][0] > indent and not lines[i][1].startswith("- "):
                    ind2, txt2 = lines[i]
                    k2, _, v2 = txt2.partition(":")
                    if v2.strip() == "":
                        sub2, i = _parse_block(lines, i + 1, ind2 + 1)
                        d[k2] = sub2
                    else:
                        d[k2.strip()] = _scalar(v2)
                        i += 1
                lst.append(d)
            else:
                lst.append(_scalar(item))
        return lst, i
    mp: dict = {}
    while i < len(lines) and lines[i][0] == indent and not lines[i][1].startswith("- "):
        key, _, val = lines[i][1].partition(":")
        key, val = key.strip(), val.strip()
        i += 1
        if val == "":
            if i < len(lines) and lines[i][0] > indent:
                sub, i = _parse_block(lines, i, lines[i][0])
                mp[key] = sub
            else:
                mp[key] = None
        else:
            mp[key] = _scalar(val)
    return mp, i

def _skip_subtree(lines, i, indent) -> int:
    while i < len(lines) and lines[i][0] > indent:
        i += 1
    return i

def parse_yaml(text: str):
    lines = []
    for raw in text.splitlines():
        line = _strip_comment(raw.replace("\t", "  "))
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        # 未加引号的多行标量（注册表中的 task / forbidden / route_hints）。
        # 保留后续文本，避免把缩进的续行误读成另一条空映射。
        if lines and indent > lines[-1][0] and not line.lstrip().startswith("- "):
            prev_indent, prev = lines[-1]
            key, sep, value = prev.partition(":")
            key_indent = prev_indent + (2 if key.startswith("- ") else 0)
            if sep and value.strip() and indent > key_indent:
                lines[-1] = (prev_indent, prev + " " + line.strip())
                continue
        lines.append((indent, line.strip()))
    obj, end = _parse_block(lines, 0, 0)
    if end != len(lines):
        raise ValueError(f"YAML 缩进或结构错误: {lines[end][1][:70]}")
    return obj

# ────────────────────────── 加载与查询 ──────────────────────────
@functools.lru_cache(maxsize=1)
def _raw() -> dict:
    out = {}
    for name in ("routes", "skills", "agents", "contracts"):
        p = os.path.join(REG_DIR, f"{name}.yaml")
        with open(p, encoding="utf-8") as f:
            out[name] = parse_yaml(f.read())
    return out

def routes() -> list:
    return _raw()["routes"]["routes"]

def skills() -> dict:
    """id -> 技能条目（pipeline 全字段条目与 catalog 简条目合并）。"""
    s = _raw()["skills"]
    merged = {}
    for grp in ("pipeline", "catalog"):
        for e in s.get(grp, []) or []:
            merged[e["id"]] = {**e, "group": grp if grp == "catalog" else e.get("group", grp)}
    return merged

def skill_ids() -> set:
    return set(skills())

def is_skill(sid: str) -> bool:
    return sid in skill_ids()

def agents() -> list:
    return _raw()["agents"]["agents"]

def agent_roles() -> set:
    return {a["id"] for a in agents()}

def targets() -> dict:
    return _raw()["contracts"]["targets"]

def target_stages(target: str) -> list:
    t = targets().get(target)
    if not t:
        raise KeyError(f"未知 target: {target}（可选: {', '.join(targets())}）")
    return list(t["stages"])

def terminal_stage(target: str) -> str:
    return targets()[target]["terminal"]

def stage_names() -> list:
    """全序（拓扑序）= contracts.stages 键序。"""
    return list(_raw()["contracts"]["stages"].keys())

def stage_contract(stage: str) -> dict:
    return _raw()["contracts"]["stages"][stage]

def requires(stage: str) -> list:
    return list(stage_contract(stage).get("requires", []))

def conditional_skills(stage: str) -> list:
    return list(stage_contract(stage).get("conditional_skills", []) or [])

def primary_skill(stage: str) -> str | None:
    return stage_contract(stage).get("primary_skill")

# ────────────────────────── 触发条件谓词（Round 4：条件触发从散文变机器可判） ──────────────────────────
# 语法：空格分隔的原子，全部满足才算触发。原子：
#   always                     无条件触发
#   input=arxiv|pdf|dir        输入源类型（与 AcquireAdapter.plan 同规则）
#   route=<v> / route!=<v>     运行路线（cfg.route）
#   target=<t>                 流水线 target
#   file=<rel>                 run 目录下存在该文件/目录
#   cfg:<dotted>=<v>           配置点路径等于标量（true/false/数字/字符串）
#   physics_sim                enriched_spec.json 有场景声明 physics_sim: true（Blender 物理模拟硬触发）
#   video_target               target 含 render 阶段（即"有视频交付目标"——md/figures 不触发）
_TRIG_ATOM = re.compile(r"^(always|physics_sim|video_target|(input|route|target)(!=|=)(\S+)|(file)=(\S+)|(cfg):([\w.]+)(=)(\S+))$")

def parse_trigger(expr) -> list[str]:
    """解析并校验 trigger_when 表达式；语法错 → ValueError（validate 阶段即拦截）。"""
    if not expr or not str(expr).strip():
        return []
    atoms = []
    for a in str(expr).split():
        if not _TRIG_ATOM.match(a):
            raise ValueError(f"trigger_when 原子非法: {a}（expr={expr}）")
        atoms.append(a)
    return atoms

def validate_registry(root: str | None = None) -> list:
    """注册表自检：阶段引用/requires 合法、技能 id 已注册、agent 角色合法、
    target 终止阶段在集合内；root 给定时额外做 skills.yaml ↔ 本地技能目录双向差集。"""
    problems = []
    stages = set(stage_names())
    from .dispatch import topo_order
    for agent in agents():
        for sid in agent.get("skills", []):
            if not is_skill(sid):
                problems.append(f"agent {agent['id']}: 未注册技能 {sid}")
        prompt = agent.get("system_prompt")
        if prompt and not os.path.isfile(os.path.join(os.path.dirname(REG_DIR), prompt)):
            problems.append(f"agent {agent['id']}: 缺提示词 {prompt}")
    for t, spec in targets().items():
        if spec["terminal"] not in spec["stages"]:
            problems.append(f"target {t}: 终止阶段 {spec['terminal']} 不在阶段集合内")
        for s in spec["stages"]:
            if s not in stages:
                problems.append(f"target {t}: 未知阶段 {s}")
    for name in stage_names():
        c = stage_contract(name)
        for r in c.get("requires", []):
            if r not in stages:
                problems.append(f"stage {name}: requires 未知阶段 {r}")
            elif stage_names().index(r) >= stage_names().index(name):
                problems.append(f"stage {name}: requires {r} 不是前置（拓扑序错误）")
        sid = c.get("primary_skill")
        if sid and not is_skill(sid):
            problems.append(f"stage {name}: primary_skill {sid} 未注册")
        for e in c.get("conditional_skills", []) or []:
            if not is_skill(e["skill"]):
                problems.append(f"stage {name}: 条件技能 {e['skill']} 未注册")
            for f in ("trigger", "required_output", "acceptance", "on_fail"):
                if not e.get(f):
                    problems.append(f"stage {name}: 条件技能 {e['skill']} 缺字段 {f}")
            try:
                parse_trigger(e.get("trigger_when"))
            except ValueError as ve:
                problems.append(f"stage {name}: 条件技能 {e['skill']} {ve}")
            if e.get("hard") and e.get("optional"):
                problems.append(f"stage {name}: 条件技能 {e['skill']} hard 与 optional 互斥")
            for field in ("receipt_inputs", "receipt_outputs"):
                paths = e.get(field, [])
                if not isinstance(paths, list) or not all(isinstance(p, str) and p.strip() for p in paths):
                    problems.append(f"stage {name}: 条件技能 {e['skill']} 的 {field} 须为文件路径列表")
        for a in c.get("subagents", []) or []:
            if a not in agent_roles():
                problems.append(f"stage {name}: 子智能体 {a} 未注册")
        plan = c.get("handoff_plan") or []
        if len({h.get("role") for h in plan}) != len(plan):
            problems.append(f"stage {name}: handoff_plan 角色重复")
        for i, h in enumerate(plan):
            if h.get("role") not in agent_roles():
                problems.append(f"stage {name}: handoff_plan[{i}] 角色 {h.get('role')} 未注册进 agents.yaml")
            if not h.get("task") or not h.get("output_paths"):
                problems.append(f"stage {name}: handoff_plan[{i}] ({h.get('role')}) 缺 task/output_paths")
        try:
            topo_order(name)
        except (ValueError, KeyError) as exc:
            problems.append(f"stage {name}: {exc}")
    for r in routes():
        if r["target"] not in targets():
            problems.append(f"route {r['id']}: 未知 target {r['target']}")
        elif r.get("terminal") != terminal_stage(r["target"]):
            problems.append(f"route {r['id']}: terminal 与 target 不一致")
        for sid in r.get("skills", []) or []:
            if not is_skill(sid):
                problems.append(f"route {r['id']}: 技能 {sid} 未注册")
    if root:
        cand1 = os.path.join(root, ".zcode", "skills")
        cand2 = os.path.join(root, "skills")   # 工作区包安装布局
        skills_dir = cand1 if os.path.isdir(cand1) else cand2
        local = {e.name for e in os.scandir(skills_dir) if e.is_dir()} if os.path.isdir(skills_dir) else set()
        reg = skill_ids()
        manifest = os.path.join(root, "pack", "paper-explain-skills-pack.json")
        if os.path.isfile(manifest):
            with open(manifest, encoding="utf-8-sig") as f:
                meta = json.load(f)
            dirs = meta["install"]["skillDirs"]
            if set(dirs) != reg or meta.get("count") != len(dirs) or len(dirs) != len(reg):
                problems.append(f"技能包与注册表不一致: {sorted(set(dirs) ^ reg)}，请核对 count 和重复项")
        for miss in sorted(local - reg):
            problems.append(f"本地技能未注册进 skills.yaml: {miss}")
        for extra in sorted(reg - local):
            problems.append(f"skills.yaml 注册了但本地缺失: {extra}")
    return problems
