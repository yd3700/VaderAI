"""설치된 패키지가 모두 packaging/constraints.txt 의 정확한 판인지 — 아니면 실패한다(릴리스 빌드에서).

-c 는 잠금에 **있는** 것만 묶는다. 잠금에 없는 새 의존성이나 빠진 항목은 그날의 판으로 들어온다(codex1 release-lock 회신 1).
vaderai 자신과 따로 고정한 pip 는 뺀다. 작업마다 설치하는 부분집합이 달라도 된다 — 설치된 것만 본다.
"""
import re
import sys
from importlib.metadata import distributions
from pathlib import Path


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # CI 콘솔(cp1252)에서 한글 출력이 죽지 않게
    text = (Path(__file__).resolve().parent / "constraints.txt").read_text(encoding="utf-8")
    lock = {_norm(n): v for n, v in re.findall(r"^([A-Za-z0-9_.-]+)==(\S+)$", text, re.M)}
    bad = []
    for dist in distributions():
        name = _norm(dist.metadata["Name"])
        if name in ("vaderai", "pip"):
            continue
        if lock.get(name) != dist.version:
            bad.append(f"{name}=={dist.version} (잠금: {lock.get(name, '없음')})")
    for line in sorted(bad):
        print("잠금과 다름:", line)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
