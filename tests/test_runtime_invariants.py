"""실행 입구 불변식 — 새 입구가 COM 준비를 빠뜨리는 회귀를 막는다.

Rust 전환(2026-11-12) 때 일꾼 입구(worker.py)가 새로 생기며 `vader/__main__.py` 의 COM 설정이 빠졌고,
Windows 10 현장에서 UIA 객체가 끊겨 일꾼이 죽었다(2026-11-30). 아파트 값 자체는 test_worker·test_com_apartment
가 새 프로세스로 확인한다. 여기서는 **설치본의 모든 입구가 그 준비를 맨 먼저 거치는지**만 본다.
"""
import ast
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
#: 입구 모듈. 새 입구를 더하면 여기에 등록하고, 아래 시험이 그 COM 준비 순서를 보게 해야 한다.
ENTRIES = {"vader.desktop.worker", "vader.__main__"}

#: 설치본 입구(entry.py)를 그 exe 이름으로 돌리되 마지막 `main()` 만 뺀다. comtypes 가 처음 import 되는 순간의
#: `sys.coinit_flags` 와 고른 분기를 적는다 — entry·입구 모듈 최상단·try 안의 선택 import 까지 잡는다.
PROBE = """
import ast, importlib.abc, sys
seen = []
class Watch(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name == "comtypes" and not seen:
            seen.append(getattr(sys, "coinit_flags", None))
sys.meta_path.insert(0, Watch())
sys.executable = {exe!r}
tree = ast.parse(open("packaging/entry.py", encoding="utf-8-sig").read())
assert ast.unparse(tree.body[-1]) == "main()"
tree.body.pop()
ns = {{"__name__": "__main__"}}
exec(compile(tree, "packaging/entry.py", "exec"), ns)
print(repr((ns["main"].__module__, seen)))
"""


def _tree(rel):
    return ast.parse((ROOT / rel).read_text(encoding="utf-8-sig"))


def test_the_installed_build_runs_only_the_checked_entry():
    calls = [n for n in ast.walk(_tree("packaging/vaderai.spec"))
             if isinstance(n, ast.Call) and ast.unparse(n.func) == "Analysis"]
    assert len(calls) == 1
    scripts = calls[0].args[0]
    assert isinstance(scripts, ast.List) and [ast.unparse(e) for e in scripts.elts] == ["str(ROOT / 'packaging/entry.py')"]
    assert not {k.arg for k in calls[0].keywords} & {"runtime_hooks", "hookspath"}   # entry 보다 먼저 도는 코드
    mains = {n.module for n in ast.walk(_tree("packaging/entry.py"))
             if isinstance(n, ast.ImportFrom) and any(a.name == "main" for a in n.names)}
    assert mains == ENTRIES
    scripts = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["scripts"]
    assert set(scripts.values()) <= {f"{m}:main" for m in ENTRIES}


def test_the_worker_joins_com_before_anything_else():
    main = next(n for n in _tree("vader/desktop/worker.py").body if isinstance(n, ast.FunctionDef) and n.name == "main")
    first = main.body[0]
    assert isinstance(first, ast.Expr) and ast.unparse(first.value) == "_keep_com_alive()"


@pytest.mark.parametrize("exe, module, allowed", [
    # 일꾼은 main 첫 줄에서 MTA 를 정한다 — 그 전에 comtypes 가 오면 되돌릴 수 없다
    ("vaderai-worker.exe", "vader.desktop.worker", [[]]),   # 이름만 — 역슬래시 경로는 POSIX 의 Path.stem 이 못 가른다
    ("vaderai-cli.exe", "vader.__main__", [[], [2]]),   # 온다면 STA(2)를 정한 뒤여야 한다
])
def test_the_installed_entry_does_not_start_com_too_early(exe, module, allowed):
    done = subprocess.run([sys.executable, "-c", PROBE.format(exe=exe)], cwd=ROOT,
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    chosen, seen = ast.literal_eval(done.stdout.strip().splitlines()[-1])
    assert chosen == module and seen in allowed, (chosen, seen)
