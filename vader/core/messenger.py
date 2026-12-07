"""1:1 메신저 — 앱 쪽 (3단계 3c, 마스터 결정·codex1 설계·검토).

본문은 이 PC 와 상대 PC 사이에서만 풀린다. 서버(/api/messenger/)는 암호문과 공개키만 맡는다.
암호는 vodozemac(Matrix, Olm 1:1 — Double Ratchet). 판은 0.10.0 으로 고정 (3a 시험).

지키는 약속 (codex1 P1-5, 3a 시험 6·7, 3c 검토):
- **보내기**: 암호화한 세션 상태·보낼 암호문·내 기록을 한 거래로 저장한 **뒤에** 올린다. 다시 보낼 때는
  저장한 바이트를 그대로, 그 암호문을 만든 **이 기기**로만. 29일이 지나면 다시 보내지 않는다(서버 기록 30일).
- **받기**: 풀고, 세션 상태·메시지·받은 표시를 한 거래로 저장한 **뒤에** 서버에 '받았다'(ack). 이미 받은 번호는 건너뛴다.
  풀 수 없는 메시지 하나가 뒤의 메시지를 막지 않는다. 저장이 실패하면 ack 하지 않는다.
- **믿기**: 상대 기기의 신원키(ed25519)는 처음 본 것을 붙잡아 둔다. 안전 번호를 확인하기 전, 또는 신원키가
  바뀐 뒤 다시 확인하기 전에는 **보내지 않는다** (codex1 P1-2). 서버가 준 암호키·일회용 키는 신원키 서명으로 확인한다.
  받은 메시지에는 받을 때 그 신원키를 확인했었는지 남긴다 — 나중에 확인해도 지난 메시지가 확인된 것처럼 보이지 않게.
- **일회용 키**: 만든 지 29일이 지난 묶음은 올리지 않는다 — 서버가 쓴 키 기록을 30일 뒤 지우므로 쓴 키가 되살아날 수 있다.
- **잠금**: 화면이 잠기면 하던 일을 다음 단계에서 멈춘다. 저장 중인 거래는 끝까지, ack 는 다음에 다시.

저장: 계정 작업공간 `messenger.sqlite3`. 본문과 세션 상태는 계정 금고(DPAPI)의 무작위 키로 암호화한다.
같은 Windows 사용자로 도는 프로그램까지 막지는 못한다 (2a 와 같은 고지).
본문을 로그·오류 문장·화면 도움말 대화·MCP 로 내보내지 않는다 (codex1 P1-7). 받은 본문은 명령·AI 입력으로 쓰지 않는다.
**받은 글**은 1:1 에서 두 사람이 모두 [받은 글도] 를 켰을 때만 (2026-11-27 마스터 결정 — 서버에서 확인, codex1 next4 ③):
서버에는 켜짐·since(서버 시각)만 있고, AI 로 보내기 직전에 서버에 다시 묻는다. 받은 글은 서버 시각이 두 since 보다 뒤인 것만.
**내가 보낸 글**만 예외 하나 (2026-11-27 마스터 결정, codex1 next3 ①): 사람이 대화마다 켠 [비서에게 내 글 보여주기] 뒤에
이 기기에서 보내 **전달된**(sent) 내 일반 글만, 할 일 [비서에게 묻기] 를 누를 때 기본 AI 로 간다 (`assist_mine`).
받은 글·공유 글·사진 글·대화 이름·상대 이름은 가지 않는다. 일반 대화·문서 읽기·MCP 에는 붙지 않는다.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from vader.core import account, config, messenger_image, messenger_rooms, secrets

API = "/api/messenger/"
STORE_KEY = "messenger.store_key"
MAX_TEXT = 2000
#: 서버에 올려 둘 일회용 키 (서버 상한 50 — 미사용 기준). vodozemac 내부 비밀 키 보관량은 이보다 훨씬 크다.
KEYS_TARGET = 40
KEYS_LOW = 15
#: 보내기·키 올리기 재시도 기한 — 서버의 보낸 기록·쓴 키 기록(30일)보다 짧아야 한다.
RETRY_SECONDS = 29 * 86400
_busy = threading.Lock()        # 한 번에 하나 — 세션 상태를 두 요청이 같이 고치지 않게
_guard = threading.local()      # 화면 쪽이 '아직 열려 있나' 를 넣는다 (host.py)
# ponytail: 예비 키는 n=1 하나로 계속 쓴다. 회전(n 올리기·옛 비밀 키 보존 기간)은 오래 쓴 예비 키를 갈 이유가 생기면.
# ponytail: 세션·기록 개수 상한·삭제·백업 복원 정책, 재시도 간격(Retry-After)은 쓰는 양이 보이면.

SCHEMA = """
CREATE TABLE IF NOT EXISTS me (id INTEGER PRIMARY KEY CHECK (id = 1), device TEXT NOT NULL,
  pickle TEXT NOT NULL, registered INTEGER NOT NULL DEFAULT 0, keys_since REAL NOT NULL);
CREATE TABLE IF NOT EXISTS peers (account TEXT PRIMARY KEY, handle TEXT, state TEXT NOT NULL,
  mine INTEGER NOT NULL, generation INTEGER NOT NULL, device TEXT, ed TEXT, curve TEXT, verified_ed TEXT);
CREATE TABLE IF NOT EXISTS peer_devices (device TEXT PRIMARY KEY, account TEXT NOT NULL, ed TEXT NOT NULL,
  curve TEXT NOT NULL, verified INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sessions (sid TEXT PRIMARY KEY, device TEXT NOT NULL, pickle TEXT NOT NULL,
  used REAL NOT NULL);
CREATE TABLE IF NOT EXISTS outbox (client_id TEXT PRIMARY KEY, sender TEXT NOT NULL, peer TEXT NOT NULL,
  device TEXT NOT NULL, generation INTEGER NOT NULL, kind INTEGER NOT NULL, body TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS messages (id TEXT PRIMARY KEY, peer TEXT NOT NULL, outgoing INTEGER NOT NULL,
  text BLOB, at REAL NOT NULL, state TEXT NOT NULL, device TEXT, trusted INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS messages_peer ON messages(peer, at);
CREATE TABLE IF NOT EXISTS seen (account TEXT PRIMARY KEY, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS groups (id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS share_pending (message TEXT PRIMARY KEY, account TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS group_members (account TEXT PRIMARY KEY, gid TEXT NOT NULL REFERENCES groups(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS images (id TEXT PRIMARY KEY, data BLOB, state TEXT NOT NULL, w INTEGER, h INTEGER);
CREATE TABLE IF NOT EXISTS image_pending (message TEXT PRIMARY KEY, attachment TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS image_ack (attachment TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS rooms (id TEXT PRIMARY KEY, name BLOB, owner TEXT, generation INTEGER NOT NULL DEFAULT 0,
  state TEXT NOT NULL, invited_by TEXT, invited_handle TEXT, joined INTEGER NOT NULL DEFAULT 0, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS room_members (room TEXT NOT NULL, account TEXT NOT NULL, handle TEXT, state TEXT NOT NULL,
  read_seq INTEGER, device TEXT, features TEXT, PRIMARY KEY (room, account));
CREATE TABLE IF NOT EXISTS room_outbox (client_id TEXT PRIMARY KEY, sender TEXT NOT NULL, room TEXT NOT NULL,
  generation INTEGER NOT NULL, copies TEXT NOT NULL, attachment TEXT, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS room_seen (room TEXT PRIMARY KEY, seq INTEGER NOT NULL);
DROP TABLE IF EXISTS assist_on;
CREATE TABLE IF NOT EXISTS assist_perm (conv TEXT PRIMARY KEY, since REAL NOT NULL, gen INTEGER);
CREATE TABLE IF NOT EXISTS assist_revoke (account TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS assist_epoch (account TEXT PRIMARY KEY, since TEXT NOT NULL);
DROP TABLE IF EXISTS assist_ver;
CREATE TABLE IF NOT EXISTS assist_vers (account TEXT PRIMARY KEY, n INTEGER NOT NULL);
"""
#: 앞선 판의 표에 더한 열 (사진, 2026-11-25) — CREATE TABLE IF NOT EXISTS 는 있는 표에 열을 더하지 않는다
_COLUMNS = (("outbox", "attachment", "TEXT"), ("peers", "features", "TEXT"),
            # 그룹 채팅방 (2026-11-26) — 방 글은 room 이 있다. 1:1 질의는 room IS NULL 로만
            ("messages", "room", "TEXT"), ("messages", "server_at", "REAL"), ("messages", "room_seq", "INTEGER"),
            ("messages", "recipients", "TEXT"), ("messages", "missed", "TEXT"),
            ("image_pending", "room", "TEXT"), ("image_ack", "room", "TEXT"),
            # 받은 글도 (2026-11-27) — 보낼 통에 넣을 때 알던 내 허용 기간 / 받은 글의 그 값 (codex1 next4 회신 2 #2)
            ("outbox", "assist_epoch", "TEXT"), ("messages", "assist_epoch", "TEXT"))
# 비서에게 내 글 허용은 assist_perm 에만 (codex1 회신 5) — 개발 중 판의 assist_on 은 어느 가입·관계 때 켠 것인지 입증할 수 없어
# 옮기지 않고 버린다. 새 표 이름이라 열 더하기·정리 순서가 중간에 끊겨도 옛 허용이 살아날 길이 없다.
FEATURES = ["image1", "room1", "file1"]       # 이 앱이 받을 수 있다고 서버에 알리는 형식 — room1: 방 글


class MessengerError(RuntimeError):
    pass


class NotInRoom(MessengerError):
    """이 PC 의 방 목록에서 나갔거나 내보내졌다 — 다시 시도해도 같다 (연결 실패와 구분, 방 impl 회신 3)."""


class Stopped(MessengerError):
    def __init__(self):
        super().__init__("잠겨 있어요.")


def set_alive(check) -> None:
    """이 스레드의 다음 메신저 일이 '아직 열려 있나' 를 물을 함수. host 가 요청마다 넣는다."""
    _guard.check = check


def _live() -> None:
    check = getattr(_guard, "check", None)
    if check is not None and not check():
        raise Stopped()


def _vz():
    import vodozemac          # 화면 앱(desktop) 묶음에만 있다 — 코어를 가져올 때 끌어오지 않는다
    return vodozemac


# ── 서명 문장: 서버(web/server/messenger.ts)와 글자 하나까지 같아야 한다 ──

def bind_message(acct: str, session: str, device: str, curve: str) -> str:
    return f"vader-messenger-bind-v2|{acct}|{session}|{device}|{curve}"


def device_message(acct: str, device: str, curve: str) -> str:
    return f"vader-messenger-device-v1|{acct}|{device}|{curve}"


def key_message(device: str, key_id: str, key: str) -> str:
    return f"vader-messenger-otk-v1|{device}|{key_id}|{key}"


def fallback_message(device: str, n: int, key: str) -> str:
    return f"vader-messenger-fallback-v2|{device}|{n}|{key}"


def signed(ed: str, message: str, signature: str) -> bool:
    vz = _vz()
    try:
        vz.Ed25519PublicKey.from_base64(ed).verify_signature(message.encode(), vz.Ed25519Signature.from_base64(signature))
        return True
    except Exception:          # 모양이 틀린 키·서명도 '맞지 않음' 하나로
        return False


def safety_number(acct_a: str, ed_a: str, acct_b: str, ed_b: str) -> str:
    """두 사람이 각자 화면에서 같은 숫자를 봐야 한다. 60자리, 5자리씩 12묶음 — 모두 해시에서 나온다."""
    joined = "|".join(sorted([f"{acct_a}:{ed_a}", f"{acct_b}:{ed_b}"]))
    digest = hashlib.sha512(("vader-safety-v2|" + joined).encode()).digest()
    return " ".join(f"{int.from_bytes(digest[i:i + 4], 'big') % 100000:05d}" for i in range(0, 48, 4))


# ── 저장 ──

def _key() -> bytes:
    stored = secrets.get(STORE_KEY)
    if not stored:
        if (config.data_dir() / "messenger.sqlite3").exists():
            raise MessengerError("메신저 기록을 여는 열쇠가 없습니다. 이 PC 의 대화 기록은 열 수 없습니다.")
        stored = base64.b64encode(os.urandom(32)).decode()
        secrets.put(STORE_KEY, stored)
    return base64.b64decode(stored)


def _seal(text: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
    nonce = os.urandom(12)
    return nonce + ChaCha20Poly1305(_key()).encrypt(nonce, text.encode(), b"vader-messenger-v1")


def _unseal(blob: bytes) -> str:
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
    return ChaCha20Poly1305(_key()).decrypt(blob[:12], blob[12:], b"vader-messenger-v1").decode()


def _db() -> sqlite3.Connection:
    _key()                     # 열쇠부터 — 열쇠 없이 새 기록 파일을 만들지 않는다
    con = sqlite3.connect(config.data_dir() / "messenger.sqlite3", isolation_level=None, timeout=10)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    for table, column, kind in _COLUMNS:
        if column not in {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}:
            try:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
            except sqlite3.OperationalError as exc:   # 다른 연결이 먼저 더했다
                if "duplicate column" not in str(exc):
                    raise
    return con


@contextmanager
def _tx(con: sqlite3.Connection):
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise


@contextmanager
def _one(wait: bool = True):
    if not _busy.acquire(timeout=30 if wait else 0):
        if wait:
            raise MessengerError("메신저가 다른 일을 하고 있습니다. 잠시 후 다시 시도해 주세요.")
        yield None
        return
    try:
        _live()                # 기다리는 사이 잠겼으면 시작하지 않는다 (codex1 3c P2-3)
        con = _db()
        try:
            yield con
        finally:
            con.close()
    finally:
        _busy.release()


def _me(con):
    row = con.execute("SELECT * FROM me").fetchone()
    return row, (_vz().Account.from_pickle(row["pickle"], _key()) if row else None)


def _api(method: str, action: str, body: dict | None = None, limit: int | None = None) -> dict:
    _live()                    # 네트워크로 나가기 전마다
    # 끝의 / 를 붙인다 — 웹은 trailingSlash 라 없으면 308 이고, 앱은 리디렉션을 따라가지 않는다 (0.1.25 실기 시험)
    return account.call(method, API + action + "/", json.dumps(body).encode() if body is not None else None, limit=limit)


def _who() -> tuple[str, str]:
    """접근 토큰에 적힌 (계정, 로그인 기기). 서명 문장에 넣는다 — 서버가 같은 토큰으로 다시 확인한다."""
    token = account.access_token()
    if not token:
        raise MessengerError(account.NOT_SIGNED_IN)
    body = token.split(".")[0]
    claim = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    return str(claim["a"]), str(claim["d"])


# ── 이 PC 를 메신저 기기로 ──

def connect() -> dict:
    """메신저를 열 때 부른다. 처음이면 키를 만들어 등록하고, 다시 로그인했으면 새 로그인에 다시 묶는다.

    state: not_joined(웹에서 시작 전) · other_pc(다른 PC 가 메신저 기기) · ready
    """
    acct, session = _who()
    with _one() as con:
        # 서버 상태는 잠금을 잡은 뒤에 본다 — 먼저 본 '기기 없음' 으로 방금 등록한 기기를 지우지 않게 (codex1 3c NEW-P1-1)
        status = _api("GET", "me")
        if not status["joined"]:
            return {"state": "not_joined"}
        row, me = _me(con)
        active = status.get("active_device")
        if row is not None and row["registered"] and active != row["device"]:
            if active:
                return {"state": "other_pc", "handle": status["handle"]}
            row = me = _forget_device(con)          # 웹에서 이 PC 를 해제했다 — 새 키로 새 기기가 된다
        if row is None:
            if active:
                return {"state": "other_pc", "handle": status["handle"]}
            row, me = _new_device(con)
        if status.get("device") != row["device"]:
            try:
                _register(con, row, me, acct, session)
            except account.AccountError as exc:
                if exc.status != 409 or row["registered"] or active:
                    raise
                # 등록은 됐는데 답을 못 받았고, 그 뒤 웹에서 해제됐다 — 해제된 기기로는 다시 못 묶는다
                _forget_device(con)
                row, me = _new_device(con)
                _register(con, row, me, acct, session)
            status = _api("GET", "me")              # 다시 묶은 뒤의 실제 키 수 (codex1 3c P2-1)
        with _tx(con):           # 등록 응답을 못 받았어도 서버가 이 기기를 알면 등록된 것이다
            con.execute("UPDATE me SET registered=1, pickle=? WHERE id=1", (me.pickle(_key()),))
        _top_up(con, me, row["device"], int(status["one_time_keys"]))
        if _announced.get("device") != row["device"]:
            try:
                _api("POST", "features", {"features": FEATURES})     # 사진을 받을 수 있다고 — 옛 앱에는 사진이 오지 않게
                _announced["device"] = row["device"]
            except account.AccountError as exc:
                if exc.status != 400:
                    raise
                # 웹이 아직 file1 을 모른다(앱이 먼저 배포됨) — 아는 형식만 알리고 다음 연결 때 다시 (2026-12-03)
                _api("POST", "features", {"features": [x for x in FEATURES if x != "file1"]})
    return {"state": "ready", "handle": status["handle"], "device": row["device"]}


_announced: dict = {}


def move() -> dict:
    """이 PC 로 메신저 옮기기 (2026-11-25 마스터 결정: 안내하고 확인받은 뒤 정리). 사람이 화면에서 확인한 뒤에만 부른다.

    서버는 옛 메신저 기기가 살아 있는 로그인에 묶여 있지 않을 때만 해제한다(한 계정 한 PC 라 앞 PC 는 이미 끊겼다).
    옛 기기의 안 받은 메시지·키는 서버에서 지워지고, 이 PC 는 새 키로 새 기기가 된다 — 친구는 안전 번호를 다시 확인한다.
    """
    _api("POST", "move")
    return connect()


def _new_device(con):
    me = _vz().Account()
    me.generate_one_time_keys(KEYS_TARGET)
    me.generate_fallback_key()
    with _tx(con):       # 키를 먼저 저장한다 — 등록 응답을 못 받아도 같은 키로 다시
        con.execute("INSERT INTO me(id, device, pickle, keys_since) VALUES (1, ?, ?, ?)",
                    (str(uuid.uuid4()), me.pickle(_key()), time.time()))
    return con.execute("SELECT * FROM me").fetchone(), me


def _forget_device(con):
    """이 PC 의 메신저 기기를 버린다. 지난 대화 기록은 남기고, 옛 기기로 만든 보낼 암호문은 실패로 끝낸다 (codex1 3c P1-2)."""
    with _tx(con):
        con.execute("UPDATE messages SET state='failed' WHERE id IN (SELECT client_id FROM outbox)")
        con.execute("DELETE FROM outbox")
        # 내 신원키가 바뀌면 안전 번호도 바뀐다 — 지금까지의 확인은 다시 받는다 (지난 메시지의 trusted 는 그대로) (codex1 3c NEW-P2-1)
        con.execute("UPDATE peers SET verified_ed=NULL")
        con.execute("UPDATE peer_devices SET verified=0")
        con.execute("DELETE FROM me")
        con.execute("DELETE FROM sessions")
    return None


def _register(con, row, me, acct: str, session: str) -> None:
    device, curve = row["device"], me.curve25519_key.to_base64()
    body = {"device_id": device, "proof": me.sign(bind_message(acct, session, device, curve).encode()).to_base64()}
    if not row["registered"]:
        body.update(identity_ed=me.ed25519_key.to_base64(), identity_curve=curve,
                    identity_sig=me.sign(device_message(acct, device, curve).encode()).to_base64(),
                    one_time_keys=_unpublished(me, device) if _fresh(row) else [], fallback=_fallback(me, device))
    _api("POST", "register", body)
    me.mark_keys_as_published()     # 처음 등록이면 키가 함께 올라갔고, 다시 묶기면 이미 올라가 있다


def _fresh(row) -> bool:
    return time.time() - row["keys_since"] <= RETRY_SECONDS


def _unpublished(me, device: str) -> list[dict]:
    return [{"id": key_id, "key": key.to_base64(),
             "signature": me.sign(key_message(device, key_id, key.to_base64()).encode()).to_base64()}
            for key_id, key in me.one_time_keys.items()]


def _fallback(me, device: str) -> dict | None:
    keys = me.fallback_key
    if not keys:
        return None
    key = next(iter(keys.values())).to_base64()
    return {"key": key, "n": 1, "signature": me.sign(fallback_message(device, 1, key).encode()).to_base64()}


def _top_up(con, me, device: str, on_server: int) -> None:
    """서버의 일회용 키가 모자라면 새로 만들어 올린다. 올리기 전에 저장 — 응답을 못 받아도 같은 키로 다시.
    29일이 지난 묶음은 올리지 않고 버린다 — 그사이 서버가 쓴 키 기록을 지웠을 수 있다 (codex1 3c P1-4)."""
    row = con.execute("SELECT * FROM me").fetchone()
    if me.one_time_keys and not _fresh(row):
        me.mark_keys_as_published()             # 올리지 않은 채 '올린 것' 으로 — 이 비밀 키들은 쓰이지 않는다
        with _tx(con):
            con.execute("UPDATE me SET pickle=? WHERE id=1", (me.pickle(_key()),))
    if not me.one_time_keys and on_server >= KEYS_LOW:
        return
    if not me.one_time_keys:
        me.generate_one_time_keys(KEYS_TARGET - on_server)
        with _tx(con):
            con.execute("UPDATE me SET pickle=?, keys_since=? WHERE id=1", (me.pickle(_key()), time.time()))
    _api("POST", "keys", {"one_time_keys": _unpublished(me, device)})
    me.mark_keys_as_published()
    with _tx(con):
        con.execute("UPDATE me SET pickle=? WHERE id=1", (me.pickle(_key()),))


# ── 친구 ──

def join(handle: str, adult: bool = False) -> dict:
    """앱 팝업에서 메신저 시작 — 만 14세 이상 확인과 @아이디 (2026-12-03, 웹 계정 화면과 같은 서버 규칙). 화면이 이어서 connect."""
    if adult is not True:
        raise MessengerError("만 14세 이상만 메신저를 쓸 수 있습니다.")
    _who()
    _api("POST", "join", {"handle": str(handle or "").strip().lower(), "adult": True})
    return {"joined": True}


def find(handle: str) -> dict:
    return _api("POST", "find", {"handle": handle})


def friend(account_id: str, op: str) -> list[dict]:
    """op: request · accept · remove(거절·취소·끊기)."""
    _api("POST", "friend", {"account_id": account_id, "op": op})
    return friends()


def block(account_id: str, op: str) -> list[dict]:
    _api("POST", "block", {"account_id": account_id, "op": op})
    return friends()


def friends() -> list[dict]:
    """서버 목록을 받아 붙잡아 둔 신원키와 맞춘다. 신원키가 바뀐 친구는 다시 확인할 때까지 보내지 못한다."""
    data = _api("GET", "friends")
    with _one() as con:
        _remember(con, data["friends"])
        out = _list(con)
    blocked = {b["account_id"] for b in data.get("blocked", [])}
    # 차단한 사람은 '차단' 으로만 — 화면에서 풀 수 있게 (codex1 3d P2-5)
    return [f for f in out if f["account_id"] not in blocked] + [
        {"account_id": b["account_id"], "handle": b.get("handle"), "state": "blocked", "mine": True, "ready": False,
         "verified": False, "changed": False, "last": None} for b in data.get("blocked", [])]


def friend_handles() -> list[str] | None:
    """수락한 친구의 @아이디 — 서버에 묻지 않고 이 PC 에 붙잡아 둔 것만. 메신저가 바쁘면 None (비서가 기다리지 않게)."""
    with _one(wait=False) as con:
        if con is None:
            return None
        return [r["handle"] or "?" for r in con.execute("SELECT handle FROM peers WHERE state='accepted' ORDER BY handle")]


def _remember(con, listed: list[dict]) -> None:
    seen = set()
    with _tx(con):
        for f in listed:
            peer, device, ed, curve = f["account_id"], f.get("device_id"), f.get("identity_ed"), f.get("identity_curve")
            seen.add(peer)
            if device and not signed(ed, device_message(peer, device, curve), f.get("identity_sig") or ""):
                device = ed = curve = None          # 신원키가 서명하지 않은 암호키는 받지 않는다
            if device:   # 지나간 기기도 남긴다 — 기기를 바꾸기 전에 보낸 메시지를 풀 수 있게 (codex1 3c P1-3)
                con.execute("INSERT OR IGNORE INTO peer_devices(device, account, ed, curve) VALUES (?,?,?,?)",
                            (device, peer, ed, curve))
            old = con.execute("SELECT * FROM peers WHERE account=?", (peer,)).fetchone()
            if old is not None and not device:      # 서버가 기기를 안 줬다(아직 친구 아님·해제) — 붙잡은 키는 둔다
                device, ed, curve = old["device"], old["ed"], old["curve"]
            features = ",".join(x for x in (f.get("features") or []) if isinstance(x, str)) if f.get("device_id") else (old["features"] if old is not None else None)
            con.execute(
                """INSERT INTO peers(account, handle, state, mine, generation, device, ed, curve, features) VALUES (?,?,?,?,?,?,?,?,?)
                ON CONFLICT(account) DO UPDATE SET handle=excluded.handle, state=excluded.state, mine=excluded.mine,
                  generation=excluded.generation, device=excluded.device, ed=excluded.ed, curve=excluded.curve, features=excluded.features""",
                (peer, f.get("handle"), f["state"], int(bool(f.get("mine"))), int(f["generation"]), device, ed, curve, features))
        for row in con.execute("SELECT account FROM peers").fetchall():
            if row["account"] not in seen:
                con.execute("UPDATE peers SET state='ended' WHERE account=?", (row["account"],))
        drop_assist(con)


def _list(con) -> list[dict]:
    out = []
    for p in con.execute("""SELECT p.*, (SELECT max(at) FROM messages m WHERE m.peer=p.account AND m.outgoing=0
            AND m.state='received' AND m.room IS NULL) AS last, (SELECT at FROM seen s WHERE s.account=p.account) AS seen,
            (SELECT max(at) FROM messages m WHERE m.peer=p.account AND m.room IS NULL) AS active,
            (SELECT count(*) FROM messages m WHERE m.peer=p.account AND m.outgoing=0 AND m.state='received' AND m.room IS NULL
             AND m.at > coalesce((SELECT at FROM seen s WHERE s.account=p.account), 0)) AS unread,
            (SELECT gid FROM group_members g WHERE g.account=p.account) AS grp FROM peers p
            WHERE p.state<>'ended' OR EXISTS (SELECT 1 FROM messages m WHERE m.peer=p.account AND m.room IS NULL)
            ORDER BY p.handle""").fetchall():   # 끝난 친구도 기록이 있으면 '지난 대화' 로 (codex1 3d P2-5)
        out.append({"account_id": p["account"], "handle": p["handle"], "state": p["state"], "mine": bool(p["mine"]),
                    "ready": bool(p["ed"]), "verified": bool(p["ed"]) and p["verified_ed"] == p["ed"],
                    "changed": bool(p["verified_ed"]) and p["verified_ed"] != p["ed"],
                    "last": p["last"], "seen": p["seen"],   # 받은 시각·읽은 시각 — 화면이 '안 읽음' 을 정한다
                    "active": p["active"],
                    "unread": p["unread"],   # 안 읽은 받은 글 수 — 대화 목록 이름 왼쪽 빨간 숫자 (2026-12-03)   # 보내고 받은 것 중 마지막 — 대화 목록 최근순 (2026-12-02, codex1 ux 의견 3)
                    "group": p["grp"],
                    "images": "image1" in (p["features"] or "").split(","),
                    "files": "file1" in (p["features"] or "").split(","),
                    "keywords": _keywords(con, p["account"])})
    return out


# 멤버 그룹 (마스터 요청 2026-11-18) — 친구를 '구매팀' 처럼 묶는다. 이 PC·이 계정 안에만 있고 서버·상대에게 안 간다.
# 친구 하나는 그룹 하나에. 그룹을 지우면 친구는 '그룹 없음' 으로 돌아간다.
GROUP_NAME_MAX = 20
GROUPS_MAX = 30


def _group_name(name) -> str:
    name = " ".join(str(name or "").split())
    if not 1 <= len(name) <= GROUP_NAME_MAX:
        raise MessengerError(f"그룹 이름은 1~{GROUP_NAME_MAX}자로 적어 주세요.")
    return name


@contextmanager
def _local():
    """그룹처럼 이 PC 표만 만지는 일 — 메신저 작업 잠금(_busy)을 기다리지 않는다. 받기(sync)가 서버를 기다리는 동안
    그룹 읽기가 최대 30초 줄을 서서 화면이 멈춘 것처럼 보였다 (마스터 2026-11-19). 동시 쓰기는 SQLite 잠금이 맡는다."""
    _live()
    con = _db()
    try:
        yield con
    finally:
        con.close()


def groups() -> list[dict]:
    with _local() as con:
        return [{"id": r["id"], "name": r["name"], "count": r["n"]} for r in con.execute(
            "SELECT g.id, g.name, (SELECT count(*) FROM group_members m WHERE m.gid=g.id) AS n FROM groups g ORDER BY g.name")]


def group_save(name: str, gid: str = "") -> list[dict]:
    """gid 가 없으면 새 그룹, 있으면 이름 바꾸기."""
    name = _group_name(name)
    with _local() as con, _tx(con):
        if con.execute("SELECT 1 FROM groups WHERE name=? AND id<>?", (name, gid or "")).fetchone():
            raise MessengerError("같은 이름의 그룹이 있어요.")
        if gid:
            if not con.execute("UPDATE groups SET name=? WHERE id=?", (name, gid)).rowcount:
                raise MessengerError("그 그룹을 찾지 못했어요.")
        elif con.execute("SELECT count(*) FROM groups").fetchone()[0] >= GROUPS_MAX:
            raise MessengerError(f"그룹은 {GROUPS_MAX}개까지 만들 수 있어요.")
        else:
            con.execute("INSERT INTO groups(id, name) VALUES (?,?)", (uuid.uuid4().hex, name))
    return groups()


def group_delete(gid: str) -> list[dict]:
    with _local() as con, _tx(con):
        con.execute("DELETE FROM group_members WHERE gid=?", (gid,))
        con.execute("DELETE FROM groups WHERE id=?", (gid,))
    return groups()


def group_assign(account_id: str, gid: str = "") -> list[dict]:
    """친구를 그룹에 넣는다. gid 가 비면 그룹에서 뺀다."""
    with _local() as con, _tx(con):
        if not con.execute("SELECT 1 FROM peers WHERE account=?", (account_id,)).fetchone():
            raise MessengerError("그 친구를 찾지 못했어요.")
        con.execute("DELETE FROM group_members WHERE account=?", (account_id,))
        if gid:
            if not con.execute("SELECT 1 FROM groups WHERE id=?", (gid,)).fetchone():
                raise MessengerError("그 그룹을 찾지 못했어요.")
            con.execute("INSERT INTO group_members(account, gid) VALUES (?,?)", (account_id, gid))
    return groups()


# 대화 키워드 — 메인 그래프에 친구 옆 작은 노드로 (마스터 요청 2026-11-10). 이 PC 안에서만 센다 — 서버·로그로 안 나간다.
# ponytail: 조사 떼기 + 빈도. 형태소 분석기 없이 — 엉뚱한 낱말이 자주 뜨면 그때 분석기를 붙인다.
_WORD = re.compile(r"[가-힣A-Za-z0-9]{2,}")
_JOSA = ("에서는", "으로는", "에게서", "이에요", "예요", "입니다", "습니다", "니다", "에서", "에게", "으로", "까지", "부터",
         "하고", "이랑", "처럼", "보다", "은", "는", "이", "가", "을", "를", "에", "의", "도", "로", "와", "과", "요", "만")
_STOP = {"안녕하세요", "감사합니다", "고맙습니다", "네네", "그리고", "그런데", "그래서", "지금", "오늘", "내일", "확인",
         "부탁드립니다", "부탁해요", "알겠습니다", "수고하세요", "수고", "보냈어", "보냈어요", "있어", "없어", "그럼", "근데",
         "the", "and", "you", "for", "ok", "ㅎㅎ", "ㅋㅋ", "시험"}


def _stem(w: str) -> str:
    for j in _JOSA:
        if w.endswith(j) and len(w) - len(j) >= 2:
            return w[: -len(j)]
    return w


_CODE = re.compile(r"(?=.*[a-z])(?=.*\d)[a-z0-9]{6,}")   # 공유 번호·해시처럼 영문+숫자가 섞인 긴 토막 — 사람이 쓴 낱말이 아니다


def _keywords(con, peer: str, top: int = 3) -> list[str]:
    """사람이 주고받은 글에서만 — 할 일 공유 알림(앱끼리의 데이터)은 빼고, 번호 같은 토막도 뺀다 (마스터 2026-11-19)."""
    from vader.core.todo import SHARE_MARK
    count: dict[str, int] = {}
    for r in con.execute("SELECT text FROM messages WHERE peer=? AND room IS NULL AND text IS NOT NULL ORDER BY at DESC LIMIT 300", (peer,)):
        text = _unseal(r["text"])
        if text.startswith(SHARE_MARK) or messenger_image.app_data(text):
            continue
        for w in _WORD.findall(text):
            w = _stem(w.lower())
            if w not in _STOP and not w.isdigit() and not _CODE.fullmatch(w):
                count[w] = count.get(w, 0) + 1
    return [w for w, _ in sorted(count.items(), key=lambda kv: (-kv[1], kv[0]))[:top]]


def mark_seen(account_id: str, at: float) -> bool:
    """화면에 그린 받은 메시지의 시각까지 읽음. 앱을 껐다 켜도 남는다 (마스터 지적 2026-11-09 — 화면 저장소는 끄면 지워졌다)."""
    with _one() as con:
        con.execute("INSERT INTO seen(account, at) VALUES (?, ?) ON CONFLICT(account) DO UPDATE SET at=max(at, excluded.at)",
                    (str(account_id), float(at)))
    return True


def _number(con, acct: str, me, account_id: str):
    p = con.execute("SELECT * FROM peers WHERE account=?", (account_id,)).fetchone()
    if me is None or p is None or not p["ed"]:
        raise MessengerError("아직 안전 번호를 만들 수 없습니다. 친구가 메신저를 열면 생깁니다.")
    return safety_number(acct, me.ed25519_key.to_base64(), account_id, p["ed"]), p


def safety(account_id: str) -> dict:
    """안전 번호. 두 사람이 다른 길(전화·대면)로 같은 숫자인지 확인한 뒤 verify 를 부른다."""
    acct, _ = _who()
    with _one() as con:
        number, p = _number(con, acct, _me(con)[1], account_id)
        return {"number": number, "verified": p["verified_ed"] == p["ed"]}


def verify(account_id: str, number: str) -> dict:
    """사람이 같은 숫자를 확인했다고 누른 뒤. 화면에 보인 번호와 지금 키가 같을 때만, 그 키를 확인된 것으로 —
    비교와 저장을 한 잠금·한 거래에서 (codex1 3c P1-1)."""
    acct, _ = _who()
    with _one() as con, _tx(con):
        current, p = _number(con, acct, _me(con)[1], account_id)
        if number != current:
            raise MessengerError("그사이 키가 바뀌었습니다. 안전 번호를 다시 확인해 주세요.")
        con.execute("UPDATE peers SET verified_ed=? WHERE account=? AND ed=?", (p["ed"], account_id, p["ed"]))
        con.execute("UPDATE peer_devices SET verified=1 WHERE device=? AND ed=?", (p["device"], p["ed"]))
    return {"verified": True}


# ── 보내기 ──

def send(account_id: str, text: str) -> dict:
    text = (text or "").strip()
    if not text or len(text) > MAX_TEXT:
        raise MessengerError(f"메시지는 1~{MAX_TEXT}자로 보내 주세요.")
    with _one() as con:
        row, me = _me(con)
        p = con.execute("SELECT * FROM peers WHERE account=?", (account_id,)).fetchone()
        if me is None or not row["registered"]:
            raise MessengerError("메신저를 먼저 여세요.")
        if p is None or p["state"] != "accepted" or not p["ed"]:
            raise MessengerError("친구에게만 보낼 수 있습니다.")
        if p["verified_ed"] != p["ed"]:
            raise MessengerError("안전 번호를 확인한 뒤에 보낼 수 있습니다.")
        return _queue(con, me, row, p, text)


def _queue(con, me, row, p, text: str, attachment: str | None = None, image: tuple | None = None) -> dict:
    """암호화해 보낼 상자에 넣고 올린다. 사진이면 첨부 번호를 보내기에 싣고, 내 사본을 함께 저장한다."""
    session = _latest(con, p["device"])
    if session is None:
        session = _open_session(me, p)
    kind, body = session.encrypt(text.encode()).to_parts()
    client_id, now = str(uuid.uuid4()), time.time()
    with _tx(con):
        con.execute("INSERT OR REPLACE INTO sessions(sid, device, pickle, used) VALUES (?,?,?,?)",
                    (session.session_id, p["device"], session.pickle(_key()), now))
        epoch = con.execute("SELECT since FROM assist_epoch WHERE account=?", (p["account"],)).fetchone()
        con.execute("INSERT INTO outbox(client_id, sender, peer, device, generation, kind, body, created, attachment, assist_epoch) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (client_id, row["device"], p["account"], p["device"], p["generation"], kind, base64.b64encode(body).decode(), now, attachment,
                     epoch["since"] if epoch else None))
        con.execute("INSERT INTO messages(id, peer, outgoing, text, at, state, device, trusted) VALUES (?,?,1,?,?,'queued',?,1)",
                    (client_id, p["account"], _seal(text), now, p["device"]))
        if image is not None:
            jpeg, w, h = image
            con.execute("INSERT INTO images(id, data, state, w, h) VALUES (?,?,'ok',?,?)",
                        (client_id, _seal(base64.b64encode(jpeg).decode()), w, h))
    _flush(con, row["device"])
    return _message(con.execute(_MESSAGE_ROW + " WHERE m.id=?", (client_id,)).fetchone())


# ── 사진 (2026-11-25) ──
# 화면이 고른 사진을 먼저 다시 만들어 미리보기로 보여 주고(원본은 화면에 안 감), 사람이 [보내기] 를 누르면 그 결과를 보낸다.
_prepared: dict = {}                  # token → (jpeg, w, h) — 메모리에만, 잠그면 비운다
_files: dict = {}                     # token → (이름, 바이트) — 사진이 아닌 파일 (2026-12-03)
_PREPARED_MAX = 10


def prepare_image(data: str = "", path: str = "") -> dict:
    """화면이 넘긴 원본(base64) 또는 창에 끌어다 놓은 파일 경로 → 다시 만든 JPEG 미리보기와 표. 원본 크기를 읽기 전에 막는다.
    경로는 창(Tauri)이 끌기를 가로채 화면이 파일을 못 받을 때만 온다 — 다시 만든 사진만 돌려주므로 원본은 화면에 안 간다."""
    if path:
        if not isinstance(path, str) or Path(path).suffix.lower() not in (".jpg", ".jpeg", ".png"):
            raise MessengerError("JPG·PNG 사진만 보낼 수 있어요.")
        try:
            with open(path, "rb") as fh:
                raw = fh.read(messenger_image.RAW_MAX + 1)     # 한 번 연 파일에서 상한+1 까지만 — 그사이 커져도 더 읽지 않는다
        except OSError:
            raise MessengerError("사진을 읽지 못했어요.") from None
        if len(raw) > messenger_image.RAW_MAX:
            raise MessengerError("사진은 20MB 까지 보낼 수 있어요.")
        data = base64.b64encode(raw).decode()
    if not isinstance(data, str) or len(data) > (messenger_image.RAW_MAX * 4) // 3 + 8:
        raise MessengerError("사진은 20MB 까지 보낼 수 있어요.")
    try:
        raw = base64.b64decode(data, validate=True)
        jpeg, w, h = messenger_image.clean(raw)
    except messenger_image.ImageRefused as exc:
        raise MessengerError(str(exc)) from None
    except ValueError:
        raise MessengerError("사진을 읽지 못했어요.") from None
    while len(_prepared) >= _PREPARED_MAX:
        _prepared.pop(next(iter(_prepared)))
    token = str(uuid.uuid4())
    _prepared[token] = (jpeg, w, h)
    return {"token": token, "w": w, "h": h, "preview": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()}


def prepare_file(path: str = "", data: str = "", name: str = "") -> dict:
    """사진이 아닌 파일 (2026-12-03) — 경로(창에 끌어다 놓기) 또는 화면이 읽은 base64. 서버 칸에 맞게 1.5MB 까지, 읽기 전에 막는다."""
    cap = messenger_image.FILE_MAX
    if path:
        if not isinstance(path, str):
            raise MessengerError("파일을 읽지 못했어요.")
        name = name or Path(path).name
        try:
            with open(path, "rb") as fh:
                raw = fh.read(cap + 1)
        except OSError:
            raise MessengerError("파일을 읽지 못했어요.") from None
    else:
        if not isinstance(data, str) or len(data) > (cap * 4) // 3 + 8:
            raise MessengerError("파일은 1.5MB 까지 보낼 수 있어요.")
        try:
            raw = base64.b64decode(data, validate=True)
        except ValueError:
            raise MessengerError("파일을 읽지 못했어요.") from None
    if not raw:
        raise MessengerError("빈 파일은 보낼 수 없어요.")
    if len(raw) > cap:
        raise MessengerError("파일은 1.5MB 까지 보낼 수 있어요.")
    while len(_files) >= _PREPARED_MAX:
        _files.pop(next(iter(_files)))
    token, safe = str(uuid.uuid4()), messenger_image.safe_name(name)
    _files[token] = (safe, raw)
    return {"token": token, "name": safe, "size": len(raw), "file": True}


def drop_prepared(token: str = "") -> None:
    """미리보기를 버린다 (취소·잠금·계정 전환). 비우면 전부."""
    if token:
        _prepared.pop(token, None)
        _files.pop(token, None)
    else:
        _prepared.clear()
        _files.clear()


def send_image(account_id: str, token: str) -> dict:
    """미리보기로 확인한 사진을 친구에게. 안전 번호를 확인한, 사진을 받을 수 있는 기기에만."""
    return _send_sealed(account_id, token, file=False)


def send_file(account_id: str, token: str) -> dict:
    """고른 파일을 친구에게 (2026-12-03). 사진과 같은 조건 + 파일을 받을 수 있는 기기에만."""
    return _send_sealed(account_id, token, file=True)


def _send_sealed(account_id: str, token: str, *, file: bool) -> dict:
    image = (_files if file else _prepared).get(token)
    if image is None:
        raise MessengerError("파일을 다시 골라 주세요." if file else "사진을 다시 골라 주세요.")
    with _one() as con:
        row, me = _me(con)
        p = con.execute("SELECT * FROM peers WHERE account=?", (account_id,)).fetchone()
        if me is None or not row["registered"]:
            raise MessengerError("메신저를 먼저 여세요.")
        if p is None or p["state"] != "accepted" or not p["ed"]:
            raise MessengerError("친구에게만 보낼 수 있습니다.")
        if p["verified_ed"] != p["ed"]:
            raise MessengerError("안전 번호를 확인한 뒤에 보낼 수 있습니다.")
        if ("file1" if file else "image1") not in (p["features"] or "").split(","):
            raise MessengerError("상대가 아직 파일을 받을 수 없는 버전이에요. 상대가 앱을 업데이트하면 보낼 수 있어요." if file
                                 else "상대가 아직 사진을 받을 수 없는 버전이에요. 상대가 앱을 업데이트하면 보낼 수 있어요.")
        body = image[1] if file else image[0]
        cipher, meta = messenger_image.seal(body, file=file)
        upload = {"upload_id": str(uuid.uuid4()), "recipient_account": account_id, "recipient_device": p["device"],
                  "generation": p["generation"], "data": base64.b64encode(cipher).decode()}
        try:
            attachment = _api("POST", "attach", upload)["id"]
        except account.AccountError as exc:
            if exc.status is not None:
                raise
            attachment = _api("POST", "attach", upload)["id"]    # 응답을 잃었다 — 같은 번호·같은 바이트로 한 번 더(같은 예약)
        (_files if file else _prepared).pop(token, None)
        text = (messenger_image.file_payload(attachment, meta, image[0], len(body)) if file
                else messenger_image.payload(attachment, meta, image[1], image[2]))
        return _queue(con, me, row, p, text, attachment, (body, None, None) if file else image)


def image(message_id: str) -> dict:
    """저장한 사진(다시 만든 JPEG) — 화면에 그릴 data URL."""
    with _one() as con:
        r = con.execute("SELECT i.data, i.state, m.text FROM images i JOIN messages m ON m.id=i.id WHERE i.id=?",
                        (message_id,)).fetchone()
        if r is None or r["state"] != "ok" or r["data"] is None:
            raise MessengerError("사진을 아직 받지 못했어요.")
        if r["text"] is None or messenger_image.parse(_unseal(r["text"])) is None:
            raise MessengerError("사진을 아직 받지 못했어요.")     # 파일은 미리보기로 내지 않는다 — 저장(export)만 (codex1 저장 회신 2 #2)
        return {"src": "data:image/jpeg;base64," + _unseal(r["data"])}


def export(message_id: str) -> tuple[str, bytes]:
    """다른 이름으로 저장할 (제안 이름, 바이트) — 받은·보낸 사진(다시 만든 JPEG)·파일 (2026-12-03)."""
    with _one() as con:
        r = con.execute("SELECT i.data, i.state, m.at, m.text FROM images i JOIN messages m ON m.id=i.id WHERE i.id=?",
                        (message_id,)).fetchone()
        if r is None or r["state"] != "ok" or r["data"] is None:
            raise MessengerError("아직 받지 못했어요.")
        doc = messenger_image.parse_file(_unseal(r["text"])) if r["text"] is not None else None
        stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(r["at"]))
        return (doc["name"] if doc else f"사진_{stamp}.jpg"), base64.b64decode(_unseal(r["data"]))


def _fetch_images(con) -> int:
    """받은 사진 글마다 암호문을 받아 확인·다시 만들기 → 저장 → 서버에서 지우기. 연결 문제는 다음 받기 때 다시.
    상태가 정해진 사진 수 — 화면이 기다리던 말풍선을 다시 그린다 (codex1 사진 회신 2 P2-5)."""
    settled = 0
    for r in con.execute("SELECT message, attachment, room FROM image_pending").fetchall():
        fetch = "room_attachment" if r["room"] else "attachment"
        msg = con.execute("SELECT text FROM messages WHERE id=?", (r["message"],)).fetchone()
        text = _unseal(msg["text"]) if msg and msg["text"] is not None else ""
        meta = messenger_image.parse(text) or messenger_image.parse_file(text)
        is_file = meta is not None and "name" in meta
        state, data, size = "broken", None, (None, None)
        if meta is not None:
            try:
                got = _api("POST", fetch, {"id": r["attachment"]},
                           limit=(messenger_image.CIPHER_MAX * 4) // 3 + 1024)   # 읽는 동안 상한
            except account.AccountError as exc:
                if exc.status in (403, 404, 409, 410):
                    got = None
                    state = "expired"          # 기한이 지났거나 지워졌다 — 다시 오지 않는다
                elif exc.status == 413:
                    got = None
                    state = "broken"           # 정한 크기를 넘었다 — 그 사진만 끝내고 뒤의 사진을 처리
                else:
                    return settled             # 연결·제한·서버 사정 — 다음 받기 때 이어서
            if got is not None:
                try:
                    blob = str(got.get("data") or "")
                    if len(blob) > (messenger_image.CIPHER_MAX * 4) // 3 + 8:
                        raise messenger_image.ImageRefused("사진 크기가 맞지 않아요.")
                    jpeg = messenger_image.open_sealed(base64.b64decode(blob, validate=True), meta, file=is_file)
                    if is_file:      # 파일은 열지 않고 그대로 둔다 — 사람이 '다른 이름으로 저장' 할 때만 디스크로
                        if len(jpeg) != meta["size"]:
                            raise messenger_image.ImageRefused("파일 크기가 맞지 않아요.")   # 보이는 크기 = 저장할 바이트 (회신 2 #4)
                        state, data = "ok", _seal(base64.b64encode(jpeg).decode())
                    else:
                        jpeg, w, h = messenger_image.clean(jpeg, received=True)
                        state, data, size = "ok", _seal(base64.b64encode(jpeg).decode()), (w, h)
                except (messenger_image.ImageRefused, ValueError):
                    state = "broken"
        with _tx(con):
            con.execute("INSERT OR REPLACE INTO images(id, data, state, w, h) VALUES (?,?,?,?,?)",
                        (r["message"], data, state, *size))
            con.execute("DELETE FROM image_pending WHERE message=?", (r["message"],))
            if state != "expired":
                con.execute("INSERT OR IGNORE INTO image_ack(attachment, room) VALUES (?,?)", (r["attachment"], r["room"]))
        settled += 1
    for room, action in ((False, "attachment_ack"), (True, "room_attachment_ack")):   # 1:1·방 사진 ack 는 따로 (방 회신 1 P1-3)
        ids = [r["attachment"] for r in con.execute(
            f"SELECT attachment FROM image_ack WHERE room IS {'NOT ' if room else ''}NULL LIMIT 100").fetchall()]
        if ids:
            try:
                _api("POST", action, {"ids": ids})        # 저장한 뒤에만 — 실패하면 다음 받기 때 다시
                con.execute(f"DELETE FROM image_ack WHERE attachment IN ({','.join('?' * len(ids))})", ids)
            except account.AccountError:
                pass                                      # ack 대기는 남기고, 이미 정한 사진 상태는 화면에 알린다 (회신 3 P2-2)
    return settled


def _latest(con, device: str):
    row = con.execute("SELECT pickle FROM sessions WHERE device=? ORDER BY used DESC LIMIT 1", (device,)).fetchone()
    return _vz().Session.from_pickle(row["pickle"], _key()) if row else None


def _open_session(me, p, room: str | None = None):
    """상대 기기의 일회용 키 하나로 첫 세션을 연다. 서버가 준 키가 붙잡아 둔 신원키로 서명됐는지 확인한다.
    room 이면 방 안에서만 받는 키 (친구가 아니어도, 방 회신 1 P1-1)."""
    vz = _vz()
    got = (_api("POST", "room_claim", {"room": room, "account_id": p["account"], "device_id": p["device"]}) if room
           else _api("POST", "claim", {"account_id": p["account"], "device_id": p["device"]}))
    if (got["device_id"], got["identity_ed"], got["identity_curve"]) != (p["device"], p["ed"], p["curve"]):
        raise MessengerError("상대의 키가 바뀌었습니다. 친구 목록을 새로 받고 안전 번호를 다시 확인해 주세요.")
    k = got["key"]
    message = (fallback_message(p["device"], int(k.get("n", 0)), k["key"]) if k["fallback"]
               else key_message(p["device"], k["id"], k["key"]))
    if not signed(p["ed"], message, k["signature"]):
        raise MessengerError("상대 기기의 키 서명이 맞지 않아 보내지 않았습니다.")
    return me.create_outbound_session(vz.Curve25519PublicKey.from_base64(p["curve"]),
                                      vz.Curve25519PublicKey.from_base64(k["key"]))


def _flush(con, my_device: str) -> None:
    """저장해 둔 암호문을 순서대로 올린다. 연결이 안 되면 멈추고 다음에 같은 바이트로 다시."""
    for o in con.execute("SELECT * FROM outbox ORDER BY created").fetchall():
        state = "sent"
        if o["sender"] != my_device or time.time() - o["created"] > RETRY_SECONDS:
            state = "failed"     # 다른(옛) 기기가 만든 암호문이거나 서버 기록 기한이 지났다
        else:
            try:
                _api("POST", "send", {"client_id": o["client_id"], "recipient_account": o["peer"],
                                      "recipient_device": o["device"], "generation": o["generation"],
                                      "kind": o["kind"], "body": o["body"],
                                      **({"attachment_id": o["attachment"]} if o["attachment"] else {}),
                                      **({"assist_epoch": o["assist_epoch"]} if o["assist_epoch"] else {})})
            except account.AccountError as exc:
                if exc.status not in (400, 403, 409):
                    return               # 연결·제한(429)·아직 다시 묶기 전(412)·서버 사정 — 다음에
                state = "failed"         # 친구가 아님·기기가 바뀜 — 같은 바이트로는 영영 안 된다
        with _tx(con):
            con.execute("DELETE FROM outbox WHERE client_id=?", (o["client_id"],))
            con.execute("UPDATE messages SET state=? WHERE id=?", (state, o["client_id"]))


# ── 받기 ──

def sync() -> dict:
    """화면이 열려(잠기지 않은) 동안 몇 초마다 부른다. 다른 메신저 일이 돌고 있으면 이번은 건너뛴다."""
    try:
        if (config.data_dir() / "messenger.sqlite3").exists():
            flush_revokes()   # 서버에 못 닿은 '받은 글도' 끄기 — 다시
    except MessengerError:
        pass
    with _one(wait=False) as con:
        if con is None:
            return {"skipped": True}
        row, me = _me(con)
        if me is None or not row["registered"]:
            return {"received": 0}
        _flush(con, row["device"])
        messenger_rooms.flush(con, row["device"])
        got, refreshed, used_keys, fresh_ids = 0, False, False, []
        while True:
            messages = _api("GET", "inbox")["messages"]
            if not messages:
                break
            done = []
            for m in messages:
                known = _sender(con, m)
                if known is None and not refreshed:
                    _remember(con, _api("GET", "friends")["friends"])    # 새 친구·기기 — 한 번만 새로 받는다
                    messenger_rooms.store(con, _api("GET", "rooms")["rooms"])   # 방에서만 아는 멤버 기기도
                    refreshed = True
                    known = _sender(con, m)
                used_keys |= m["kind"] == 0
                fresh = _receive(con, me, known, m)
                got += fresh
                if fresh:
                    fresh_ids.append(m["id"])
                done.append(m["id"])
            _api("POST", "ack", {"ids": done})        # 저장한 뒤에만. 잠겼으면 여기서 멈추고 다음에 다시 받는다
            _apply_shares(con)
            if len(messages) < 100:
                break
        if used_keys:
            _top_up(con, me, row["device"], int(_api("GET", "me")["one_time_keys"]))
        images = _fetch_images(con)    # 받은 사진 — 연결 문제면 다음에 이어서
        waiting = _apply_shares(con)   # 지난번에 적용 못 한 것도 — 받은 글이 없어도 다시 시도
        alerts = _alerts(con, fresh_ids)
        return {"received": got, **({"new": alerts} if alerts else {}), **({"images": images} if images else {}),
                **({"shares_waiting": waiting} if waiting else {})}


PREVIEW_MAX = 80


def _alerts(con, ids: list[str]) -> list[dict]:
    """이번에 새로 받은 글의 알림 재료 — 대화(conv)·보낸 사람·방 이름·한 줄 미리보기 (마스터 2026-12-04: 카톡처럼).
    받은 글은 한 번의 sync 에서만 새 글이라, 누가 받든(화면·트레이) 한 번만 알린다. 할 일 공유 표시 글은 뺀다.
    안전 번호를 확인하지 않은 1:1 상대의 글은 내용을 싣지 않는다."""
    from vader.core.todo import SHARE_MARK
    out, me = [], (_who()[0] if ids else "")
    for mid in ids:
        r = con.execute("SELECT m.peer, m.text, m.trusted, m.room, p.handle FROM messages m "
                        "LEFT JOIN peers p ON p.account=m.peer WHERE m.id=? AND m.outgoing=0", (mid,)).fetchone()
        if not r or r["text"] is None:
            continue
        text, room = _unseal(r["text"]), r["room"]
        if text.startswith(SHARE_MARK):
            continue
        handle, name = r["handle"], ""
        if room:
            x = con.execute("SELECT handle FROM room_members WHERE room=? AND account=?", (room, r["peer"])).fetchone()
            handle = handle or (x and x["handle"])
            row = con.execute("SELECT name FROM rooms WHERE id=?", (room,)).fetchone()
            if row and row["name"]:
                name = _unseal(row["name"])
            else:
                name = messenger_rooms._default_name(con, room, me)
        if not (r["trusted"] or room):      # 확인 전 1:1 은 종류도 싣지 않는다 (codex1 회신 2)
            preview = "안전 번호 확인 전에 받은 메시지"
        elif messenger_image.parse(text):
            preview = "사진"
        elif messenger_image.parse_file(text):
            preview = "파일"
        else:
            preview = " ".join(text.split())
            preview = preview[:PREVIEW_MAX - 1] + "…" if len(preview) > PREVIEW_MAX else preview
        out.append({"conv": f"room:{room}" if room else f"dm:{r['peer']}", "who": "@" + (handle or "알 수 없음"),
                    "room": name, "text": preview, "owner": me})   # 누를 때 같은 계정인지 본다
    return out


def _room_recipients(con, mid: str) -> list | None:
    """내 방 글을 받은 계정들. 아직 서버 답을 기다리는 중(queued — 결과 묻기 재시도 포함)이면 None: 판정을 미룬다 (방 impl 회신 8)."""
    r = con.execute("SELECT state, recipients FROM messages WHERE id=? AND outgoing=1", (mid,)).fetchone()
    if r is not None and r["state"] == "queued":
        return None
    return json.loads(r["recipients"] or "[]") if r is not None else []


def _apply_shares(con) -> int:
    """적용 대기 중인 할 일 공유를 적용한다. 성공(또는 우리 글이 아님·친구 아님)만 지우고, 실패는 남겨 다음 받기 때 다시. 남은 수."""
    from vader.core import todo
    for r in con.execute("SELECT message, account FROM share_pending").fetchall():
        msg = con.execute("SELECT text, room FROM messages WHERE id=?", (r["message"],)).fetchone()
        p = con.execute("SELECT state FROM peers WHERE account=?", (r["account"],)).fetchone()
        try:
            if msg and msg["text"] is not None and msg["room"]:
                todo.receive_room_share(msg["room"], r["account"], _unseal(msg["text"]), r["message"],
                                        recipients_of=lambda mid: _room_recipients(con, mid))
            elif msg and msg["text"] is not None and p and p["state"] == "accepted":
                todo.receive_share(r["account"], _unseal(msg["text"]), r["message"])
        except Exception:   # noqa: BLE001 — 할 일 저장소 오류 등: 남겨 두고 다음에
            continue
        con.execute("DELETE FROM share_pending WHERE message=?", (r["message"],))
    return con.execute("SELECT count(*) FROM share_pending").fetchone()[0]


def _sender(con, m):
    """보낸 기기를 우리가 서명으로 확인해 둔 기기 중에서 찾는다 — 지금 기기가 아니어도 (codex1 3c P1-3)."""
    return con.execute("SELECT * FROM peer_devices WHERE device=? AND account=?",
                       (m["sender_device"], m["sender_account"])).fetchone()


def _receive(con, me, known, m) -> int:
    """하나를 풀어 저장한다. 1 이면 새 메시지. 이미 받은 것·못 푸는 것도 기록해 다시 오지 않게 한다.
    풀기(형식·암호)가 실패하면 '읽을 수 없음' 으로 남기고 넘어간다. 저장이 실패하면 예외 — ack 하지 않는다."""
    if con.execute("SELECT 1 FROM messages WHERE id=?", (m["id"],)).fetchone():
        return 0
    at = time.time()
    found = _decrypt(con, me, known, m) if known is not None else None
    with _tx(con):
        if found is None:      # 모르는 기기이거나 풀 수 없다 — 지우지 않고 '읽을 수 없음' 으로 남긴다
            con.execute("INSERT INTO messages(id, peer, outgoing, text, at, state, device, trusted, room, room_seq) "
                        "VALUES (?,?,0,NULL,?,'unreadable',?,0,?,?)",
                        (m["id"], m["sender_account"], at, m["sender_device"], m.get("room"), m.get("room_seq")))
            return 0
        session, raw, account_changed = found
        # 암호는 풀렸으니 세션·계정 상태는 글자가 아니어도 저장한다 — 다음 메시지를 풀 수 있게 (codex1 3c NEW-P1-2)
        con.execute("INSERT OR REPLACE INTO sessions(sid, device, pickle, used) VALUES (?,?,?,?)",
                    (session.session_id, known["device"], session.pickle(_key()), at))
        if account_changed:
            con.execute("UPDATE me SET pickle=? WHERE id=1", (me.pickle(_key()),))
        try:
            plain = raw.decode()
        except UnicodeDecodeError:
            plain = None
        room = m.get("room")
        if room:      # 방 글 — 평문 앞의 방 번호가 서버가 준 방과 같아야 그 방 글 (서버가 다른 방으로 옮기지 못하게)
            plain = messenger_rooms.unwrap(room, plain)
        epoch = m.get("assist_epoch")
        con.execute("INSERT INTO messages(id, peer, outgoing, text, at, state, device, trusted, room, server_at, room_seq, assist_epoch) "
                    "VALUES (?,?,0,?,?,?,?,?,?,?,?,?)",
                    (m["id"], known["account"], _seal(plain) if plain is not None else None, at,
                     "received" if plain is not None else "unreadable", known["device"], int(known["verified"]),
                     room, messenger_rooms.server_time(m), m.get("room_seq") if room else None,
                     epoch if isinstance(epoch, str) and len(epoch) <= 80 and not room else None))
        from vader.core.todo import SHARE_MARK
        picture = (messenger_image.parse(plain) or messenger_image.parse_file(plain)) if plain is not None else None
        trusted = known["verified"] or room      # 방 멤버는 방 초대만으로 — 확인 안 된 표시는 화면이 (마스터 결정 4)
        if picture is not None and trusted:
            # 사진 — 글과 같은 거래에서 받기 대기로. 1:1 은 안전 번호를 확인한 상대의 사진만 받는다 (codex1 사진 회신)
            con.execute("INSERT OR IGNORE INTO image_pending(message, attachment, room) VALUES (?,?,?)", (m["id"], picture["id"], room))
        if plain is not None and trusted and plain.startswith(SHARE_MARK):
            # 할 일 공유 글 — 메시지와 같은 트랜잭션에서 적용 대기로 (codex1 todo-share 회신 2: 저장과 대기 사이에 죽어도 안 잃는다)
            con.execute("INSERT OR IGNORE INTO share_pending(message, account) VALUES (?,?)", (m["id"], known["account"]))
    return int(plain is not None)


def _decrypt(con, me, known, m):
    """(세션, 푼 바이트, 계정이 바뀌었나) 또는 None. 형식·암호 오류는 None (codex1 3c P2-2). 글자 확인은 부르는 쪽."""
    vz = _vz()
    try:
        kind = int(m["kind"])
        message = vz.AnyOlmMessage.from_parts(kind, base64.b64decode(m["body"], validate=True))
        pre = message.to_pre_key() if kind == 0 else None
    except Exception:
        return None
    for row in con.execute("SELECT pickle FROM sessions WHERE device=? ORDER BY used DESC", (known["device"],)).fetchall():
        session = vz.Session.from_pickle(row["pickle"], _key())
        if pre is not None and not session.session_matches(pre):
            continue
        try:
            return session, session.decrypt(message), False
        except Exception:        # 이 세션의 것이 아니다 — 다음 세션
            continue
    if pre is None:
        return None
    try:
        session, plain = me.create_inbound_session(vz.Curve25519PublicKey.from_base64(known["curve"]), pre)
        return session, plain, True
    except Exception:
        return None


# ── 비서에게 내 글 보여주기 (2026-11-27) ──
# conv: 'dm:<상대 계정>' / 'room:<방>'. 켠 때(since) 뒤에 쓴 글만. 끄면 줄이 지워지고, 다시 켜면 새 since 부터.
# 허용은 그 관계 동안만 (codex1 회신 2 #1): 친구 목록·방 목록을 맞출 때(_remember·rooms.store) 친구가 아니거나 방에 없으면
# 바로 지운다 — 다시 들어오려면 이 PC 가 초대를 받거나 친구 신청을 주고받아야 하니 그 사이 목록을 맞춘다.
# 1:1 은 친구 관계 번호(generation)도 붙잡는다 — 끊겼다 다시 맺어 번호가 바뀌면 예전 허용은 무효.
ASSIST_DAYS = 3
ASSIST_MAX = 40          # 모든 대화를 합친 건수
ASSIST_EACH = 300        # 한 건 글자 (공유·사진 글을 뺀 **뒤에** 자른다)
ASSIST_TOTAL = 6000      # 모든 대화를 합친 글자


def _conv_ok(con, conv: str, gen=None) -> bool:
    kind, _, key = conv.partition(":")
    if kind == "dm":
        p = con.execute("SELECT state, generation FROM peers WHERE account=?", (key,)).fetchone()
        return bool(p and p["state"] == "accepted" and (gen is None or p["generation"] == gen))
    if kind == "room":
        r = con.execute("SELECT state FROM rooms WHERE id=?", (key,)).fetchone()
        return bool(r and r["state"] == "joined")
    return False


def drop_assist(con) -> None:
    """관계가 끝난 대화의 허용을 지운다 — 목록을 맞출 때마다 (같은 거래 안에서 불러도 된다)."""
    for r in con.execute("SELECT conv, gen FROM assist_perm").fetchall():
        # 1:1 인데 관계 번호가 없다(앞 판에서 켠 것) — 어느 관계 때 켰는지 입증할 수 없으니 끈다
        if (r["conv"].startswith("dm:") and r["gen"] is None) or not _conv_ok(con, r["conv"], r["gen"]):
            con.execute("DELETE FROM assist_perm WHERE conv=?", (r["conv"],))


def _assist_rows(con) -> dict[str, float]:
    drop_assist(con)
    return {r["conv"]: r["since"] for r in con.execute("SELECT conv, since FROM assist_perm")}


def assist_list() -> list[str]:
    with _one() as con:
        return sorted(_assist_rows(con))


def assist_set(conv: str, on: bool) -> list[str]:
    conv = str(conv or "")
    with _one() as con:
        if on:
            if not _conv_ok(con, conv):
                raise MessengerError("친구이거나 들어가 있는 방만 켤 수 있어요.")
            p = con.execute("SELECT generation FROM peers WHERE account=?", (conv[3:],)).fetchone() if conv.startswith("dm:") else None
            con.execute("INSERT OR REPLACE INTO assist_perm(conv, since, gen) VALUES (?,?,?)", (conv, time.time(), p["generation"] if p else None))
        else:
            with _tx(con):    # '내 글' 해제와 '받은 글도' 철회 기록을 한 거래로 — 못 닿으면 남겨 두고 sync 마다 다시
                con.execute("DELETE FROM assist_perm WHERE conv=?", (conv,))
                if conv.startswith("dm:"):
                    _revoke_in(con, conv[3:])
        left = sorted(_assist_rows(con))
    if not on and conv.startswith("dm:"):
        flush_revokes()
    return left


def _iso(at) -> float | None:
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _ver(con, account_id: str) -> int:
    """상대별 끄기 버전 — 다른 대화를 끈 것이 이 대화의 켜기를 취소하지 않게 (codex1 next4 회신 5 #2)."""
    row = con.execute("SELECT n FROM assist_vers WHERE account=?", (str(account_id),)).fetchone()
    return row["n"] if row else 0


def _bump(con, account_id: str) -> None:
    con.execute("INSERT INTO assist_vers(account, n) VALUES (?, 1) ON CONFLICT(account) DO UPDATE SET n=n+1", (str(account_id),))


def _tag(mine, theirs) -> str | None:
    """동의 기간 꼬리표 — **두 사람 모두** 켠 기간일 때만(보낸 사람 since | 받는 사람 since). 한쪽이라도 없으면 붙이지 않는다."""
    return f"{mine}|{theirs}" if mine and theirs else None


def _remember_tag(account_id: str, got: dict, ver: int) -> bool:
    """서버가 준 양쪽 허용 기간을 붙잡아 둔다 — 보낼 통에 넣는 글마다 붙인다. 조회를 시작한 뒤 철회가 있었으면(버전이 바뀜)
    저장하지 않고 거짓 — 부른 쪽은 그 답을 쓰지 않는다(늦은 조회가 철회 전 허용을 돌려주지 않게, codex1 next4 회신 4 #1)."""
    tag = _tag(got.get("mine"), got.get("theirs"))
    with _one() as con, _tx(con):
        if _ver(con, account_id) != ver or con.execute("SELECT 1 FROM assist_revoke WHERE account=?", (str(account_id),)).fetchone():
            return False
        if tag:
            con.execute("INSERT OR REPLACE INTO assist_epoch(account, since) VALUES (?,?)", (str(account_id), tag))
        else:
            con.execute("DELETE FROM assist_epoch WHERE account=?", (str(account_id),))
        return True


def _pending(account_id: str) -> bool:
    with _one() as con:
        return con.execute("SELECT 1 FROM assist_revoke WHERE account=?", (str(account_id),)).fetchone() is not None


_ASSIST_NET = threading.Lock()


def flush_revokes() -> None:
    """서버에 아직 닿지 못한 끄기를 다시 보낸다 (sync 마다). 닿으면 지운다."""
    with _ASSIST_NET:
        _flush_revokes()


def _flush_revokes() -> None:
    with _one() as con:
        waiting = [r["account"] for r in con.execute("SELECT account FROM assist_revoke")]
    for acct in waiting:
        try:
            _api("POST", "assist_revoke", {"account_id": acct})
        except Exception:  # noqa: BLE001 — 다음 sync 에 또
            return
        with _one() as con:
            con.execute("DELETE FROM assist_revoke WHERE account=?", (acct,))


def _revoke_in(con, account_id: str) -> None:
    """끄기 기록 — 철회 의사·꼬리표 삭제·버전 올림을 부른 쪽의 거래 안에서 함께 (codex1 next4 회신 3 #3)."""
    con.execute("INSERT OR IGNORE INTO assist_revoke(account) VALUES (?)", (str(account_id),))
    con.execute("DELETE FROM assist_epoch WHERE account=?", (str(account_id),))
    _bump(con, account_id)


def _revoke(account_id: str) -> None:
    """끄기 — 내 쪽은 바로 끈다, 서버 삭제는 남겨 두고 닿을 때까지 다시 (codex1 next4 회신 2 #1)."""
    with _one() as con, _tx(con):
        _revoke_in(con, account_id)
    flush_revokes()


def recv_status(account_id: str) -> dict:
    """서버가 아는 '받은 글도' 허용 — {"mine", "theirs", "pending"}. 못 물으면 둘 다 None(보내지 않는 쪽).
    내 끄기가 아직 서버에 안 닿았으면 내 쪽에서는 꺼진 것(mine None)으로 — 상대 쪽 철회는 '대기' 로 보인다."""
    if _pending(account_id):
        flush_revokes()
    with _one() as con:
        ver = _ver(con, account_id)
    try:
        got = _api("POST", "assist_status", {"account_id": str(account_id)})
    except Exception:  # noqa: BLE001 — 확인 못 하면 받은 글은 안 간다. 화면은 '확인 못 함' 으로(꺼짐으로 확정하지 않는다)
        return {"mine": None, "theirs": None, "pending": _pending(account_id), "unknown": True}
    if not _remember_tag(account_id, got, ver):   # 조회하는 사이 끄기가 있었다 — 이 답은 쓰지 않는다(꺼진 것으로)
        return {"mine": None, "theirs": got.get("theirs"), "pending": _pending(account_id), "unknown": False, "stale": True}
    pending = _pending(account_id)
    return {"mine": None if pending else got.get("mine"), "theirs": got.get("theirs"), "pending": pending, "unknown": False}


def recv_set(account_id: str, on: bool) -> dict:
    """[받은 글도] 켜기·끄기. 켜려면 '내 글' 허용이 켜져 있어야 한다(끄면 함께 꺼짐은 assist_set 이 한다)."""
    if not on:
        _revoke(account_id)
        return recv_status(account_id)
    with _one() as con:          # 켜기를 접수한 때의 버전 — 잠금을 기다리는 사이 끄기가 있었으면 보내지 않는다 (codex1 next4 회신 5 #1)
        asked = _ver(con, account_id)
    if f"dm:{account_id}" not in assist_list():
        raise MessengerError("먼저 [비서에게 내 글 보여주기] 를 켜 주세요.")
    if _pending(account_id):
        flush_revokes()
        if _pending(account_id):
            raise MessengerError("앞서 끈 것이 아직 서버에 닿지 않았어요. 연결된 뒤 다시 켜 주세요.")
    with _ASSIST_NET:             # 켜기를 보내는 동안 끄기는 기다린다 — 끄기가 먼저 닿고 켜기가 뒤집는 일이 없게
        # 남은 철회를 **먼저** 서버와 맞추고(서버 확인으로만 기록이 없어진다), 그 **뒤에** 접수 버전·'내 글'·대기 여부를 한 번에 마지막으로 본다.
        # 이 확인과 켜기 보내기 사이에는 철회 기록을 지우는 일이 없다 — 잠금을 쥐고 있어 다른 보내기도 못 낀다 (codex1 next4 회신 7·8)
        _flush_revokes()
        with _one() as con:
            ver = _ver(con, account_id)
            still = ver == asked and con.execute("SELECT 1 FROM assist_perm WHERE conv=?", (f"dm:{account_id}",)).fetchone()                 and not con.execute("SELECT 1 FROM assist_revoke WHERE account=?", (str(account_id),)).fetchone()
        if not still:             # 그 사이 끄기(또는 '내 글' 끄기)가 있었거나 철회가 아직 안 닿았다 — 이 켜기는 보내지 않는다
            return {"mine": None, "theirs": None, "pending": _pending(account_id), "unknown": False, "cancelled": True}
        try:
            got = _api("POST", "assist_set", {"account_id": str(account_id), "on": True})
        except Exception:
            # 답을 못 받았다 — 서버엔 켜졌을 수 있다. 그 사이 사람이 껐으면(버전이 바뀜) 철회 기록을 남겨 sync 마다 다시 보낸다
            with _one() as con:
                if _ver(con, account_id) != ver:
                    con.execute("INSERT OR IGNORE INTO assist_revoke(account) VALUES (?)", (str(account_id),))
            _flush_revokes()
            raise
        if not _remember_tag(account_id, got, ver):
            # 켜기를 보내는 사이 끄기를 눌렀다 — 그 끄기를 서버에 다시 맞춘다. 버전은 올리지 않는다(사람의 새 선택이 아니다,
            # 뒤이어 접수된 켜기를 취소하지 않게 — codex1 next4 회신 6)
            with _one() as con:
                con.execute("INSERT OR IGNORE INTO assist_revoke(account) VALUES (?)", (str(account_id),))
            _flush_revokes()
            return {"mine": None, "theirs": got.get("theirs"), "pending": _pending(account_id), "unknown": False}
    return {"mine": got.get("mine"), "theirs": got.get("theirs"), "pending": False, "unknown": False}


def assist_mine(now: float | None = None, only: str | None = None) -> dict:
    """켠 대화에서 내가 보낸 글 — 최근 것부터 상한까지. {"messages":[{conv: r1…, at, text}], "convs", "since": {conv: since}}.
    conv 는 임시 번호(r1…)뿐이다. 'since' 는 보내기 직전 다시 확인(assist_still)에 쓴다 — 화면·AI 로는 안 간다."""
    from vader.core.todo import SHARE_MARK
    now = now or time.time()
    with _one() as con:
        rows = _assist_rows(con)
    if only is not None:          # 답장 초안 — 누른 대화 하나만
        rows = {c: s for c, s in rows.items() if c == only}
    if not rows:
        return {"messages": [], "convs": 0, "received": 0, "since": rows}
    # 받은 글 — 1:1 이고 서버가 양쪽 허용을 지금 확인해 줄 때만 (네트워크는 메신저 잠금 밖에서)
    recv = {}
    for conv in rows:
        if conv.startswith("dm:"):
            st = recv_status(conv[3:])
            if st["mine"] and st["theirs"] and _iso(st["mine"]) and _iso(st["theirs"]):
                recv[conv] = (st, max(_iso(st["mine"]), _iso(st["theirs"])))
    with _one() as con:
        rows = {c: s for c, s in _assist_rows(con).items() if only is None or c == only}
        found = []
        for conv, since in rows.items():
            kind, _, key = conv.partition(":")
            where = "m.room IS NULL AND m.peer=?" if kind == "dm" else "m.room=?"
            # outgoing=1 은 이 PC 가 보낼 때만 생긴다(받기는 늘 0) — 1:1 의 device 칸은 받는 기기라 거르는 데 쓰지 않는다
            for r in con.execute(f"""SELECT m.text, m.at FROM messages m WHERE {where} AND m.outgoing=1 AND m.state='sent'
                    AND m.text IS NOT NULL AND m.at>=? AND m.at>=? ORDER BY m.at DESC LIMIT ?""",
                                 (key, since, now - ASSIST_DAYS * 86400, ASSIST_MAX)):
                text = _unseal(r["text"])
                if text.startswith(SHARE_MARK) or messenger_image.app_data(text):
                    continue                      # 앱끼리의 자료 — 자르기 **전에** 뺀다
                found.append((r["at"], conv, text.strip()[:ASSIST_EACH], "me"))
            if conv in recv:
                for r in con.execute("""SELECT m.text, m.at FROM messages m WHERE m.room IS NULL AND m.peer=? AND m.outgoing=0
                        AND m.state='received' AND m.trusted=1 AND m.text IS NOT NULL AND m.server_at IS NOT NULL
                        AND m.server_at>=? AND m.assist_epoch=? AND m.at>=? ORDER BY m.at DESC LIMIT ?""",
                                     (key, recv[conv][1], _tag(recv[conv][0]["theirs"], recv[conv][0]["mine"]), now - ASSIST_DAYS * 86400, ASSIST_MAX)):
                    text = _unseal(r["text"])
                    if text.startswith(SHARE_MARK) or messenger_image.app_data(text):
                        continue
                    found.append((r["at"], conv, text.strip()[:ASSIST_EACH], "them"))
    found.sort(reverse=True)
    out, total, labels = [], 0, {}
    used = set()
    for at, conv, text, who in found[:ASSIST_MAX]:
        if not text or total + len(text) > ASSIST_TOTAL:
            continue
        total += len(text)
        label = labels.setdefault(conv, f"r{len(labels) + 1}")
        used.add((conv, who))
        out.append({"conv": label, "from": who, "at": time.strftime("%Y-%m-%dT%H:%M", time.localtime(at)), "text": text})
    out.reverse()                                 # 오래된 것부터 읽히게
    since = {c: rows[c] for c in labels}
    for conv, who in used:      # 받은 글을 실었으면 보내기 직전에 서버 허용을 다시 본다
        if who == "them":
            since["recv:" + conv] = [recv[conv][0]["mine"], recv[conv][0]["theirs"]]
    return {"messages": out, "convs": len(labels), "received": sum(1 for m in out if m["from"] == "them"), "since": since}


def assist_still(since: dict[str, float]) -> bool:
    """모은 뒤 실제로 보내기 직전 — 그 대화들이 아직 같은 허용(같은 since)으로 켜져 있나. 기다리는 사이 끄면 거짓."""
    if not since:
        return True
    with _one() as con:
        rows = _assist_rows(con)
    if not all(rows.get(c) == s for c, s in since.items() if not c.startswith("recv:")):
        return False
    for key, pair in since.items():   # 받은 글 — 상대가 그 사이 껐는지 서버에 다시 묻는다
        if key.startswith("recv:"):
            st = recv_status(key[len("recv:dm:"):])
            if [st["mine"], st["theirs"]] != list(pair):
                return False
    return True


# ── 기록 ──

def history(account_id: str, limit: int = 200) -> list[dict]:
    with _one() as con:
        rows = con.execute(_MESSAGE_ROW + " WHERE m.peer=? AND m.room IS NULL ORDER BY m.at DESC LIMIT ?",
                           (account_id, max(1, min(int(limit), 500)))).fetchall()
        return [_message(r) for r in reversed(rows)]


_MESSAGE_ROW = "SELECT m.*, i.state AS image_state, i.w AS image_w, i.h AS image_h FROM messages m LEFT JOIN images i ON i.id=m.id"


def _message(r) -> dict:
    """trusted: 받을 때 보낸 사람의 신원키를 안전 번호로 확인해 둔 상태였나. 내가 보낸 것은 늘 참.
    사진 글은 열쇠가 든 설명을 화면에 내지 않는다 — image: {state(ok·waiting·expired·broken·unchecked), w, h} 만."""
    text = _unseal(r["text"]) if r["text"] is not None else None
    out = {"id": r["id"], "outgoing": bool(r["outgoing"]), "at": r["at"], "state": r["state"],
           "trusted": bool(r["trusted"]), "text": text}
    doc = messenger_image.parse_file(text) if text is not None else None
    if doc is not None:      # 파일 — 이름·크기·받은 상태만, 열쇠는 내지 않는다 (2026-12-03)
        state = r["image_state"] or ("waiting" if r["trusted"] else "unchecked")
        out.update(text=None, file={"state": state, "name": doc["name"], "size": doc["size"]})
    picture = messenger_image.parse(text) if text is not None else None
    if picture is not None:
        state = r["image_state"] or ("waiting" if r["trusted"] else "unchecked")
        out.update(text=None, image={"state": state, "w": r["image_w"] or picture["w"], "h": r["image_h"] or picture["h"]})
    return out
