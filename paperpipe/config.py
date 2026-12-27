"""paperpipe.config — 配置加载（内嵌默认 + 项目 paperpipe.yaml 覆盖）。"""
from __future__ import annotations
import copy, json, os

DEFAULTS = {
    "mode": "auto",
    "target": "video",
    "audience": "general-tech",
    "defaults": {
        "visual_language": "blueprint",
        "accent": "cold-blue",
        "motion": "precise",
        "voice": "zh-male",
        "duration": "5-7m",
        "aspect": "16:9",
    },
    "reader_profile": {"math": "basic", "hands_on": "basic"},
    "route": "auto",
    "publish": {"enabled": False, "dry_run": True},
    "limits": {"retries": 3, "paper_concurrency": 2, "tts_concurrency": 4},
}

def _deep_merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out

def load_config(root: str, run_dir: str | None = None, overrides: dict | None = None) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    for directory in dict.fromkeys(d for d in (root, run_dir) if d):
        for name in ("paperpipe.yaml", "paperpipe.json"):
            cand = os.path.join(directory, name)
            if os.path.isfile(cand):
                with open(cand, encoding="utf-8-sig") as f:
                    obj = _mini_yaml(f.read()) if name.endswith(".yaml") else json.load(f)
                if not isinstance(obj, dict):
                    raise ValueError(f"{cand} 顶层必须为映射")
                cfg = _deep_merge(cfg, obj)
    cfg = _deep_merge(cfg, overrides)
    for key in ("limits", "publish", "render", "defaults", "reader_profile", "design", "qa"):
        if key in cfg and not isinstance(cfg[key], dict):
            raise ValueError(f"{key} 必须为配置映射")
    retries = cfg["limits"]["retries"]
    if type(retries) is not int or retries < 1:
        raise ValueError("limits.retries 必须为正整数")
    forbidden = cfg.get("design", {}).get("forbidden", [])
    if not isinstance(forbidden, list) or not all(isinstance(item, str) for item in forbidden):
        raise ValueError("design.forbidden 必须为字符串列表（每条一行）")
    for key, field in (("render", "sources"), ("render", "command"), ("publish", "command")):
        value = cfg.get(key, {}).get(field, [])
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ValueError(f"{key}.{field} 必须为字符串列表，数字参数需加引号")
    render = cfg.get("render", {})
    if cfg.get("route") == "auto":
        if render.get("mode") == "hyperframes" or render.get("command"):
            cfg["route"] = "hyperframes"
        elif render.get("composition"):
            cfg["route"] = "remotion"
    return cfg

def _mini_yaml(txt: str) -> dict:
    """与注册表共用 YAML 子集，支持设计器导出的多行列表、引号和注释。"""
    from .registry import parse_yaml
    return parse_yaml(txt)
