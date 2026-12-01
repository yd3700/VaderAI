"""릴리스 빌드는 모든 패키지를 정확한 판으로 묶는다 — 하한만 있으면 빌드마다 최신판이 들어와 현장을 깬다
(google-genai 3.x 의 기본 api v1 이 OCR 을 깼다, 2026-12-01)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_every_release_install_uses_the_lock():
    workflow = (ROOT / "public" / ".github" / "workflows" / "release.yml")
    if not workflow.exists():                       # 공개본에서는 public/ 이 뿌리로 풀린다
        workflow = ROOT / ".github" / "workflows" / "release.yml"
    installs = [line for line in workflow.read_text(encoding="utf-8").splitlines()
                if "pip install" in line and "pip==" not in line]
    assert installs and all("-c packaging/constraints.txt" in line for line in installs)


def test_the_lock_pins_exact_versions_of_what_broke_before():
    pins = dict(re.findall(r"^([A-Za-z0-9_.-]+)==(\S+)$", (ROOT / "packaging" / "constraints.txt").read_text(encoding="utf-8"), re.M))
    for name in ("google-genai", "comtypes", "pywinauto", "pyinstaller", "velopack"):
        assert name in pins


def test_both_jobs_check_the_installed_set_against_the_lock():
    """-c 는 잠금에 있는 것만 묶는다 — 설치된 전체를 잠금과 대조하는 단계가 test·build 둘 다에 있어야 한다."""
    workflow = ROOT / "public" / ".github" / "workflows" / "release.yml"
    if not workflow.exists():
        workflow = ROOT / ".github" / "workflows" / "release.yml"
    assert workflow.read_text(encoding="utf-8").count("packaging/check_lock.py") == 2
