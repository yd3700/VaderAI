"""자동 업데이트 — 피드 주소 고르기와 화면이 읽는 상태."""
import sys
import types

from vader.core import config, update


def test_feed_prefers_settings_then_bundled_file(monkeypatch, tmp_path):
    bundled = tmp_path / "update_feed.txt"
    monkeypatch.setattr(config, "TEMPLATE_PATH", tmp_path / "settings.template.json")
    monkeypatch.setattr(config, "device_get", lambda key, default=None: None)
    assert update.feed() is None                      # 둘 다 없으면 업데이트를 하지 않는다
    bundled.write_text("https://example.test/api/updates/k/\n", encoding="utf-8")
    assert update.feed() == "https://example.test/api/updates/k/"
    monkeypatch.setattr(config, "device_get", lambda key, default=None: r"C:\feed" if key == "update.feed" else None)
    assert update.feed() == r"C:\feed"                # 이 PC 의 기기 설정이 설치본 주소보다 먼저


def _fake_velopack(monkeypatch, *, info=None, fail=None):
    class Manager:
        def __init__(self, source):
            self.source = source

        def check_for_updates(self):
            if fail:
                raise RuntimeError(fail)
            return info

        def download_updates(self, found, progress):
            progress(40)
            progress(100)

    monkeypatch.setitem(sys.modules, "velopack", types.SimpleNamespace(UpdateManager=Manager))
    monkeypatch.setattr(update, "_status", {"state": "checking"})
    monkeypatch.setattr(update, "_pending", None)


def test_status_walks_download_to_ready(monkeypatch):
    info = types.SimpleNamespace(TargetFullRelease=types.SimpleNamespace(Version="0.1.9"))
    _fake_velopack(monkeypatch, info=info)
    monkeypatch.setattr(update, "UPDATE_KEYS", ())     # 상태 흐름만 본다 — 서명 검사는 test_update_signature
    update._fetch("feed")
    assert update.status() == {"state": "ready", "version": "0.1.9", "progress": 100}
    assert update._pending is not None


def test_status_current_and_failure_never_raise(monkeypatch):
    _fake_velopack(monkeypatch)
    update._fetch("feed")
    assert update.status()["state"] == "current"
    _fake_velopack(monkeypatch, fail="network down")
    update._fetch("feed")
    assert update.status() == {"state": "failed", "error": "network down"}
    assert update._pending is None


def test_verified_sha_only_for_signed_pending(monkeypatch):
    """껍데기는 이 값과 같은 캐시만 적용한다 — 키가 없거나 받아 둔 게 없으면 None (codex1 업데이트 키 리뷰)."""
    info = types.SimpleNamespace(TargetFullRelease=types.SimpleNamespace(SHA256="ABC"))
    monkeypatch.setattr(update, "_pending", None)
    assert update.verified_sha() is None
    monkeypatch.setattr(update, "_pending", (object(), info))
    monkeypatch.setattr(update, "UPDATE_KEYS", ())
    assert update.verified_sha() is None
    monkeypatch.setattr(update, "UPDATE_KEYS", ("k",))
    assert update.verified_sha() == "abc"


def test_apply_on_exit_only_matching_cache(monkeypatch, tmp_path):
    """받아 둔 뒤 캐시 파일이 바뀌었으면 걸지 않는다 (codex1 업데이트 키 리뷰 2차)."""
    monkeypatch.setattr(config, "HOME", tmp_path)
    applied = []

    class Manager:
        cached = "abc"

        def get_update_pending_restart(self):
            return types.SimpleNamespace(SHA256=self.cached)

        def wait_exit_then_apply_updates(self, asset, **_):
            applied.append(asset.SHA256)

    manager = Manager()
    info = types.SimpleNamespace(TargetFullRelease=types.SimpleNamespace(SHA256="ABC"))
    monkeypatch.setattr(update, "_pending", (manager, info))
    monkeypatch.setattr(update, "UPDATE_KEYS", ("k",))
    manager.cached = "bad"
    update.apply_on_exit()
    assert applied == []
    manager.cached = "ABC"
    update.apply_on_exit()
    assert applied == ["ABC"]


def test_auto_online_off_stops_update_check_and_catalog_refresh(monkeypatch, tmp_path):
    """자동 온라인 확인을 끄면 업데이트 확인·광장 목록 자동 받기를 하지 않는다 (SignPath 조건, 2026-11-24)."""
    from vader.core import catalog_sync

    monkeypatch.setattr(config, "HOME", tmp_path)
    assert config.auto_online() is False                      # 첫 실행 안내 전엔 끔
    config.device_set("network.notice", config.NOTICE_VERSION)
    assert config.auto_online() is True                       # 본 뒤 기본 켬
    started = []
    monkeypatch.setattr(update, "Thread", lambda **kw: types.SimpleNamespace(start=lambda: started.append(kw["name"])))
    monkeypatch.setattr(catalog_sync.threading, "Thread", lambda **kw: types.SimpleNamespace(start=lambda: started.append("catalog")))
    monkeypatch.setattr(config, "FROZEN", True)
    monkeypatch.setattr(update, "UPDATE_KEYS", ("key",))
    monkeypatch.setattr(update, "feed", lambda: "https://example.test/feed")
    monkeypatch.setattr(catalog_sync, "enabled", lambda: True)
    monkeypatch.setitem(catalog_sync._last, "next", 0)

    config.device_set("network.auto_online", False)
    update.start()
    catalog_sync.refresh_if_due()
    assert config.auto_online() is False and started == []

    config.device_set("network.auto_online", None)            # 다시 켜면 지운다 — 기본값으로
    update.start()
    catalog_sync.refresh_if_due()
    assert started == ["vader-update", "catalog"]
    catalog_sync._running.release()                           # refresh_if_due 가 잡은 잠금 — 가짜 스레드는 풀지 않는다


def test_a_window_opened_while_the_update_installs_says_installing(monkeypatch, tmp_path):
    """창을 닫아 설치를 건 뒤 1분 안에 다시 켠 옛 버전은 곧 Velopack 이 닫는다 — 확인 실패 대신 설치 중 (마스터 2026-12-02)."""
    marker = tmp_path / "update-applying.json"
    now = [1000.0]
    timers, fetched = [], []
    monkeypatch.setattr(config, "HOME", tmp_path)
    monkeypatch.setattr(update.time, "time", lambda: now[0])
    monkeypatch.setattr(update, "__version__", "0.1.50")
    monkeypatch.setattr(config, "FROZEN", True)
    monkeypatch.setattr(config, "auto_online", lambda: True)
    monkeypatch.setattr(update, "feed", lambda: "feed")
    monkeypatch.setattr(update, "Timer", lambda seconds, fn: types.SimpleNamespace(start=lambda: timers.append((seconds, fn)), cancel=lambda: None))
    monkeypatch.setattr(update, "_next", None)
    monkeypatch.setattr(update, "Thread", lambda **kw: types.SimpleNamespace(start=lambda: fetched.append(kw["args"])))
    monkeypatch.setattr(update, "_status", {"state": "off"})
    monkeypatch.setattr(update, "_pending", None)
    update.mark_applying()
    assert not marker.exists()                            # 받아 둔 게 없으면 표시하지 않는다
    monkeypatch.setattr(update, "_pending", (None, types.SimpleNamespace(TargetFullRelease=types.SimpleNamespace(Version="0.1.51"))))
    update.mark_applying()
    now[0] += 60
    update.start()
    assert update.status() == {"state": "applying", "version": "0.1.51"} and fetched == []
    assert timers == [(240.0, update.start)]              # 남은 기한 뒤에 다시 본다
    now[0] += 240                                         # 설치가 안 걸려 이 창이 살아 있다 — 기한이 지났다
    timers[0][1]()
    assert update.status()["state"] == "checking" and fetched == [("feed",)] and not marker.exists()
    update.mark_applying()
    update.start()
    monkeypatch.setattr(config, "auto_online", lambda: False)   # 안내 중에 온라인 확인을 껐다 — 안내는 기한에 끝나고 확인은 안 한다
    now[0] += 300
    timers[-1][1]()
    assert update.status() == {"state": "off"} and fetched == [("feed",)] and not marker.exists()
    update.mark_applying()
    monkeypatch.setattr(update, "__version__", "0.1.51")  # 설치가 끝나 새 버전으로 켜졌다
    assert update._applying() is None and not marker.exists()
    for broken in ('{"version": "0.1.52", "at": 0}', "[1]", '{"version": "0.1.52", "at": 1' + "0" * 400 + "}"):
        marker.write_text(broken, encoding="utf-8")
        assert update._applying() is None and not marker.exists()   # 오래되거나 깨진 표시는 버리고 평소대로


def test_a_running_app_checks_again_every_six_hours_until_one_is_downloaded(monkeypatch):
    """X 는 트레이로 숨길 뿐 — 켜 둔 PC 도 새 버전을 받는다. 확인 예약은 하나만, 받아 두면 더 확인하지 않는다 (마스터 2026-12-03)."""
    timers, fetched = [], []

    class FakeTimer:
        def __init__(self, seconds, fn):
            self.seconds, self.fn, self.cancelled = seconds, fn, False
            timers.append(self)

        def start(self):
            pass

        def cancel(self):
            self.cancelled = True

    monkeypatch.setattr(update, "Timer", FakeTimer)
    monkeypatch.setattr(update, "_next", None)
    _fake_velopack(monkeypatch)
    update._fetch("feed")                                    # 최신 — 6시간 뒤 다시
    update._fetch("feed")                                    # 다시 불려도 예약은 하나
    assert [t.seconds for t in timers] == [update.CHECK_EVERY] * 2 and timers[0].cancelled and not timers[1].cancelled
    assert timers[1].fn is update.start
    _fake_velopack(monkeypatch, fail="offline")
    update._fetch("feed")                                    # 실패도 6시간 뒤 다시
    assert len(timers) == 3

    monkeypatch.setattr(config, "FROZEN", True)
    monkeypatch.setattr(config, "auto_online", lambda: True)
    monkeypatch.setattr(config, "HOME", config.HOME)
    monkeypatch.setattr(update, "_applying", lambda: None)
    monkeypatch.setattr(update, "feed", lambda: "feed")
    monkeypatch.setattr(update, "Thread", lambda **kw: types.SimpleNamespace(start=lambda: fetched.append(1)))
    update.start()
    assert fetched == [1]
    monkeypatch.setattr(update, "_pending", (object(), object()))   # 받아 두었다 — 적용은 끌 때
    update._status.update(state="ready")
    update.start()
    assert fetched == [1]


def test_restart_now_reopens_after_applying(monkeypatch, tmp_path):
    """[지금 다시 시작] 으로 닫았을 때만 적용 뒤 새 버전을 띄운다. 트레이 [종료] 는 띄우지 않는다."""
    monkeypatch.setattr(config, "HOME", tmp_path)
    calls = []

    class Manager:
        def get_update_pending_restart(self):
            return types.SimpleNamespace(SHA256="abc")

        def wait_exit_then_apply_updates(self, asset, silent, restart):
            calls.append(restart)

    info = types.SimpleNamespace(TargetFullRelease=types.SimpleNamespace(SHA256="abc", Version="0.1.9"))
    monkeypatch.setattr(update, "_pending", (Manager(), info))
    monkeypatch.setattr(update, "UPDATE_KEYS", ("k",))
    monkeypatch.setattr(update, "restart", False)
    update.apply_on_exit()
    monkeypatch.setattr(update, "restart", True)
    update.apply_on_exit()
    assert calls == [False, True]


def test_installing_notice_and_recheck_share_one_timer(monkeypatch, tmp_path):
    """설치 표시가 남은 채 start 를 두 번 불러도 예약은 하나, 확인 스레드도 하나 (codex1 회신 2)."""
    live, fetched = [], []

    class FakeTimer:
        def __init__(self, seconds, fn):
            self.cancelled = False
            live.append(self)

        def start(self):
            pass

        def cancel(self):
            self.cancelled = True

    monkeypatch.setattr(config, "HOME", tmp_path)
    monkeypatch.setattr(config, "FROZEN", True)
    monkeypatch.setattr(config, "auto_online", lambda: True)
    monkeypatch.setattr(update, "feed", lambda: "feed")
    monkeypatch.setattr(update, "Timer", FakeTimer)
    monkeypatch.setattr(update, "_next", None)
    monkeypatch.setattr(update, "_status", {"state": "off"})
    monkeypatch.setattr(update, "Thread", lambda **kw: types.SimpleNamespace(start=lambda: fetched.append(1)))
    monkeypatch.setattr(update, "_applying", lambda: ("0.1.99", 100.0))
    update.start()
    update.start()
    assert [t.cancelled for t in live] == [True, False]
    monkeypatch.setattr(update, "_applying", lambda: None)
    update.start()
    update.start()
    assert fetched == [1]


def test_a_stale_installing_read_cannot_undo_a_check_already_started(monkeypatch, tmp_path):
    """만료 직전에 설치 표시를 읽은 호출과 만료 뒤 호출이 겹쳐도 — 판독부터 상태 전환까지 한 잠금 안이라 확인은 하나 (codex1 회신 3)."""
    import threading

    reading, release, fetched, calls = threading.Event(), threading.Event(), [], []

    def applying():
        calls.append(1)
        if len(calls) == 1:            # 첫 호출: 아직 기한 안 — 여기서 멈춘다
            reading.set()
            release.wait(5)
            return ("0.1.99", 100.0)
        return None                     # 그 뒤: 기한이 지났다

    monkeypatch.setattr(config, "FROZEN", True)
    monkeypatch.setattr(config, "auto_online", lambda: True)
    monkeypatch.setattr(update, "feed", lambda: "feed")
    monkeypatch.setattr(update, "Timer", lambda seconds, fn: types.SimpleNamespace(start=lambda: None, cancel=lambda: None))
    monkeypatch.setattr(update, "_next", None)
    monkeypatch.setattr(update, "_status", {"state": "off"})
    monkeypatch.setattr(update, "_applying", applying)
    monkeypatch.setattr(update, "Thread", lambda **kw: types.SimpleNamespace(start=lambda: fetched.append(1)))
    first = threading.Thread(target=update.start)
    first.start()
    assert reading.wait(5)
    second = threading.Thread(target=update.start)
    second.start()
    second.join(0.2)
    assert second.is_alive()            # 첫 호출이 판독 중 — 기다린다
    release.set()
    first.join(5)
    second.join(5)
    update.start()                      # 예약 콜백이 다시 불러도
    assert update.status()["state"] == "checking" and fetched == [1]


def test_a_failed_apply_leaves_no_installing_notice(monkeypatch, tmp_path):
    """Velopack 예약이 실패하면 False — 다시 켠 지금 버전이 '설치 중' 을 보이지 않는다 (codex1 회신 3)."""
    monkeypatch.setattr(config, "HOME", tmp_path)

    class Manager:
        def get_update_pending_restart(self):
            return types.SimpleNamespace(SHA256="abc")

        def wait_exit_then_apply_updates(self, asset, **_):
            raise RuntimeError("velopack")

    info = types.SimpleNamespace(TargetFullRelease=types.SimpleNamespace(SHA256="abc", Version="9.9.9"))
    monkeypatch.setattr(update, "_pending", (Manager(), info))
    monkeypatch.setattr(update, "UPDATE_KEYS", ("k",))
    monkeypatch.setattr(update, "restart", True)
    assert update.apply_on_exit() is False
    assert update._applying() is None
