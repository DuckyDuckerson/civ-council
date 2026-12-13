"""What a leader does keeps to what it agreed (a city 5 tiles from yours under a "no closer than 10 tiles" pact
was "a misunderstanding"), and a leader answers you once, not again in a reply round about something else."""
from civ_council.agent import Decision
from civ_council.cli import build, make_parser
from civ_council import words
from civ_council.pacts import min_distance


class Terms:
    def __init__(self, title, terms):
        self.title, self.terms = title, terms


def test_the_distance_a_pact_keeps_is_read_from_its_words():
    assert min_distance(Terms("Границы", "Не селится рядом с городами взаимно ближе чем 10 клеток")) == 10
    assert min_distance(Terms("Borders", "no city within 8 tiles of each other's cities")) == 8
    assert min_distance(Terms("Мир и ненападение", "Обе стороны уважают текущие границы")) is None
    assert min_distance(Terms("Совместная война", "через 10 ходов нападаем на Дели")) is None   # turns, not tiles


def council_with_a_border_pact(tiles_away=5):
    c = build(make_parser().parse_args([]))
    p = c.pacts.offer(0, 1, "Границы", "Не селится рядом с городами взаимно ближе чем 10 клеток", None, 120)
    c.pacts.answer(p.key, 1, True, 122)
    c.game.nearest_city = lambda tile, owner: (tiles_away, "Осака") if owner == 0 else None
    sent = []
    c.game.set_orders = lambda actor, orders: sent.append(dict(orders)) or [
        "research: researching TECH_POTTERY" if k == "research" else "settle: site saved" for k in orders]
    return c, p, sent


def test_a_settle_order_that_breaks_a_pact_isnt_carried_out():
    c, p, sent = council_with_a_border_pact()
    c._carry_out(1, Decision(orders={"settle": 1234, "research": "TECH_POTTERY"}))
    assert sent == [{"research": "TECH_POTTERY"}]                 # the rest of the orders stand
    line = next(e for e in reversed(c.entries) if e["kind"] == "orders")["text"]
    assert "settle: that site is 5 tiles from Осака" in line and "at least 10 tiles apart" in line
    assert any("settle: that site is 5 tiles" in x for _, x in c.agents[1].setbacks)   # it's told next turn
    said, unknown = words.localize_orders(line, "ru")
    assert unknown == [] and "это место в 5 клетках от города Осака" in said and "не ближе 10 клеток" in said


def test_breaking_the_pact_openly_lets_the_order_through():
    c, p, sent = council_with_a_border_pact()
    c._carry_out(1, Decision(orders={"settle": 1234}, actions=[{"type": "end_pact", "pact": p.key}]))
    assert sent == [{"settle": 1234}]
    c, p, sent = council_with_a_border_pact(tiles_away=12)        # far enough: nothing to keep
    c._carry_out(1, Decision(orders={"settle": 1234}))
    assert sent == [{"settle": 1234}]


def test_the_sites_a_pact_rules_out_say_so():
    c, p, _ = council_with_a_border_pact()
    empire = {"city_sites": [{"tile": 1234, "where": "6 tiles east of Дели"}]}
    c.agents[1]._mark_pact_sites(c.game, empire)
    assert empire["city_sites"][0]["breaks_your_pact"].startswith(f"{p.key} (Границы): 5 tiles from")
    assert "keep your word" in c.agents[1].system_prompt().lower()


def test_a_standing_order_a_new_pact_rules_out_is_dropped():
    c, p, _ = council_with_a_border_pact()
    c.game.orders = {1: {"settle": 1234, "settler_sent": {"tile": 1234, "turn": 1}}, 2: {"settle": 99}}
    c.game.nearest_city = lambda tile, owner: (5, "Осака") if (owner, tile) == (0, 1234) else None
    c._settle_orders_keep_pacts()
    assert c.game.orders == {1: {}, 2: {"settle": 99}}


def test_a_leader_answers_you_once_until_you_write_again():
    c = build(make_parser().parse_args([]))
    c._deliver_now(0, 1, "я тебе китов, а ты мне проход?")
    c._carry_out(1, Decision(messages=[{"to": 0, "text": "границы нет, китов возьму"}]))
    c._carry_out(1, Decision(messages=[{"to": 0, "text": "кита беру, но границы нет"},     # a reply round later
                                       {"to": "all", "text": "мир всем"}]))
    chat = [e["text"] for e in c.entries if e.get("channel") == 1 and e["kind"] == "message"]
    assert chat == ["я тебе китов, а ты мне проход?", "границы нет, китов возьму"]
    assert any(e["text"] == "мир всем" for e in c.entries if e.get("channel") == "world")   # the rest goes out
    c._deliver_now(0, 1, "тогда золото?")
    c._carry_out(1, Decision(messages=[{"to": 0, "text": "золото подойдёт"}]))
    assert [e["text"] for e in c.entries if e.get("channel") == 1 and e["kind"] == "message"][-1] == "золото подойдёт"


def test_leaders_are_told_that_words_to_one_leader_go_to_that_leader():
    """They choose whom they write to ("to"); the old reply task told them to answer public words in public."""
    c = build(make_parser().parse_args([]))
    agent = c.agents[1]
    assert "never open a public message by calling one leader" in agent.system_prompt()
