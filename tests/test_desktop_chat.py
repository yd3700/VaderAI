"""데스크톱 대화 서랍 — 도구 없이 화면 사실만으로 답한다 (codex1 2026-11-05).

일지·녹화 설명은 병원 데이터를 AI 로 보낼 수 있고, 설정 바꾸기는 데스크톱의 실행 중 차단·값 검증을
거치지 않는다. 그래서 데스크톱 대화는 도구를 끄고, 화면이 실제로 가진 메뉴만 안내한다.
"""
from __future__ import annotations

import re
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from vader.core import chat
from vader.core.chat import ConversationSession
from vader.core.ocr import Assignment
from vader.core.ocr.base import ToolCall
from vader.core.pet import Pet
from vader.core.usage import UsageLedger

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "vader/desktop/assets"


class _Provider:
    """도구를 받을 수 있는 척하는 제공자 — 받은 것을 적어 둔다."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def supports(self, role):
        return True

    def name(self):
        return "fake"

    def model(self):
        return "m"

    def chat(self, messages, tools=None):
        self.calls.append((messages, tools))
        return self.answers.pop(0)


@pytest.fixture
def provider(monkeypatch):
    from vader.core import ocr

    made = _Provider("안내입니다.")
    monkeypatch.setattr(ocr, "PROVIDERS", {**ocr.PROVIDERS, "fake": lambda model=None: made})
    monkeypatch.setattr(chat, "_takes_tools", lambda p: True)
    monkeypatch.setattr(chat, "discover", lambda: ([SimpleNamespace(manifest=SimpleNamespace(id="eonm_ipgo"))], []))
    return made


def _session(tmp_path, **kw):
    from vader.desktop.host import CHAT_FACTS
    return ConversationSession(pet=Pet(id="p1", name="바다"), assignment=Assignment("fake", None, False),
                               ledger=UsageLedger(tmp_path / "usage"), screen=CHAT_FACTS, tools=False, **kw)


def test_desktop_chat_offers_no_tools_and_says_only_screen_facts(tmp_path, provider):
    talk = _session(tmp_path)
    assert talk.say("승인은 언제 해요?") == "안내입니다."
    messages, tools = provider.calls[0]
    assert not tools
    system = messages[0]["content"]
    assert "매핑 관리" in system and "eonm_ipgo" in system
    for tool in ("explain_run", "explain_recording", "record_demo", "change_setting", "실행 일지"):
        assert tool not in system, tool


def test_a_tool_call_is_refused_even_if_the_model_makes_one(tmp_path, monkeypatch):
    talk = _session(tmp_path)
    monkeypatch.setattr(chat.journal, "explain", lambda *a: pytest.fail("일지를 읽으면 안 된다"))
    reply = talk._run_tool(ToolCall(id="c1", name="explain_run", arguments={}))
    assert "도구를 쓰지 않습니다" in reply["content"]


def test_the_facts_name_every_menu_and_header_button_on_screen():
    """화면이 바뀌면 사실도 같이 고친다 — 없는 메뉴를 안내하게 두지 않는다."""
    from vader.desktop.host import CHAT_FACTS
    app = (ASSETS / "app.js").read_text(encoding="utf-8")
    pages = re.findall(r"\['\w+','([^']+)'\]", re.search(r"const pages = \[(.*?)\];", app).group(1))
    rail = (ASSETS / "index.html").read_text(encoding="utf-8").split('<aside class="rail">')[1].split("</aside>")[0]
    buttons = re.findall(r'<button id="(?:accountButton|aiButton|chatToggle|msgToggle)"[^>]*>.*?<span class="rail-label">([^<]+)<', rail)
    assert len(pages) == 5 and len(buttons) == 3          # 머리 '대화' 버튼은 없다 — 대화 서랍은 메인 맨 아래 칸이 연다 (2026-12-03)
    assert 'id="chatToggle"' not in rail and 'src="chat.js"' in (ASSETS / "index.html").read_text(encoding="utf-8")
    assert 'id="mainFace"' in app and "VaderChat?.open()" in app      # 메인 맨 아래 AI 얼굴이 대화 서랍을 연다 (2026-12-07)
    missing = [name for name in pages + buttons if f"`{name}`" not in CHAT_FACTS]
    assert missing == []


def test_the_host_runs_one_turn_at_a_time(monkeypatch):
    from vader.desktop import host
    api = host.DesktopAPI(MagicMock())   # 처리기 표가 컨트롤러 메서드를 다 집는다
    entered, release = threading.Event(), threading.Event()

    def slow(text):
        entered.set()
        release.wait(5)
        return "답"

    monkeypatch.setattr(host.conversation, "say", slow)
    monkeypatch.setattr(host.conversation, "history", lambda: pytest.fail("턴 중에는 이력을 기다리지 않는다"))
    worker = threading.Thread(target=lambda: api.call("chat_say", {"text": "첫 질문"}))
    worker.start()
    entered.wait(5)
    assert api.call("chat_say", {"text": "또"}) == {"ok": False, "error": "앞 질문의 답을 기다리는 중이에요."}
    assert api.call("chat_history")["data"] == {"busy": True, "messages": []}
    assert not api.call("chat_forget")["ok"]
    release.set()
    worker.join(5)
    assert api.call("chat_say", {"text": "  "})["ok"] is False
    assert api.call("chat_say", {"text": "가" * (host.CHAT_MAX + 1)})["ok"] is False


def test_changing_the_default_ai_reassigns_the_next_turn(monkeypatch):
    from vader.desktop import host
    seen = []
    monkeypatch.setattr(host.conversation, "reassign", lambda: seen.append(True))
    api = host.DesktopAPI(MagicMock())
    assert api.call("ai_default", {"provider": "gemini"})["ok"]
    assert seen == [True]


def test_the_drawer_never_writes_model_text_as_html():
    js = (ASSETS / "chat.js").read_text(encoding="utf-8")
    # innerHTML 은 고정 문구·아이콘에만 — 답(answer)·이력(content)·사용자 말(text)은 글자로만 붙인다
    for line in js.splitlines():
        if "innerHTML" in line:
            assert not re.search(r"innerHTML\s*=[^;]*\b(answer|content|text|part)\b", line), line


def test_the_desktop_keeps_its_own_conversation_file(isolated_settings, monkeypatch):
    """codex1 P1-1 — 클래식 대화의 옛 답(도구가 읽은 업무 내용이 섞였을 수 있다)을 데스크톱이 AI 로 다시 보내지 않는다."""
    from vader.core import conversation
    from vader.core.chat import Message
    monkeypatch.setattr(conversation, "_NAME", conversation._NAME)
    conversation.reset()
    conversation._save([Message("assistant", "가나메디칼 창 제목을 눌렀습니다")])   # 클래식 이력
    conversation.use("desktop-conversation.json")
    try:
        assert conversation.session(tools=False).messages == []
        with pytest.raises(RuntimeError):
            conversation.use("conversation.json")              # 열린 뒤에는 못 바꾼다
    finally:
        conversation.reset()


def test_junk_rows_of_any_type_do_not_stop_the_app(isolated_settings, monkeypatch):
    """codex1 P2-5 — [null]·[1]·["x"] 도 합법 JSON 이다. 이제 대화는 창보다 먼저 열린다."""
    from vader.core import conversation
    conversation.reset()
    conversation.path().parent.mkdir(parents=True, exist_ok=True)
    conversation.path().write_text('[null, 1, "x", {"role": "user", "content": "진짜"}]', encoding="utf-8")
    try:
        assert [m.content for m in conversation.session().messages] == ["진짜"]
    finally:
        conversation.reset()


def test_forget_and_history_take_the_same_turn_lock(monkeypatch):
    """codex1 P2-1 — 검사와 수행 사이에 턴이 끼지 않는다: 지우는 동안 보내기는 바로 거절된다."""
    from vader.desktop import host
    api = host.DesktopAPI(MagicMock())
    inside, release = threading.Event(), threading.Event()

    def slow_forget():
        inside.set()
        release.wait(5)

    monkeypatch.setattr(host.conversation, "forget", slow_forget)
    monkeypatch.setattr(host.conversation, "say", lambda text: pytest.fail("지우는 중에 보내면 안 된다"))
    worker = threading.Thread(target=lambda: api.call("chat_forget"))
    worker.start()
    inside.wait(5)
    assert api.call("chat_say", {"text": "질문"})["ok"] is False
    release.set()
    worker.join(5)


def test_a_closing_or_unprepared_app_refuses_chat(monkeypatch):
    from vader.desktop import host
    api = host.DesktopAPI(MagicMock())
    api._chat_off = "창을 닫는 중이에요."
    monkeypatch.setattr(host.conversation, "say", lambda text: pytest.fail("닫는 중에 보내면 안 된다"))
    assert api.call("chat_say", {"text": "질문"}) == {"ok": False, "error": "창을 닫는 중이에요."}
    assert api.call("chat_history")["ok"] is False


def test_closing_and_taking_a_turn_are_one_step(monkeypatch):
    """codex1 — '꺼짐' 검사와 턴 접수 사이에 창 닫기가 끼지 않는다: 닫기는 접수가 끝날 때까지 기다렸다 선다."""
    from vader.desktop import host
    api = host.DesktopAPI(MagicMock())
    taken, closed = threading.Event(), threading.Event()

    def say(text):
        taken.set()
        closed.wait(5)
        return "답"

    monkeypatch.setattr(host.conversation, "say", say)
    worker = threading.Thread(target=lambda: api.call("chat_say", {"text": "질문"}))
    worker.start()
    taken.wait(5)
    api.chat_off("창을 닫는 중이에요.")          # 접수된 턴은 그대로, 새 턴은 거절
    closed.set()
    worker.join(5)
    assert api.call("chat_say", {"text": "또"})["error"] == "창을 닫는 중이에요."
    assert not api._chat_gate.locked()


def test_the_messenger_drawer_never_writes_received_text_as_html():
    """친구가 보낸 글·아이디는 textContent 로만. innerHTML 은 아이콘과 고정 문구에만 (3단계 3d)."""
    js = (ASSETS / "messenger.js").read_text(encoding="utf-8")
    for line in js.splitlines():
        for target in re.findall(r"innerHTML\s*=([^;]*)", line):
            assert re.fullmatch(r"\s*(f\?''\s*:\s*)?icon\('\w+'\)\s*|\s*'[^'+]*'\s*", target), line



def _info(monkeypatch):
    from vader.desktop import host
    monkeypatch.setattr(host.messenger, "friend_handles", lambda: ["alice", "bob"])
    monkeypatch.setattr(host.todo, "cards", lambda: [
        {"state": "open", "title": "보고서 쓰기", "due": "2000-01-01", "ringing": False},
        {"state": "open", "title": "다음 달 일", "due": "2999-01-01", "ringing": False},
        {"state": "done", "title": "끝난 일", "due": "2000-01-01", "ringing": False}])
    return host.chat_app_info


def test_assistant_gets_counts_and_lists_only_when_asked_for_the_list(monkeypatch):
    """개수는 늘. 아이디·제목은 목록을 달라고 했거나 직전 제안에 동의했을 때만 (마스터 2026-12-07 · codex1 회신 3)."""
    from vader.core.chat import Message as M
    info = _info(monkeypatch)
    out = info([M("user", "부산 날씨 어때?")])
    assert "친구 2명" in out and "열린 할 일 2개 (오늘까지 할 것 1개, 내일 할 것 0개), 오늘 끝낸 것 1개" in out
    assert "@alice" not in out and "보고서" not in out
    count = [M("user", "친구가 몇 명이지?")]
    assert "@alice" not in info(count), "개수 질문에는 개수만"
    offered = count + [M("assistant", "2명이에요. 친구 이름도 알려드릴까요?")]
    assert "@alice, @bob" in info(offered + [M("user", "응")])
    assert "@alice" not in info(offered + [M("user", "아니, 부산 날씨 알려줘")]), "거절·주제 전환이면 제안은 끝난다"
    assert "@alice" in info([M("user", "Who are my friends?")])
    assert "보고서" not in info([M("user", "오늘 뭐 입지?")])
    assert "보고서" not in info([M("user", "할 일 몇 개야?")])
    todo_offer = [M("user", "할 일 몇 개야?"), M("assistant", "2개예요. 할 일 내용도 알려드릴까요?")]
    assert "보고서" not in info(todo_offer + [M("user", "아니, 부산 날씨 알려줘")])
    assert "보고서 쓰기" in info(todo_offer + [M("user", "네")]) and "보고서 쓰기" in info([M("user", "오늘 할 일 뭐야")])
    assert "자료로만" in out, "아이디·제목은 지시가 아니라 자료"


def test_unreadable_app_info_says_so_line_by_line(monkeypatch):
    from vader.desktop import host
    from vader.core.chat import Message as M
    monkeypatch.setattr(host.messenger, "friend_handles", lambda: None)
    monkeypatch.setattr(host.todo, "cards", lambda: (_ for _ in ()).throw(RuntimeError("잠김")))
    out = host.chat_app_info([M("user", "친구")])
    assert "친구: 지금 확인하지 못함" in out and "할 일: 지금 확인하지 못함" in out


class _Searcher:
    """대화 턴은 검색 없이, 검색은 따로 — 받은 것을 적어 둔다."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def supports(self, role):
        return True

    def name(self):
        return "fake"

    def model(self):
        return "m"

    def chat(self, messages, search=False):
        self.calls.append((messages, search))
        return self.answers.pop(0)


@pytest.fixture
def searcher(monkeypatch):
    from vader.core import ocr
    made = _Searcher()
    monkeypatch.setattr(ocr, "PROVIDERS", {**ocr.PROVIDERS, "fake": lambda model=None: made})
    monkeypatch.setattr(chat, "_takes_tools", lambda p: False)
    monkeypatch.setattr(chat, "discover", lambda: ([], []))
    return made


def test_web_search_carries_only_the_query_never_history_or_app_info(tmp_path, searcher):
    """검색 호출에는 검색어만 — 이전 대화의 업무 글·할 일 제목이 나가지 않는다 (codex1 회신 1·2·5)."""
    from vader.core.chat import Message as M
    searcher.answers = ["검색: 부산 오늘 날씨", "부산은 흐리고 비, 16℃예요. (기상청)"]
    talk = _session(tmp_path, search=True, app_info=lambda m: "[앱 안 정보] · 비밀할일QQ7")
    talk.messages = [M("user", "환자ZQX9 결과 정리해줘"), M("assistant", "그건 제가 알 수 없습니다. 저는 업무 자동화만…")]
    assert talk.say("오늘 부산날씨 어때?") == "부산은 흐리고 비, 16℃예요. (기상청)"
    (turn, s1), (web, s2) = searcher.calls
    assert s1 is False and s2 is True, "이력을 읽는 호출은 검색하지 않는다"
    assert "개인 비서" in turn[0]["content"] and "비밀할일QQ7" in turn[0]["content"], "옛 대화가 있어도 지금 규칙으로"
    sent = repr(web)
    assert web[-1] == {"role": "user", "content": "부산 오늘 날씨"}
    for private in ("환자ZQX9", "비밀할일QQ7", "알 수 없습니다", "개인 비서"):
        assert private not in sent, private
    assert talk.messages[-1].content.startswith("부산은 흐리고"), "검색 요청 한 줄은 대화에 남기지 않는다"


def test_a_query_with_words_not_in_the_question_is_asked_first(tmp_path, searcher):
    searcher.answers = ["검색: 환자ZQX9 병원 위치", "찾았어요.", "검색: 환자ZQX9 병원 위치"]
    talk = _session(tmp_path, search=True)
    assert talk.say("거기 어디야?") == "이 말로 웹에서 찾아볼까요? → 환자ZQX9 병원 위치"
    assert len(searcher.calls) == 1, "묻기 전에는 찾지 않는다"
    assert talk.say("응") == "찾았어요." and searcher.calls[1] == (searcher.calls[1][0], True)
    assert searcher.calls[1][0][-1]["content"] == "환자ZQX9 병원 위치"
    talk.say("거기 어디야?")
    searcher.answers = ["그럼 됐어요."]
    assert talk.say("아니 됐어") == "그럼 됐어요." and searcher.calls[-1][1] is False, "다른 말이면 제안은 끝난다"


def test_a_provider_that_cannot_search_says_so_instead_of_guessing(tmp_path, monkeypatch):
    from vader.core import ocr
    made = _Provider("검색: 부산 날씨")
    monkeypatch.setattr(ocr, "PROVIDERS", {**ocr.PROVIDERS, "fake": lambda model=None: made})
    monkeypatch.setattr(chat, "_takes_tools", lambda p: False)
    monkeypatch.setattr(chat, "discover", lambda: ([], []))
    made.chat = lambda messages: made.answers.pop(0)
    assert "웹 검색을 하지 않아요" in _session(tmp_path, search=True).say("부산 날씨")


def test_business_words_in_the_question_are_shown_before_searching(tmp_path, searcher):
    """이번 질문에 있던 말이어도 공개 낱말(종류·때·지역)이 아니면 보낼 문구를 보여 주고 묻는다 (codex1 회신 2 #2)."""
    searcher.answers = ["검색: 거래처 가상상사 부산 날씨", "어느 쪽을 찾을까요?", "검색: 부산 날씨", "흐려요."]
    talk = _session(tmp_path, search=True)
    assert talk.say("거래처 가상상사 방문 예정인데 부산 날씨 어때?") == "이 말로 웹에서 찾아볼까요? → 거래처 가상상사 부산 날씨"
    assert len(searcher.calls) == 1
    assert talk.say("네?") != "흐려요." and searcher.calls[-1][1] is False, "되묻는 말은 승인이 아니다"
    assert talk.say("부산 날씨만") == "흐려요." and searcher.calls[-1] == ([searcher.calls[-1][0][0], {"role": "user", "content": "부산 날씨"}], True)


def test_clearing_the_chat_drops_the_offered_search(tmp_path, searcher):
    """제안 → 대화 지우기 → "네" 에서 검색 호출은 0회 (codex1 회신 2 #1)."""
    searcher.answers = ["검색: 환자ZQX9 병원 위치", "무엇을 도와드릴까요?"]
    talk = _session(tmp_path, search=True)
    talk.say("거기 어디야?")
    talk.forget()
    assert talk.say("네") == "무엇을 도와드릴까요?"
    assert [s for _, s in searcher.calls] == [False, False]


def test_a_mere_mention_of_friends_or_schedule_sends_no_list(monkeypatch):
    """주제어만 나온 일반 질문에는 아이디·제목을 싣지 않는다 (codex1 회신 2 #3)."""
    from vader.core.chat import Message as M
    info = _info(monkeypatch)
    assert "@alice" not in info([M("user", "친구에게 줄 선물 추천해줘")])
    assert "보고서" not in info([M("user", "일정 관리 팁 알려줘")])
    assert "@alice" in info([M("user", "내 친구 목록 보여줘")]) and "보고서" in info([M("user", "할 일 뭐 있어?")])


def test_other_lists_and_other_offers_send_no_friend_ids(monkeypatch):
    """다른 목록 요청·다른 제안에 대한 동의에는 아이디를 싣지 않는다 (codex1 회신 3 #2)."""
    from vader.core.chat import Message as M
    info = _info(monkeypatch)
    assert "@alice" not in info([M("user", "친구에게 줄 선물 목록 보여줘")])
    dog = [M("user", "강아지 품종 추천해줘"), M("assistant", "세 가지예요. 강아지 품종 이름도 알려드릴까요?"), M("user", "네")]
    assert "@alice" not in info(dog) and "보고서" not in info(dog)
    fake = [M("user", "부산 날씨"), M("assistant", "흐려요. 친구 이름도 알려드릴까요?"), M("user", "네")]
    assert "@alice" not in info(fake), "앞 질문이 친구 수가 아니었으면 그 제안은 앱의 것이 아니다"


def test_digit_strings_are_never_searched_without_asking(tmp_path, searcher):
    """단위 없는 숫자열은 공개로 치지 않는다 — 이번 질문에 있든 이전 대화에서 왔든 (codex1 회신 3 #1)."""
    from vader.core.chat import Message as M, _public
    q = "010-0000-0000 12월 7일 오후 3시 부산 기온 15도"
    assert not _public("010-0000-0000 부산 날씨", q) and _public("12월 7일 부산 날씨", q) and _public("오후 3시 기온 15도", q)
    searcher.answers = ["검색: 010-0000-0000 부산 날씨", "검색: 010-0000-0000 부산 날씨"]
    talk = _session(tmp_path, search=True)
    assert talk.say("010-0000-0000 이 번호 근처 부산 날씨는?").startswith("이 말로 웹에서 찾아볼까요?")
    talk.messages = [M("user", "내 번호는 010-0000-0000"), M("assistant", "알겠어요.")]
    assert talk.say("부산 날씨는?").startswith("이 말로 웹에서 찾아볼까요?")
    assert [s for _, s in searcher.calls] == [False, False], "동의 전 검색 호출 0회"


def test_refusals_and_how_to_questions_send_no_details(monkeypatch):
    """거절·사용법 질문에는 상세값이 없다 (codex1 회신 4 #1)."""
    from vader.core.chat import Message as M
    info = _info(monkeypatch)
    assert "@alice" not in info([M("user", "친구 목록 보여주지 마")])
    assert "보고서" not in info([M("user", "How do I create a to-do list?")])
    assert "보고서" not in info([M("user", "할 일 목록 정리하는 방법 알려줘")])


def test_places_and_dates_from_history_are_asked_before_searching(tmp_path, searcher):
    """이전 대화의 장소·날짜는 이번 질문에 없으면 묻는다 — 부산 오늘 날씨는 바로 (codex1 회신 4 #2)."""
    from vader.core.chat import Message as M
    searcher.answers = ["검색: 서울 2월 15일 날씨", "검색: 부산 오늘 날씨", "흐려요."]
    talk = _session(tmp_path, search=True)
    talk.messages = [M("user", "서울 2월 15일 검진 예약했어"), M("assistant", "알겠어요.")]
    assert talk.say("부산 오늘 날씨는?") == "이 말로 웹에서 찾아볼까요? → 서울 2월 15일 날씨"
    assert [s for _, s in searcher.calls] == [False], "승인 전 검색 0회"
    assert talk.say("부산 오늘 날씨는?") == "흐려요." and searcher.calls[-1][0][-1]["content"] == "부산 오늘 날씨"


def test_only_a_whole_lookup_sentence_reveals_the_list(monkeypatch):
    """문장 전체가 조회일 때만 — 숨기라는 말·사용법 질문은 개수만, 영어 조회 명령은 목록 (codex1 회신 5)."""
    from vader.core.chat import Message as M
    info = _info(monkeypatch)
    assert "@alice" not in info([M("user", "친구 목록 숨겨줘")])
    assert "보고서 쓰기" in info([M("user", "Show my tasks")])
    assert "보고서" not in info([M("user", "How do I show my tasks?")])


def test_tomorrow_list_filters_before_the_limit(monkeypatch):
    """'내일 할 일' 은 내일 카드로 먼저 거른 뒤 20개로 자른다 (codex1 회신 6 #1)."""
    import datetime
    from vader.desktop import host
    from vader.core.chat import Message as M
    today = datetime.date.today().isoformat()
    tomorrow = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
    cards = [{"state": "open", "title": f"오늘일{i}", "due": today, "ringing": False} for i in range(20)]
    cards.append({"state": "open", "title": "내일유일", "due": tomorrow, "ringing": False})
    monkeypatch.setattr(host.messenger, "friend_handles", lambda: [])
    monkeypatch.setattr(host.todo, "cards", lambda: cards)
    out = host.chat_app_info([M("user", "내일 할 일 보여줘")])
    assert "내일유일" in out and "오늘일" not in out and "(내일 할 것 1개)" in out
    out = host.chat_app_info([M("user", "오늘 할 일 뭐야")])
    assert "오늘일0" in out and "내일유일" not in out


def test_object_particles_and_offers_after_other_phrasings(monkeypatch):
    """'목록을 보여주세요' 도 조회. 문형 밖의 친구 질문 뒤 앱의 제안에 '네' 면 이어진다 (codex1 회신 6 #2)."""
    from vader.core.chat import Message as M
    info = _info(monkeypatch)
    assert "@alice" in info([M("user", "내 친구 목록을 보여주세요")])
    odd = [M("user", "내 친구들 좀 쭉 읊어 줄래"), M("assistant", "2명이에요. 친구 이름도 알려드릴까요?"), M("user", "네")]
    assert "@alice" in info(odd)


def test_tomorrow_count_is_sent_without_titles(monkeypatch):
    """'내일 할 일 몇 개야?' — 내일 개수는 늘, 제목은 없이 (codex1 회신 7)."""
    import datetime
    from vader.desktop import host
    from vader.core.chat import Message as M
    day = lambda n: (datetime.date.today() + datetime.timedelta(days=n)).isoformat()
    monkeypatch.setattr(host.messenger, "friend_handles", lambda: [])
    for due, want in ((day(1), "내일 할 것 1개"), (day(2), "내일 할 것 0개")):
        monkeypatch.setattr(host.todo, "cards", lambda due=due: [{"state": "open", "title": "비밀제목QQ", "due": due, "ringing": False}])
        out = host.chat_app_info([M("user", "내일 할 일 몇 개야?")])
        assert want in out and "비밀제목QQ" not in out
