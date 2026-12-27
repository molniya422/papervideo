"""让原有自带 main() 的脚本套件进入 unittest 和 pytest 的标准发现流程。"""
import ast
from pathlib import Path
import subprocess
import sys
import unittest


class ScriptSuites(unittest.TestCase):
    """独立进程隔离套件的模块级计数器、快照替身和 CLI 环境。"""


def make_check(path):
    def check(self):
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "paperpipe.tests." + path.stem],
            cwd=path.parents[2], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            encoding="utf-8", errors="replace", timeout=180,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout)
    return check


for script in Path(__file__).resolve().parent.glob("test_*.py"):
    tree = ast.parse(script.read_text(encoding="utf-8-sig"))
    if any(isinstance(node, ast.FunctionDef) and node.name == "main" for node in tree.body):
        setattr(ScriptSuites, script.stem, make_check(script))
