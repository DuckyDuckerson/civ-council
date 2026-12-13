"""Civ Council's own lines in the game's language, from its phrase table: no AI, no waiting."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_civ6_game import make_game  # noqa: E402

from civ_council import game as cgame  # noqa: E402
from civ_council.agent import LeaderAgent  # noqa: E402
from civ_council.cli import build, make_parser  # noqa: E402
from civ_council.council import Council  # noqa: E402
from civ_council.game_window import TRANSLATED_KINDS  # noqa: E402
from civ_council.llm import ScriptedClient  # noqa: E402
from civ_council.personas import persona_for  # noqa: E402
from civ_council.words import localize, plain, plural_ru  # noqa: E402


# ---- how lines come out ------------------------------------------------------------------------------
@pytest.mark.parametrize("english, russian", [
    ("T48: Ходзе Токимунэ of Япония founded the city of Фукуока.", "Ходзе Токимунэ (Япония): основан город Фукуока."),
    ("Ходзе Токимунэ of Япония and Ганди of Индия made a deal: Ходзе Токимунэ gives Слоновая кость; Ганди gives Пряности.",
     "Ходзе Токимунэ (Япония) и Ганди (Индия) заключили сделку: Ходзе Токимунэ отдаёт: Слоновая кость; "
     "Ганди отдаёт: Пряности."),
    ("📜 Deal offer #1: I give Слоновая кость; you give Пряности.",
     "Предлагаю сделку #1\n• Я отдаю: Слоновая кость\n• Ты отдаёшь: Пряности"),
    ("Deal offer #2: I give 50 gold, Железо x5; you give the city of Дели. За мир на границе",
     "Предлагаю сделку #2\n• Я отдаю: 50 золота, Железо ×5\n• Ты отдаёшь: город Дели\nЗа мир на границе"),
    ("Ганди of Индия now has 2 cities (+1).", "Ганди (Индия): теперь 2 города (+1)."),
    ("Ганди of Индия now has 5 cities (+1).", "Ганди (Индия): теперь 5 городов (+1)."),
    ("Ганди of Индия now has 21 cities (+1).", "Ганди (Индия): теперь 21 город (+1)."),
    ("Ганди of Индия rejected Ходзе Токимунэ of Япония's offer of a deal.",
     "Ганди (Индия) отклоняет сделку от Ходзе Токимунэ (Япония)."),
    ("Ганди offers you a deal: you get 30 gold and you give Пряности.",
     "Ганди предлагает вам сделку\n• Вы получаете: 30 золота\n• Вы отдаёте: Пряности"),
    ("Deal #7 done: you give Слоновая кость; Ганди gives Пряности.",
     "Сделка #7 заключена\n• Вы отдаёте: Слоновая кость\n• Ганди отдаёт: Пряности"),
    ("Ганди offers you friendship.", "Ганди предлагает вам дружбу."),
    ("🤝 I offer you an alliance (proposal #12).", "Предлагаю тебе союз (предложение #12)."),
    ("World News, turn 48: 3 items", "Новости мира, ход 48: 3 события"),
    ("War and peace", "Война и мир"),
    ("Eleanor of Aquitaine of France and Pedro II of Brazil are at war!",
     "Eleanor of Aquitaine (France) и Pedro II (Brazil) воюют!"),
])
def test_lines_come_out_in_russian(english, russian):
    assert localize(english, "ru") == russian


def test_an_english_game_and_unknown_lines_are_left_alone():
    assert localize("Ганди of Индия founded the city of Дели.", "en") is None
    assert localize("Something nobody wrote a template for.", "ru") is None


def test_russian_plurals():
    assert [plural_ru(n, "город", "города", "городов") for n in (1, 2, 4, 5, 11, 14, 21, 22, 25, 111)] == \
        ["город", "города", "города", "городов", "городов", "городов", "город", "города", "городов", "городов"]


def test_emoji_the_games_fonts_cant_draw_are_dropped():
    assert plain("📜 Deal offer #1: I give Ivory.") == "Deal offer #1: I give Ivory."
    assert plain("мир на америке 🤝 давай") == "мир на америке давай"
    assert plain("«Сделка» — 25 золота • ок") == "«Сделка» — 25 золота • ок"


def test_resources_are_named_as_the_game_names_them():
    cgame.RESOURCE_NAMES["RESOURCE_SPICES"] = "Пряности"
    try:
        assert cgame.side_text({"resources": {"RESOURCE_SPICES": 1, "RESOURCE_IVORY": 2}}) == "Пряности, Ivory x2"
    finally:
        cgame.RESOURCE_NAMES.pop("RESOURCE_SPICES", None)


def test_the_bridge_reads_the_games_resource_names_with_its_language():
    class Link:
        def run(self, lua, ui=False):
            return ["LANG|ru_RU", "RN|RESOURCE_SPICES|Пряности", "RN|RESOURCE_IVORY|Слоновая кость"]
    import civ6_game
    try:
        assert civ6_game.Civ6Game(link=Link()).language() == "ru"
        assert cgame.resource_name("RESOURCE_IVORY") == "Слоновая кость"
    finally:
        for key in ("RESOURCE_SPICES", "RESOURCE_IVORY"):
            cgame.RESOURCE_NAMES.pop(key, None)


# ---- every line the code writes for you is in the table ------------------------------------------------
LATIN = re.compile(r"[A-Za-z]{3,}")


def shown_lines(entries, me) -> list[str]:
    """What the window would localize: Civ Council's lines, and the offers it worded for you."""
    out = []
    for e in entries:
        if e.get("secret") or str(e.get("channel")) in ("spy", "minds"):
            continue
        kind, text = e.get("kind"), plain(e.get("text") or "")
        if kind == "news":
            for sec in e.get("sections") or []:
                out.append(sec["title"])
                out += [x for x in sec["items"] if ":" not in x.split(" ")[0]]   # not what someone said
            out.append(text)
        elif kind in TRANSLATED_KINDS or (kind == "message" and e.get("sender") == me and LATIN.search(text)):
            out += text.split("\n")
    return [x for x in out if LATIN.search(x)]


def assert_known(lines, all_russian=True):
    """Every line has a template, and (with the leaders' names in Russian) comes out without English in it."""
    assert lines
    unknown = [x for x in lines if localize(x, "ru") is None]
    assert not unknown, "no Russian for:\n" + "\n".join(unknown)
    if all_russian:
        left = [f"{x}  =>  {localize(x, 'ru')}" for x in lines if LATIN.search(localize(x, "ru"))]
        assert not left, "English left in:\n" + "\n".join(left)


RUSSIAN_NAMES = {"Elizabeth I": "Елизавета I", "England": "Англия", "Pedro II": "Педру II", "Brazil": "Бразилия",
                 "Eleanor of Aquitaine (France)": "Элеонора Аквитанская", "France": "Франция",
                 "Gilgamesh": "Гильгамеш", "Sumeria": "Шумер"}


def russian_game():
    """The fake game as a Russian Civ shows it: leaders and civs named in Russian."""
    g, link = make_game()
    world = []
    for line in link.world:
        if line.startswith("CIV|"):
            f = line.split("|")
            f[4], f[5] = RUSSIAN_NAMES.get(f[4], f[4]), RUSSIAN_NAMES.get(f[5], f[5])
            line = "|".join(f)
        world.append(line)
    link.world = world
    g.world(fresh=True)
    return g, link


def test_turn_events_from_the_game_are_in_the_table():
    g, link = russian_game()
    g.end_turn()
    link.world = [l.replace("REL|1|2|true", "REL|1|2|false") for l in link.world]
    link.world = [l.replace("|Франция|false|true|2|", "|Франция|false|true|3|") for l in link.world]
    link.world += ["MET|3|1|", "MET|1|3|"]
    events = g.end_turn()
    assert events
    assert_known(events)


def test_your_offers_and_their_outcomes_in_the_real_game_are_in_the_table():
    g, link = russian_game()
    answers = iter([
        {"proposal_responses": [{"id": None, "accept": True}]},
        {"proposal_responses": [{"id": None, "accept": False}]},
        {"proposal_responses": [{"id": None, "accept": True}]},
    ])
    pending = {}

    def reply(system, messages):
        a = next(answers, {})
        for r in a.get("proposal_responses", []):
            r["id"] = pending["id"]
        return json.dumps(a)
    agents = {1: LeaderAgent(1, persona_for("LEADER_PEDRO", "Pedro II", "Brazil"), ScriptedClient(reply))}
    c = Council(g, agents, human_id=0, summarize_after=0)
    res, who = c.offer_deal(1, {"gold": 10}, {"gold": 5}, "за дружбу")
    pending["id"] = res.proposal_id
    c.answer(who)
    res, who = c.offer_access(1, "send_delegation")
    pending["id"] = res.proposal_id
    c.answer(who)
    c.offer_deal(1, {"gold": 3}, {})                                   # a gift
    res, who = c.offer_access(1, "send_delegation")
    pending["id"] = res.proposal_id
    c.answer(who)
    c.act({"type": "propose_friendship", "target": 1})
    c.act({"type": "denounce", "target": 1})
    assert_known(shown_lines(c.entries, 0))


def test_offers_to_you_are_in_the_table():
    g, link = russian_game()
    acts = iter([[{"type": "propose_deal", "target": 0, "give": {"gold": 20}, "ask": {"gold": 5}}],
                 [{"type": "propose_friendship", "target": 0}]])
    agents = {1: LeaderAgent(1, persona_for("LEADER_PEDRO", "Pedro II", "Brazil"),
                             ScriptedClient(lambda s, m: json.dumps({"actions": next(acts, [])})))}
    c = Council(g, agents, human_id=0, summarize_after=0)
    c._decide(1, "turn")
    c._decide(1, "turn")
    lines = shown_lines(c.entries, 0)
    assert any("offers you" in x for x in lines)
    assert_known(lines)


def test_the_practice_worlds_lines_are_in_the_table():
    c = build(make_parser().parse_args([]))
    them = next(iter(c.agents))
    c.act({"type": "declare_war", "target": them})
    c.offer_deal(them, {"gold": 10}, {})                               # at war: a peace offer
    c.act({"type": "make_peace", "target": them})
    for p in list(c.game.pending_proposals(them)):
        c.game.resolve_proposal(p.id, them, False)
    assert_known(shown_lines(c.entries, c.human_id), all_russian=False)   # its leaders have English names


def test_group_chats_and_pacts_are_in_the_table():
    c = build(make_parser().parse_args([]))
    a, b = list(c.agents)[:2]
    g = c.create_group("Северный союз", [a])
    c.invite_to_group(c.human_id, g["id"], b)
    c.set_group_goal(c.human_id, g["id"], "держать мир")
    c.set_group_goal(c.human_id, g["id"], "")
    c.vote_out(c.human_id, g["id"], b, True)
    res, _ = c.human_offer_group_pact(g["id"], "Торговый блок", "Без пошлин между нами", 30)
    for p in list(c.pacts.group_pacts.values()):
        c.answer_pact(a, p.key, True)
    res, _ = c.human_offer_pact(a, "Ненападение", "Не нападать друг на друга", 20, give={"gold": 5})
    p = c.pacts.offers_from(c.human_id)[-1]
    c.answer_pact(a, p.key, True)
    c.end_pact(c.human_id, p.key, "")
    res, _ = c.human_offer_pact(a, "Граница", "Не селиться за рекой", None)
    p = c.pacts.offers_from(c.human_id)[-1]
    c.answer_pact(a, p.key, False)
    c.leave_group(c.human_id, g["id"])
    lines = shown_lines(c.entries, c.human_id)
    assert any("pact" in x for x in lines) and any("group" in x for x in lines)
    assert_known(lines, all_russian=False)   # the practice world's leaders have English names
