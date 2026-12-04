"""폰에서 할 일 보기 — 연결 코드로 증명한 폰만 붙잡고, 그 키로만 잠그며, 서명·nonce·판 번호가 맞는 변경만 적용한다."""
import json
from datetime import datetime, timedelta

import pytest

pytest.importorskip("cryptography")

from vader.core import account, phone, todo  # noqa: E402


class FakePhone:
    """폰 브라우저 흉내 — 같은 식으로 키·증명·서명을 만든다."""

    def __init__(self, code):
        from cryptography.hazmat.primitives.asymmetric import ec
        self.ecdh = ec.generate_private_key(ec.SECP256R1())
        self.sign = ec.generate_private_key(ec.SECP256R1())
        self.ecdh_key, self.sign_key = phone._raw(self.ecdh.public_key()), phone._raw(self.sign.public_key())
        self.k = phone._pair_key(code, self.ecdh_key)

    def proof(self):
        return phone._mac(self.k, f"{phone.PAIR}|phone|{self.ecdh_key}|{self.sign_key}")

    def op(self, pid, body):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
        text = json.dumps(body)
        r, s = decode_dss_signature(self.sign.sign(f"vader-phone-op-v1|{text}".encode(), ec.ECDSA(hashes.SHA256())))
        return {"body": text, "sig": phone._b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big"))}

    def open(self, pid, box, pc_key):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF
        body, sig = box.split(".")
        assert phone._verify(pc_key, sig, f"vader-phone-box-v1|{pid}|{body}")
        raw = phone._unb64u(body)
        info = phone.INFO + pid.encode()
        peer = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw[:65])
        key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(self.ecdh.exchange(ec.ECDH(), peer))
        return json.loads(AESGCM(key).decrypt(raw[65:77], raw[77:], info))


@pytest.fixture
def server(isolated_settings, monkeypatch):
    srv = {"phones": [], "ops": [], "puts": [], "acks": [], "approved": {}}

    def fake(method, action, body=None):
        if action == "pc":
            return {"phones": [dict(p) for p in srv["phones"]], "ops": list(srv["ops"])}
        if action == "approve":
            srv["approved"][body["phone_id"]] = body
            for p in srv["phones"]:
                if p["id"] == body["phone_id"]:
                    p["state"] = "approved"
        if action == "put":
            srv["puts"].append(body)
        if action == "ack":
            srv["acks"] += body["ids"]
            srv["ops"] = [o for o in srv["ops"] if o["id"] not in body["ids"]]
        return {}

    monkeypatch.setattr(phone, "_call", fake)
    monkeypatch.setattr(account, "signed_in", lambda: True)
    monkeypatch.setattr(account, "site", lambda: "https://example.test")
    phone._pairing = None
    return srv


def _pending(fp, pid, proof=None):
    return {"id": pid, "label": "iPhone", "ecdh_key": fp.ecdh_key, "sign_key": fp.sign_key,
            "proof": proof or fp.proof(), "state": "pending"}


def test_only_a_phone_that_proved_the_code_is_connected_and_the_pc_proves_itself_back(server):
    code = phone.start()["code"]
    real, stranger = FakePhone(code), FakePhone("ZZZZZZZZ")
    server["phones"] = [_pending(stranger, "p0"), _pending(real, "p1")]
    out = phone.phones()
    assert [p["id"] for p in out["phones"]] == ["p1"] and out["code"] is None and out["waiting"] == 1
    sent = server["approved"]["p1"]
    want = phone._mac(real.k, f"{phone.PAIR}|pc|p1|{real.ecdh_key}|{real.sign_key}|{sent['pc_key']}")
    assert sent["pc_proof"] == want                                   # 폰이 같은 코드로 PC 키를 확인할 수 있다
    assert "p0" not in server["approved"]                             # 코드를 모르는 요청은 승인하지 않는다


def test_sync_uses_only_pinned_keys_and_applies_signed_fresh_changes_once(server):
    a = todo.add("가나메디칼 명세서 확인")
    b = todo.add("다라상사 견적 보내기")
    code = phone.start()["code"]
    fp = FakePhone(code)
    server["phones"] = [_pending(fp, "p1")]
    phone.phones()
    pc_key = server["approved"]["p1"]["pc_key"]

    server["phones"][0]["ecdh_key"] = FakePhone("ZZZZZZZZ").ecdh_key   # 서버가 키를 바꿔 끼워도
    phone.sync()
    got = fp.open("p1", server["puts"][-1]["box"], pc_key)              # 붙잡은 진짜 폰 키로 잠갔다
    assert {c["title"] for c in got["cards"]} == {"가나메디칼 명세서 확인", "다라상사 견적 보내기"} and got["seq"] == 1
    phone.sync()
    assert len(server["puts"]) == 1                                     # 안 바뀌었으면 다시 안 올린다

    rev = {c["id"]: c["rev"] for c in got["cards"]}
    later = (datetime.now() + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    todo.done(b["id"]); todo.done(b["id"], undo=True)                  # PC 에서 끝냈다 되돌림 — 판 번호는 올라간다
    snooze = fp.op("p1", {"v": 1, "phone": "p1", "nonce": "n1", "card": a["id"], "op": "snooze",
                          "at": int(later.timestamp()), "rev": rev[a["id"]]})
    finish = fp.op("p1", {"v": 1, "phone": "p1", "nonce": "n2", "card": b["id"], "op": "done", "at": None, "rev": rev[b["id"]]})
    forged = FakePhone("ZZZZZZZZ").op("p1", {"v": 1, "phone": "p1", "nonce": "n3", "card": b["id"], "op": "done",
                                             "at": None, "rev": rev[b["id"]] + 2})
    server["ops"] = [{"id": "o1", "phone_id": "p1", **snooze}, {"id": "o2", "phone_id": "p1", **finish},
                     {"id": "o3", "phone_id": "p1", **forged}]
    assert phone.sync() == 1 and server["acks"] == ["o1", "o2", "o3"]
    cards = {c["id"]: c for c in todo.cards()}
    assert cards[a["id"]]["remind_at"].startswith(later.strftime("%Y-%m-%dT%H:%M"))
    assert cards[b["id"]]["state"] == "open"                            # 옛 판의 끝냄·위조 서명은 적용하지 않는다
    again = fp.open("p1", server["puts"][-1]["box"], pc_key)
    assert again["seq"] == 2 and again["results"] == {"n1": "applied", "n2": "conflict"}   # 위조 서명은 결과 목록에도 못 쓴다

    server["ops"] = [{"id": "o4", "phone_id": "p1", **snooze}]           # 같은 변경을 다시 보내도
    assert phone.sync() == 0

    server["phones"] = []                                               # 서버에서 끊겼으면 원장에서도 뺀다
    phone.sync()
    assert phone.phones()["phones"] == []


def test_a_lost_upload_never_reuses_its_sequence_number_and_totals_tell_the_phone_about_cut_cards(server, monkeypatch):
    todo.add("가나메디칼 명세서 확인")
    fp = FakePhone(phone.start()["code"])
    server["phones"] = [_pending(fp, "p1")]
    phone.phones()
    pc_key = server["approved"]["p1"]["pc_key"]
    real = phone._call

    def lost(method, action, body=None):
        if action == "put":
            server["puts"].append(body)              # 서버엔 들어갔는데 답을 못 받았다
            raise account.AccountError("웹에 연결하지 못했습니다.")
        return real(method, action, body)

    monkeypatch.setattr(phone, "_call", lost)
    with pytest.raises(account.AccountError):
        phone.sync()
    monkeypatch.setattr(phone, "_call", real)
    todo.add("다라상사 견적 보내기")
    phone.sync()
    first, second = (fp.open("p1", p["box"], pc_key) for p in server["puts"])
    assert (first["seq"], second["seq"]) == (1, 2) and len(second["cards"]) == 2
    phone.sync()
    assert fp.open("p1", server["puts"][-1]["box"], pc_key)["seq"] == 2   # 내용이 같으면 다시 안 보낸다

    monkeypatch.setattr(phone, "CARDS_MAX", 1)
    todo.add("마바물산 반품 접수")
    phone.sync()
    last = fp.open("p1", server["puts"][-1]["box"], pc_key)
    assert last["seq"] == 3 and len([c for c in last["cards"] if c["state"] == "open"]) == 1 and last["totals"]["open"] == 3


def _seal_ask(pc_ecdh, pid, nonce, exp, text):
    """폰 브라우저와 같은 식으로 질문을 PC 질문 키로 잠근다."""
    import os
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    peer = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), phone._unb64u(pc_ecdh))
    mine = ec.generate_private_key(ec.SECP256R1())
    info = (phone.ASK_INFO + pid).encode()
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(mine.exchange(ec.ECDH(), peer))
    iv = os.urandom(12)
    epk = mine.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    aad = f"{phone.ASK_INFO}{pid}|{nonce}|{exp}".encode()
    return phone._b64u(epk + iv + AESGCM(key).encrypt(iv, text.encode(), aad))


def _paired(server):
    fp = FakePhone(phone.start()["code"])
    server["phones"] = [_pending(fp, "p1")]
    phone.phones()
    return fp, server["approved"]["p1"]["pc_key"]


def test_a_phone_asks_the_same_assistant_only_when_allowed_and_each_question_runs_once(server, monkeypatch):
    """폰 질문 — PC 에서 허용한 폰만, 잠근 질문을 PC 키로만 풀고, 접수 → 실행 중 → 완료. 같은 질문은 한 번만 (codex1 회신 1)."""
    import time as clock
    fp, pc_key = _paired(server)
    talk = [{"role": "user", "content": "PC 에서 물은 말"}, {"role": "assistant", "content": "PC 에서 받은 답"}]
    phone.sync(history=lambda: talk)
    box = fp.open("p1", server["puts"][-1]["box"], pc_key)
    assert box["features"] == ["ask1"] and box["chat_ok"] is False and "chat" not in box   # 허용 전엔 대화를 싣지 않는다
    exp = int(clock.time()) + 300

    def ask(nonce, text, kid=None, when=exp):
        body = {"v": 1, "op": "ask", "phone": "p1", "nonce": nonce, "kid": kid or box["kid"], "exp": when,
                "ct": _seal_ask(box["pc_ecdh"], "p1", nonce, when, text)}
        return {"id": "o-" + nonce, "phone_id": "p1", **fp.op("p1", body)}

    server["ops"] = [ask("q0", "허용 전 질문")]
    phone.sync(history=lambda: talk)
    assert fp.open("p1", server["puts"][-1]["box"], pc_key)["asks"]["q0"]["s"] == "refused"

    phone.set_chat("p1", True)
    asked = []
    server["ops"] = [ask("q1", "오늘 할 일 알려 줘"), ask("q2", "두 번째 — 하나씩만"),
                     ask("q3", "만료", when=int(clock.time()) - 1), ask("q4", "옛 키", kid="old")]
    phone.sync(history=lambda: talk)
    states = {n: a["s"] for n, a in fp.open("p1", server["puts"][-1]["box"], pc_key)["asks"].items()}
    assert states == {"q0": "refused", "q1": "queued", "q2": "busy", "q3": "expired", "q4": "rekeyed"}
    assert phone.pending() and phone.run_asks(lambda t: asked.append(t) or "답: " + t) == 1
    assert asked == ["오늘 할 일 알려 줘"] and not phone.pending()
    server["ops"] = [ask("q1", "오늘 할 일 알려 줘")]                    # 같은 질문이 다시 와도
    phone.sync(history=lambda: talk + [{"role": "user", "content": "오늘 할 일 알려 줘"}])
    got = fp.open("p1", server["puts"][-1]["box"], pc_key)
    assert phone.run_asks(lambda t: asked.append(t)) == 0 and asked == ["오늘 할 일 알려 줘"]
    assert got["asks"]["q1"] == {"s": "done", "a": "답: 오늘 할 일 알려 줘"} and got["chat_ok"] is True
    assert got["chat"][-1]["content"] == "오늘 할 일 알려 줘"             # 허용한 폰은 같은 대화를 본다


def test_an_ask_cut_off_by_shutdown_is_never_resent_and_a_lock_keeps_it_waiting(server, monkeypatch):
    import time as clock
    fp, pc_key = _paired(server)
    phone.set_chat("p1", True)
    phone.sync()
    box = fp.open("p1", server["puts"][-1]["box"], pc_key)
    exp = int(clock.time()) + 300
    for n in ("a1", "a2"):
        body = {"v": 1, "op": "ask", "phone": "p1", "nonce": n, "kid": box["kid"], "exp": exp,
                "ct": _seal_ask(box["pc_ecdh"], "p1", n, exp, "질문 " + n)}
        server["ops"] = [{"id": "o" + n, "phone_id": "p1", **fp.op("p1", body)}]
        phone.sync()
        if n == "a1":
            def locked(text):
                raise phone.AskLater()
            assert phone.run_asks(locked) == 0 and phone.pending()      # 잠겼다 — 실행하지 않고 그대로 기다린다
            phone._ledger().execute("UPDATE phone_asks SET state='running' WHERE nonce='a1'")   # 실행 중에 앱이 꺼졌다
            monkeypatch.setattr(phone, "_recovered", False)
    sent = []
    phone.run_asks(lambda t: sent.append(t) or "ok")
    states = {r["nonce"]: r["state"] for r in phone._ledger().execute("SELECT nonce, state FROM phone_asks")}
    assert sent == [] and states == {"a1": "unknown", "a2": "busy"}       # 공급자에 갔는지 모르는 질문은 다시 보내지 않는다


def test_turning_chat_off_drops_waiting_questions_and_the_conversation_from_the_box(server):
    import time as clock
    fp, pc_key = _paired(server)
    phone.set_chat("p1", True)
    phone.sync(history=lambda: [{"role": "user", "content": "비밀 아님"}])
    box = fp.open("p1", server["puts"][-1]["box"], pc_key)
    assert box["chat"] == [{"role": "user", "content": "비밀 아님"}]
    exp = int(clock.time()) + 300
    body = {"v": 1, "op": "ask", "phone": "p1", "nonce": "z1", "kid": box["kid"], "exp": exp,
            "ct": _seal_ask(box["pc_ecdh"], "p1", "z1", exp, "허용 끄기 전")}
    server["ops"] = [{"id": "oz", "phone_id": "p1", **fp.op("p1", body)}]
    phone.sync(history=lambda: [])
    phone.set_chat("p1", False)
    assert phone.run_asks(lambda t: 1 / 0) == 0
    phone.sync(history=lambda: [{"role": "user", "content": "비밀 아님"}])
    last = fp.open("p1", server["puts"][-1]["box"], pc_key)
    assert "chat" not in last and last["chat_ok"] is False and last["asks"]["z1"]["s"] == "refused"


def _queue(server, fp, box, nonce, text="질문"):
    import time as clock
    exp = int(clock.time()) + 300
    body = {"v": 1, "op": "ask", "phone": "p1", "nonce": nonce, "kid": box["kid"], "exp": exp,
            "ct": _seal_ask(box["pc_ecdh"], "p1", nonce, exp, text)}
    server["ops"] = [{"id": "o" + nonce, "phone_id": "p1", **fp.op("p1", body)}]
    phone.sync()


def test_a_lock_after_the_call_ends_as_unknown_and_a_reply_after_revoking_never_reaches_the_phone(server):
    """부른 뒤 잠기면 다시 보내지 않고 unknown. 실행 중에 허용을 끄면 그 답은 폰에 가지 않는다 (codex1 회신 2 #1·2)."""
    fp, pc_key = _paired(server)
    phone.set_chat("p1", True)
    phone.sync()
    box = fp.open("p1", server["puts"][-1]["box"], pc_key)
    calls = []

    def locked_after(text):
        calls.append(text)
        raise phone.AskUnknown()
    _queue(server, fp, box, "u1")
    phone.run_asks(locked_after)
    phone.run_asks(locked_after)
    assert calls == ["질문"] and not phone.pending()

    def revoked_meanwhile(text):
        phone.set_chat("p1", False)                   # 답을 쓰는 사이 PC 에서 허용을 껐다
        return "철회 뒤에 나온 답"
    _queue(server, fp, box, "u2")
    phone.run_asks(revoked_meanwhile)
    phone.sync(history=lambda: [{"role": "assistant", "content": "철회 뒤에 나온 답"}])
    last = fp.open("p1", server["puts"][-1]["box"], pc_key)
    assert last["asks"]["u1"] == {"s": "unknown"} and last["asks"]["u2"] == {"s": "done"}   # 상태만, 본문 없음
    assert "chat" not in last and last["chat_ok"] is False


def test_a_long_reply_is_cut_for_the_box_and_a_full_box_drops_chat_then_reply_bodies_but_still_carries_todos(server, monkeypatch):
    fp, pc_key = _paired(server)
    phone.set_chat("p1", True)
    phone.sync()
    box = fp.open("p1", server["puts"][-1]["box"], pc_key)
    _queue(server, fp, box, "l1")
    phone.run_asks(lambda t: "가" * 5000)
    long_talk = [{"role": "assistant", "content": "나" * 3000}] * 5
    phone.sync(history=lambda: long_talk)
    got = fp.open("p1", server["puts"][-1]["box"], pc_key)
    assert len(got["asks"]["l1"]["a"]) == phone.REPLY_SHOWN and len(got["chat"]) == 5
    todo.add("가나메디칼 명세서 확인")
    monkeypatch.setattr(phone, "BOX_MAX", 9000)        # 대화·답을 다 실을 수 없는 크기
    phone.sync(history=lambda: long_talk)
    tight = fp.open("p1", server["puts"][-1]["box"], pc_key)
    assert tight["chat"] == [] and tight["asks"]["l1"] == {"s": "done"} and tight["cards"][0]["title"] == "가나메디칼 명세서 확인"


def test_forgetting_the_chat_on_the_pc_drops_old_reply_bodies_from_every_later_box(server):
    """PC 에서 [대화 지우기] — 이후 묶음의 chat 과 asks 둘 다에서 지운 턴의 본문이 빠진다. 상태는 남는다 (codex1 회신 3 #1)."""
    fp, pc_key = _paired(server)
    phone.set_chat("p1", True)
    phone.sync()
    box = fp.open("p1", server["puts"][-1]["box"], pc_key)
    _queue(server, fp, box, "f1")
    phone.run_asks(lambda t: "지울 답")
    phone.sync(history=lambda: [{"role": "assistant", "content": "지울 답"}])
    assert fp.open("p1", server["puts"][-1]["box"], pc_key)["asks"]["f1"]["a"] == "지울 답"
    phone.forget()
    phone.sync(history=lambda: None)                  # 답 쓰는 중이라 이력을 못 읽어도 옛 사본을 싣지 않는다
    last = fp.open("p1", server["puts"][-1]["box"], pc_key)
    assert last["chat"] == [] and last["asks"]["f1"] == {"s": "done"}


def test_a_sync_that_read_first_never_publishes_its_old_history_after_a_newer_one(server):
    """감시기와 [허용] 바꾸기의 동기화가 겹쳐도 읽기부터 올리기까지 한 번에 하나 — 마지막 묶음이 최신이다 (회신 3 #2)."""
    import threading
    fp, pc_key = _paired(server)
    phone.set_chat("p1", True)
    entered, release = threading.Event(), threading.Event()

    def old():
        entered.set()
        release.wait(5)                               # 이력을 읽고 멈춘 사이
        return [{"role": "user", "content": "옛 이력"}]
    first = threading.Thread(target=phone.sync, kwargs={"history": old})
    first.start()
    entered.wait(5)
    second = threading.Thread(target=phone.sync, kwargs={"history": lambda: [{"role": "user", "content": "새 이력"}]})
    second.start()
    second.join(1)                                    # 잠금이 없으면 이 사이 새 이력이 먼저 올라간다
    release.set()
    first.join(5)
    second.join(5)
    last = fp.open("p1", server["puts"][-1]["box"], pc_key)
    assert last["chat"] == [{"role": "user", "content": "새 이력"}]


def test_a_reply_that_lands_after_the_chat_was_forgotten_keeps_only_its_state(server):
    """모델 답이 왔고 턴 잠금이 풀린 뒤, 원장에 쓰기 전에 지웠다 — 그 답은 본문 없이 상태만 (codex1 회신 4 #1)."""
    fp, pc_key = _paired(server)
    phone.set_chat("p1", True)
    phone.sync()
    box = fp.open("p1", server["puts"][-1]["box"], pc_key)
    _queue(server, fp, box, "g1")

    def answered_then_forgotten(text):
        phone.forget()                                 # 실행기가 답을 쓰기 직전에 [대화 지우기]
        return "지운 뒤에 쓰일 뻔한 답"
    phone.run_asks(answered_then_forgotten)
    phone.sync(history=lambda: [])
    assert fp.open("p1", server["puts"][-1]["box"], pc_key)["asks"]["g1"] == {"s": "done"}


def test_a_forget_that_failed_on_the_ledger_blocks_publishing_until_it_is_redone(server, monkeypatch):
    """원장 갱신이 실패해도 옛 답을 다시 올리지 않는다 — 동기화가 먼저 지우기를 다시 하고, 실패하면 올리지 않는다 (회신 4 #2)."""
    fp, pc_key = _paired(server)
    phone.set_chat("p1", True)
    phone.sync()
    box = fp.open("p1", server["puts"][-1]["box"], pc_key)
    _queue(server, fp, box, "h1")
    phone.run_asks(lambda t: "옛 답")
    phone.sync(history=lambda: [])
    real = phone._ledger

    class Broken:
        def __init__(self, con):
            self.con = con

        def execute(self, sql, *a):
            if "reply=NULL" in sql:
                raise RuntimeError("database is locked")
            return self.con.execute(sql, *a)

        def __getattr__(self, name):
            return getattr(self.con, name)
    monkeypatch.setattr(phone, "_ledger", lambda: Broken(real()))
    with pytest.raises(RuntimeError):
        phone.forget()
    puts = len(server["puts"])
    with pytest.raises(RuntimeError):
        phone.sync(history=lambda: [])
    assert len(server["puts"]) == puts                 # 못 지웠으면 올리지 않는다
    monkeypatch.setattr(phone, "_ledger", real)
    phone.sync(history=lambda: [])
    assert fp.open("p1", server["puts"][-1]["box"], pc_key)["asks"]["h1"] == {"s": "done"}
