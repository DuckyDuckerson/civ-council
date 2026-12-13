"""The leaders don't forget what was said or offered long ago (Peter called his own war pact "a pact that never
was"): every message they said or heard is archived (memory.py), what someone brings up is searched for in it
before they answer (recalled_from_your_chats), and the pacts offered between two leaders come from the pact book
(pact_history), not from a summary that lost who proposed what."""
import json

from civ_council.cli import build, make_parser
from civ_council.memory import MAX_CONVO, LeaderMemory


def test_the_archive_keeps_what_the_chat_window_lets_go():
    m = LeaderMemory()
    for i in range(MAX_CONVO + 10):
        m.log(0, i, "Ходзё", f"сообщение {i}")
    assert len(m.conversations["0"]) == MAX_CONVO and len(m.archive["0"]) == MAX_CONVO + 10
    m.compress({}, "", keep=3)
    assert len(m.conversations["0"]) == 3 and len(m.archive["0"]) == MAX_CONVO + 10   # summaries leave it be
    again = LeaderMemory.from_dict(json.loads(json.dumps(m.to_dict())))
    assert again.archive == m.archive
    assert LeaderMemory.from_dict({}).archive == {}   # a game from before archives


def peters_chat(me: str = "Петр Великий", you: str = "Ходзе Токимунэ") -> LeaderMemory:
    """Peter's chat with you, as it went: the war pact he offered long ago, your "not ready", then other talk."""
    m = LeaderMemory()
    m.log(0, 140, me, "герр, боевая машина готова! удар по Дели неминуем. давай пакт войны?")
    m.log(0, 143, me, "ганди заключил альянс. пакт войны против дели — ты готов?")
    m.log(0, 144, you, "не готов")
    m.log(0, 145, me, "понимаю тебя, пакт снимаю с повестки")
    m.log("public", 146, "Ганди", "торговля процветает, урожай хороший")
    for i in range(10):
        m.log(0, 150 + i, me if i % 2 else you, f"как дела с торговлей железом, партия {i}?")
    return m


def test_old_messages_on_the_same_subject_are_found_in_any_word_form():
    m = peters_chat()
    hits = m.search("я говорю о совместной войне против ганди которую ты предлагал, я готов")
    assert [h["turn"] for h in hits[:3]] == [143, 140, 144]   # "войне" finds "войны", "готов" "готова"
    assert all(h["channel"] == "0" for h in hits[:3])
    assert m.search("торговлей железом") and all(h["turn"] < 152 for h in m.search("торговлей железом"))
    assert m.search("") == [] and m.search("и да нет") == []   # nothing to search for


def test_the_chat_it_was_just_said_in_comes_first():
    m = LeaderMemory()
    m.log("public", 10, "Ганди", "железо в обмен на золото")
    m.log(3, 11, "Саладин", "железо в обмен на золото")
    for i in range(8):   # newer talk in both chats: the two above are the old ones
        m.log("public", 20 + i, "Ганди", "привет")
        m.log(3, 20 + i, "Саладин", "привет")
    assert m.search("золото за железо", prefer={3})[0]["channel"] == "3"
    assert m.search("золото за железо", prefer={"public"})[0]["channel"] == "public"


def council_with_a_declined_war_pact():
    c = build(make_parser().parse_args([]))
    me = c.agents[1]
    you = c.game.civ(c.human_id).leader
    me.memory = peters_chat(me=c.game.civ(1).leader, you=you)
    me.memory.log(0, 163, you, "я готов с тобой идти до конца, пакт в силе?")
    me.memory.log(0, 163, c.game.civ(1).leader, "какой пакт?")
    p = c.pacts.offer(1, 0, "Совместная война против Индии", "Россия берёт Дели, Япония соседние города", None, 140)
    c.pacts.answer(p.key, 0, False, 147)
    return c, me, you


def test_a_leader_is_reminded_what_it_said_long_ago_before_it_answers():
    c, me, you = council_with_a_declined_war_pact()
    ctx = me.build_context(c.game, "reply", [{"from_id": 0, "from": you, "to": "you", "text": "я готов"}])
    recalled = ctx["recalled_from_your_chats"]
    found = {r["turn"]: r for r in recalled}
    assert {140, 143} <= set(found)                      # "я готов" after "пакт в силе?": the pact he offered
    assert found[143]["from"] == "you" and found[143]["chat"] == f"with {you}"
    assert "давай пакт войны" in found[140]["text"]
    quiet = me.build_context(c.game, "turn", [])
    assert "recalled_from_your_chats" not in quiet       # nothing said to it: nothing to search for


def test_the_pacts_between_two_leaders_come_from_the_pact_book():
    c, me, you = council_with_a_declined_war_pact()
    ctx = me.build_context(c.game, "reply", [])
    yours = next(o for o in ctx["others"] if o["id"] == 0)
    assert yours["pact_history"] == [
        f"T140: you offered {you} the pact Совместная война против Индии (Россия берёт Дели, Япония соседние "
        f"города); T147: turned down by {you}"]
    theirs = c.agents[2].build_context(c.game, "reply", [])
    assert all("pact_history" not in o for o in theirs["others"])   # not their pact: nothing to tell
    assert "recalled_from_your_chats" in me.system_prompt() and "pact_history" in me.system_prompt()


def test_a_game_from_before_archives_fills_them_from_the_chat_log():
    c = build(make_parser().parse_args([]))
    you = c.game.civ(c.human_id).leader
    g = c.create_group("Север", [1, 2], by=1)
    c._record(1, "message", "привет, Гильгамеш", sender=0)              # your chat with leader 1
    c._record(1, "message", "здравствуй", sender=1)
    c._record("world", "message", "всем привет", sender=2)               # in public
    c._record(g["id"], "message", "план на север", sender=1)             # a group chat
    c._record("spy", "message", "тайный уговор", sender=2, to=3, to_name="x")   # leaders, overheard with Spy on
    for a in c.agents.values():
        a.memory.archive = {}
    c.agents[4].memory.keep(0, 1, you, "уже есть архив")                   # this one has its own: left alone
    c.fill_archives()
    one, two, three = c.agents[1].memory.archive, c.agents[2].memory.archive, c.agents[3].memory.archive
    assert [(m["from"], m["text"]) for m in one["0"]] == [(you, "привет, Гильгамеш"),   # your name, not "you"
                                                         (c.game.civ(1).leader, "здравствуй")]
    assert [m["text"] for m in one["public"]] == ["всем привет"] == [m["text"] for m in three["public"]]
    assert [m["text"] for m in one[g["id"]]] == ["план на север"] == [m["text"] for m in two[g["id"]]]
    assert g["id"] not in three
    assert [m["text"] for m in two["3"]] == ["тайный уговор"] == [m["text"] for m in three["2"]]
    assert c.agents[4].memory.archive == {"0": [{"turn": 1, "from": you, "text": "уже есть архив"}]}
