"""자동 업데이트 — 설치본(Velopack)에서만 돈다 (2026-10-21 런칭 0단계, codex1 합의).

켤 때와 켜 둔 동안 6시간마다 뒤에서 확인·다운로드만 해 두고, **앱을 끌 때**(트레이 [종료]·화면의 [지금 다시 시작]) 적용한다. 작업 중에는 창이 닫히지 않으므로
(`DesktopController.begin_close`) 적용 시점이 곧 "실행 중인 Job 이 없는 때" 다. 실행 중에 바꾸지 않는다.

피드 주소는 `update.feed` (폴더 경로 또는 https 주소). 없으면 설치본에 실린 `update_feed.txt` 를 쓴다
(packaging/build.ps1 이 비공개 저장소 주소를 넣는다 — 저장소에 올리지 않는 파일. 2026-10-26 마스터 결정).
둘 다 없으면 아무것도 하지 않는다. 업데이트가 실패해도 앱은 그대로 켜진다 — 업데이트 때문에 업무를 못 하면 안 된다.
"""
from __future__ import annotations

import json
import time
from threading import RLock, Thread, Timer

from vader import __version__
from vader.core import config

#: 업데이트 피드 서명 공개키(Ed25519 base64, `tools/update_sign.py`). 하나라도 있으면 피드의 releases.win.json 이
#: 이 키로 서명돼 있고, 받을 패키지가 그 목록의 sha256 과 같을 때만 받는다 — 피드·저장소가 함께 털려도 막는다 (codex1 2026-11-20).
UPDATE_KEYS: tuple[str, ...] = ("e3+sWaPhJPraSN5F/U5iVWPnySs+BJEOUAj+NUkV4xw=",)   # 마스터 2026-11-23
MANIFEST = "releases.win.json"

#: 창을 닫아 설치를 걸었다는 표시. 설치(Velopack, 1분쯤)가 도는 동안 다시 켠 옛 버전은 곧 Velopack 이 닫는다 —
#: 그 창이 "확인 실패" 대신 "설치 중" 을 보이게 (마스터 2026-12-02 0.1.51 현장). 5분 지나거나 그 버전이 켜지면 지운다.
APPLY_WINDOW = 300
#: 켜 둔 동안 다시 확인하는 간격 — X 는 트레이로 숨길 뿐이라 며칠씩 켜 두는 PC 가 많다 (마스터 2026-12-03)
CHECK_EVERY = 6 * 3600


def _marker():
    return config.HOME / "update-applying.json"   # 부를 때의 HOME — 시험이 HOME 을 바꾸면 따라간다

_pending: tuple | None = None   # (UpdateManager, UpdateInfo) — 받아 두고 적용을 기다리는 것
#: 화면이 읽는 상태. off · checking · downloading · ready · current · failed
_status: dict = {"state": "off"}
_next: Timer | None = None   # 다음 확인(설치 표시 만료·6시간) — 하나만 둔다 (start 를 여러 번 불러도 겹치지 않게)
_lock = RLock()              # 설치 표시 판독·상태 전환·_next 교체를 한 번에 — 확인은 잠금 밖에서 (codex1 회신 2·3)
#: [지금 다시 시작]·계정 바꿔 다시 켜기로 닫혔다 — (받아 둔 새 버전이 있으면 적용하고) 다시 띄운다. 트레이 [종료] 는 띄우지 않는다
restart = False


def feed() -> str | None:
    """설정이 우선, 없으면 설치본에 실린 주소."""
    configured = config.device_get("update.feed")
    if configured:
        return configured
    bundled = config.TEMPLATE_PATH.parent / "update_feed.txt"
    try:
        return bundled.read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def status() -> dict:
    return dict(_status)


def start() -> None:
    """뒤에서 새 버전을 확인하고 받아 둔다."""
    source = feed() if config.FROZEN else None
    if not UPDATE_KEYS or not config.auto_online():   # 꺼 두면 확인하지 않는다
        source = None   # 서명 키가 실린 판만 업데이트한다 — 피드 주소와 상관없이, 키 준비 전에는 끈다 (codex1 구현 2차 P1)
    with _lock:
        applying = _applying() if config.FROZEN else None   # 로컬 표시는 온라인 확인을 켰든 껐든 정리한다 (codex1 회신 2)
        if applying:   # 기한이 지나도 이 창이 살아 있으면(설치가 안 걸렸으면) 그때 다시 본다 (codex1 회신 1)
            _status.update(state="applying", version=applying[0])
            _again(applying[1])
            return
        if _status.get("state") == "applying":
            _status.clear()
            _status.update(state="off")
        if not source or _status.get("state") in ("checking", "downloading", "ready"):
            return   # 이미 받는 중이거나 받아 두었다 — 적용은 끌 때
        _status.update(state="checking")
    Thread(target=_fetch, args=(source,), name="vader-update", daemon=True).start()


def _fetch(source: str) -> None:
    global _pending
    try:
        import velopack
        manager = velopack.UpdateManager(source)
        info = manager.check_for_updates()
        if info is None:
            _status.update(state="current")
            _again()
            return
        if UPDATE_KEYS:
            check_signed(info, *_read_manifest(source))
        _status.update(state="downloading", version=str(info.TargetFullRelease.Version))
        manager.download_updates(info, lambda percent, *_: _status.update(progress=int(percent)))
        _pending = (manager, info)
        _status.update(state="ready")
    except Exception as exc:
        # 실패는 화면 머리띠에 조용히 알리고, 6시간 뒤(또는 다음 실행 때) 처음부터 다시 시도한다
        _status.update(state="failed", error=str(exc)[:200])
        _again()


def _again(seconds: float = CHECK_EVERY) -> None:
    global _next
    with _lock:
        if _next:
            _next.cancel()
        _next = Timer(seconds, start)
        _next.daemon = True   # 앱이 꺼지는 것을 붙잡지 않는다
        _next.start()


class UpdateRefused(RuntimeError):
    """서명이 없거나 맞지 않는 업데이트 — 받지 않고 지금 버전을 그대로 쓴다."""


def _read_manifest(source: str) -> tuple[bytes, bytes]:
    """피드의 목록과 서명. https 주소면 받고, 폴더면 읽는다."""
    if source.startswith("https://"):
        from vader.core.http import HttpGateway   # 새 네트워크 문을 열지 않는다 — 데이터 지도의 그 문으로

        def get(name):
            answer = HttpGateway().get(f"{source.rstrip('/')}/{name}")
            if answer.status != 200:
                raise UpdateRefused(f"업데이트 {name} 을 받지 못했습니다 ({answer.status})")
            return answer.text.encode("utf-8")   # 잘렸거나 바뀌었으면 아래 서명 검사에서 걸린다
        return get(MANIFEST), get(MANIFEST + ".sig")
    from pathlib import Path
    folder = Path(source)
    return (folder / MANIFEST).read_bytes(), (folder / (MANIFEST + ".sig")).read_bytes()


def check_signed(info, manifest: bytes, signature: bytes, keys: tuple[str, ...] | None = None) -> None:
    """서명이 고정 키 중 하나로 맞고, 받을 전체·차분 패키지가 모두 그 목록의 sha256 과 같은지. 아니면 UpdateRefused."""
    import base64
    import json

    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        sig = base64.b64decode(signature.strip(), validate=True)
    except ValueError:
        raise UpdateRefused("업데이트 서명을 읽지 못했습니다") from None
    for key in (UPDATE_KEYS if keys is None else keys):
        try:
            Ed25519PublicKey.from_public_bytes(base64.b64decode(key)).verify(sig, manifest)
            break
        except (InvalidSignature, ValueError):
            continue
    else:
        raise UpdateRefused("업데이트 서명이 맞지 않습니다 — 받지 않습니다")
    signed = {a.get("FileName"): str(a.get("SHA256") or "").lower()
              for a in json.loads(manifest.decode("utf-8")).get("Assets", [])}
    for asset in [info.TargetFullRelease, *(info.DeltasToTarget or [])]:
        if not asset.SHA256 or signed.get(asset.FileName) != str(asset.SHA256).lower():
            raise UpdateRefused(f"서명된 목록에 없는 업데이트 파일입니다: {asset.FileName}")


def verified_sha() -> str | None:
    """이번 실행에서 서명 검증을 거쳐 받아 둔 전체 패키지의 sha256 — 껍데기는 캐시 파일이 이 값과 같을 때만 적용한다."""
    if _pending and UPDATE_KEYS:
        return str(_pending[1].TargetFullRelease.SHA256).lower()
    return None


def mark_applying() -> None:
    """창이 닫혀 받아 둔 새 버전을 적용하러 갈 때 부른다. 못 적어도 업데이트는 그대로 간다."""
    if _pending:
        try:
            _marker().write_text(json.dumps({"version": str(_pending[1].TargetFullRelease.Version), "at": time.time()}), encoding="utf-8")
        except Exception:   # 안내용일 뿐 — 무슨 일이 있어도 설치를 막지 않는다
            pass


def _applying() -> tuple[str, float] | None:
    """설치가 걸린 지 5분 안이고 지금이 아직 그 버전이 아니면 (그 버전, 남은 초). 아니면 표시를 지우고 None."""
    try:
        mark = json.loads(_marker().read_text(encoding="utf-8"))
        version, age = str(mark["version"]), time.time() - float(mark["at"])
    except Exception:   # 없거나 깨진 표시 — 무엇이든 무시하고 평소대로 확인한다 (codex1 회신 1: 아주 큰 수의 OverflowError)
        version, age = "", APPLY_WINDOW
    if version and version != __version__ and 0 <= age < APPLY_WINDOW:
        return version, APPLY_WINDOW - age
    try:
        _marker().unlink(missing_ok=True)
    except OSError:
        pass
    return None


def apply_on_exit() -> bool:
    """창이 닫힌 뒤 부른다. 이 프로세스가 끝나면 Velopack 이 교체한다 (restart 면 다시 띄운다). 걸었으면 True."""
    verified = verified_sha()
    if verified:   # 껍데기와 같은 규칙 — 캐시 파일의 실제 sha256(Velopack 이 파일에서 계산)이 검증값과 같을 때만 (codex1 업데이트 키 리뷰 2차)
        manager = _pending[0]
        asset = manager.get_update_pending_restart()
        if asset and str(asset.SHA256).lower() == verified:
            mark_applying()
            try:
                manager.wait_exit_then_apply_updates(asset, silent=True, restart=restart)
            except Exception:   # 예약이 안 걸렸다 — 다음에 켠 창이 '설치 중' 을 보이지 않게 표시를 거둔다 (codex1 회신 3)
                try:
                    _marker().unlink(missing_ok=True)
                except OSError:
                    pass
                return False
            return True
    return False
