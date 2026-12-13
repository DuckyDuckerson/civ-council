"""Everything you read in the game window speaks the game's language: leaders, advisor, news and events."""
import json
import re
import time
from types import SimpleNamespace

from civ_council import game_window as gw
from civ_council.advisor import Advisor
from civ_council.cli import build, make_parser
from civ_council.translate import Translator
from tests.test_game_window import LuaGame, payload


class Echo:
    """A model that translates numbered lines by a table, skips some (as models do), or answers badly."""
    name = "claude-code:haiku"

    def __init__(self, table=None, reply=None, skip=()):
        self.table, self.reply, self.skip, self.calls = table or {}, reply, set(skip), 0

    def complete(self, system, messages, max_tokens=1200):
        self.calls += 1
        if self.reply is not None:
            return self.reply
        out = {}
        for m in re.finditer(r"^(\d+)\. (.+)$", messages[0]["content"], re.M):
            line = json.loads(m.group(2))
            if line not in self.skip:
                out[m.group(1)] = self.table.get(line, line)
        return "```json\n" + json.dumps(out, ensure_ascii=False) + "\n```"   # fenced, as Haiku answers


def wait(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end and not cond():
        time.sleep(0.02)
    return cond()


def quiet(model, **kw):
    return Translator(model, "ru", log=None, **kw)


def test_the_translator_translates_once():
    model = Echo({"Gandhi of India founded the city of Delhi.": "Ганди (Индия) основал город Дели."})
    tr = quiet(model)
    tr.want(["Gandhi of India founded the city of Delhi."])
    assert wait(lambda: tr.get("Gandhi of India founded the city of Delhi.") == "Ганди (Индия) основал город Дели.")
    tr.want(["Gandhi of India founded the city of Delhi."])   # known: not asked again
    assert model.calls == 1


def test_whatever_comes_back_is_kept_and_a_missing_line_asked_again():
    assert quiet(Echo(reply="not json")).translate(["War and peace"]) == [None]
    assert quiet(Echo({"War": "Война"}, skip={"Peace"})).translate(["War", "Peace"]) == ["Война", None]
    model = Echo({"War": "Война", "Peace": "Мир"}, skip={"Peace"})
    tr = quiet(model)
    tr.want(["War", "Peace"])
    assert wait(lambda: tr.get("War") == "Война" and tr.get("Peace") == "Peace")   # given up on after 2 tries
    assert model.calls == 2


def test_a_line_dropped_once_comes_on_the_second_try():
    model = Echo({"War": "Война", "Peace": "Мир"}, skip={"Peace"})
    real = model.complete

    def complete(system, messages, max_tokens=1200):
        if model.calls == 1:
            model.skip = set()   # the second ask answers in full
        return real(system, messages, max_tokens)

    model.complete = complete
    tr = quiet(model)
    tr.want(["War", "Peace"])
    assert wait(lambda: tr.get("Peace") == "Мир")


def test_what_gets_translated():
    assert gw.translatable_lines({"kind": "message", "text": "hello there"}) is None   # the models' own words
    assert gw.translatable_lines({"kind": "event", "text": "Ганди основал Дели"}) is None   # nothing English
    assert gw.translatable_lines({"kind": "news", "text": "Cities\n• Gandhi founded Delhi\n! Мы"}) == [
        ("", "Cities"), ("• ", "Gandhi founded Delhi"), ("! ", "Мы")]


def test_lines_go_out_in_the_games_language_at_once():
    """No model translates anything: Civ Council's own lines come from the phrase table as they go out; a line
    it doesn't know goes out as written and is logged once, for a template to be added."""
    from civ_council.web import Server
    srv = Server(build(make_parser().parse_args([])))
    srv.c.language = "ru"
    game = LuaGame()
    win = gw.GameWindow(srv, game)
    win.step(now=100)
    srv.c._record("world", "event", "Gandhi of India and Peter of Russia made peace.", None)
    srv.c._record("world", "event", "Something no template knows happened.", None)
    win.step(now=103)
    game.ex('Controls.OpenButton.callbacks[1](); SelectChannel("world")')
    texts = game.rows("ItemInstance", "Text")
    assert "[COLOR_Grey]Something no template knows happened.[ENDCOLOR]" in texts
    assert "[COLOR_Grey]Gandhi (India) и Peter (Russia) заключили мир.[ENDCOLOR]" in texts   # the names: the game's
    assert win.unknown == {"Something no template knows happened."}


def test_a_leaders_orders_in_the_games_language():
    """Minds: a leader's orders and what came of them, with the game's own names for its codes."""
    from civ_council import words
    names = {"TECH_MILITARY_TACTICS": "Военная тактика", "CIVIC_GUILDS": "Гильдии", "UNIT_ARCHER": "Лучник"}
    said, unknown = words.localize_orders(
        "Пётр's orders: research: researching TECH_MILITARY_TACTICS; civic: studying CIVIC_GUILDS; "
        "expansion: settlers allowed; ban_units: banned UNIT_ARCHER; settle: site saved; a settler is being built "
        "in Москва, 3 turns to go (sent on turn 150); city focus: Москва focuses on production; "
        "attack: 2 units ordered to attack Рим, rallying at Киев", "ru", names)
    assert said == ("Приказы:\n• Исследование: Военная тактика\n• Социальный институт: Гильдии\n"
                    "• Поселенцы: строить можно\n• Запрет юнитов: Лучник\n"
                    "• Новый город: место выбрано; поселенца строят в городе Москва, ещё 3 хода (с 150-го хода)\n"
                    "• Фокус города: Москва, производство\n• Наступление: 2 юнита идут на Рим, сбор у города Киев")
    assert unknown == []
    said, unknown = words.localize_orders("Пётр's orders: overrule: something new", "ru", names)
    assert said == "Приказы:\n• Отмена решения ИИ Civ: something new" and unknown == ["something new"]
    assert words.localize_orders("Пётр's orders: research: researching TECH_X", "en") == (None, [])
    assert words.localize_orders("Standing orders: research", "ru") == (None, [])


def test_the_window_shows_orders_with_the_games_names():
    from civ_council.web import Server
    srv = Server(build(make_parser().parse_args([])))
    srv.c.language = "ru"
    srv.c.spy = True   # Minds shows with Spy on
    srv.c.game.type_names = lambda: {"TECH_POTTERY": "Гончарное дело"}
    them = next(iter(srv.c.agents))
    game = LuaGame()
    win = gw.GameWindow(srv, game)
    win.step(now=100)
    srv.c._record("minds", "orders", "Gandhi's orders: research: researching TECH_POTTERY", None, sender=them)
    win.step(now=103)
    game.ex('Controls.OpenButton.callbacks[1](); SelectChannel("minds")')
    assert any("Исследование: Гончарное дело" in t for t in game.rows("ItemInstance", "Text"))


def test_leaders_write_in_the_games_language():
    council = build(make_parser().parse_args(["--language", "ru"]))
    agent = next(iter(council.agents.values()))
    assert "Write every message you send" not in agent.system_prompt()   # not told yet: English
    council._decide_all(list(council.agents), "turn")
    assert agent.language == "ru"
    assert "in Russian, in your own voice" in agent.system_prompt()
    english = build(make_parser().parse_args([]))
    english._decide_all(list(english.agents), "turn")
    assert "Write every message you send" not in next(iter(english.agents.values())).system_prompt()


def test_codes_in_the_advisors_words_become_the_games_names():
    advisor = Advisor(SimpleNamespace(name="test"))
    advisor.names = {"CIVIC_FOREIGN_TRADE": "Внешняя торговля", "TECH_POTTERY": "Гончарное дело"}
    assert advisor.plain("Изучай CIVIC_FOREIGN_TRADE, потом TECH_POTTERY и TECH_UNKNOWN.") == \
        "Изучай Внешняя торговля, потом Гончарное дело и TECH_UNKNOWN."



def test_a_leaders_answer_is_used_as_it_came():
    """No model translates and nobody is asked again: the leaders write in the game's language by the rule; an
    answer that came out in English anyway is used as it is, in one call."""
    from civ_council.agent import LeaderAgent
    from civ_council.llm import ScriptedClient
    from civ_council.personas import PERSONAS
    english = json.dumps({"thoughts": "Hojo is calling me out, he's got it backwards.",
                          "messages": [{"to": 0, "text": "hojo, wait: you founded Tokyo next to my city."}]})
    asked = []
    c = build(make_parser().parse_args([]))
    agent = LeaderAgent(1, PERSONAS["gilgamesh"], ScriptedClient(lambda s, m: asked.append(1) or english))
    agent.language = "ru"
    assert agent.decide(c.game, "reply", []).messages[0]["text"].startswith("hojo, wait")
    assert len(asked) == 1


def test_turn_numbers_stay_out_of_what_leaders_say():
    """"мы сняли его с повестки ещё на T147" breaks the game's world: the leaders are told to say when as a ruler
    would (the rule only: asking again for such a message cost too much time; their thoughts keep the numbers)."""
    from civ_council.agent import LeaderAgent, NO_TURN_TALK
    from civ_council.llm import ScriptedClient
    from civ_council.personas import PERSONAS
    numbers = json.dumps({"thoughts": "T163: Ходзё путает.", "messages": [
        {"to": 0, "text": "герр ходзе, какой пакт? мы его сняли с повестки ещё на T147."}]})
    asked = []

    def reply(system, messages):
        asked.append((system, messages[-1]["content"]))
        return numbers

    c = build(make_parser().parse_args([]))
    agent = LeaderAgent(1, PERSONAS["gilgamesh"], ScriptedClient(reply))
    agent.language = "ru"
    d = agent.decide(c.game, "reply", [])
    assert NO_TURN_TALK in asked[0][0]                                    # the rule, in the system prompt
    assert "No turn numbers or the game's ids in your messages" in asked[0][1]
    assert len(asked) == 1 and d.messages[0]["text"].endswith("на T147.")   # not asked again: one call


def test_leaders_are_reminded_of_the_language_last():
    from civ_council.agent import LeaderAgent
    from civ_council.llm import ScriptedClient
    from civ_council.personas import PERSONAS
    seen = []
    client = ScriptedClient(lambda system, messages: seen.append(messages[-1]["content"]) or "{}")
    c = build(make_parser().parse_args([]))
    agent = LeaderAgent(1, PERSONAS["gilgamesh"], client)
    agent.language = "ru"
    agent.decide(c.game, "reply", [])
    assert seen[-1].endswith("Write every text in Russian, never in English: your messages, your thoughts, pact "
                             "titles and terms. JSON keys and codes stay as they are.")
    agent.language = "en"
    agent.decide(c.game, "reply", [])
    assert "never in English" not in seen[-1]
