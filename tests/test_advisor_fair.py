"""Your advisor knows only what you could (fog of war) and speaks the game's language."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from civ_council.advisor import Advisor, fair_view, hide_unmet, picks_text
from civ_council.cli import build, make_parser

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
import civ6_game  # noqa: E402

GANDHI = {
    "id": 1, "leader": "Gandhi", "civ": "India", "stance_with_you": "peace", "score": 40, "military": 120,
    "gold": 90, "faith": 12, "science_per_turn": 6, "culture_per_turn": 4, "techs_known": 7, "civics_known": 5,
    "cities": 4, "districts": 3, "their_army": "6 Warrior, 2 Archer", "their_continents": {"Pangaea": 4},
    "their_troops_near_your_cities": 3, "which_of_their_units": "3 Warrior", "your_troops_near_their_cities": 2,
    "military_with_city_states": 180, "neighbors": "no cities within 8 tiles of each other",
    "their_cities": ["Delhi (Pangaea, 6 tiles from your nearest city, size 5)", "Agra (Pangaea, size 2)"],
    "cities_close_to_yours": ["their Delhi is 6 tiles from your Kyoto", "their Agra is 7 tiles from your Kyoto"],
    "government": "Chiefdom", "grievances": "they hold 2 grievances against you", "wonders": ["Stonehenge"],
    "nuclear_weapons": {"Nuclear Device": 1},
}


def test_a_met_leader_shows_only_what_civ_shows():
    view = fair_view(GANDHI, None)
    for hidden in ("civics_known", "cities", "districts", "their_army", "their_continents", "neighbors",
                   "their_troops_near_your_cities", "which_of_their_units", "your_troops_near_their_cities",
                   "military_with_city_states", "nuclear_weapons", "their_cities", "cities_close_to_yours"):
        assert hidden not in view, hidden
    for shown in ("score", "military", "gold", "faith", "science_per_turn", "culture_per_turn", "techs_known",
                  "government", "grievances", "wonders"):
        assert view[shown] == GANDHI[shown]


def test_their_cities_and_units_only_as_far_as_you_see():
    seen = {"cities": {1: {"Delhi"}}, "units": {1: [("Warrior", True), ("Warrior", True), ("Scout", False)]}}
    view = fair_view(GANDHI, seen)
    assert view["their_cities_you_have_seen"] == ["Delhi (Pangaea, 6 tiles from your nearest city, size 5)"]
    assert view["cities_close_to_yours"] == ["their Delhi is 6 tiles from your Kyoto"]
    assert view["their_units_you_see_near_your_cities"] == "2 Warrior"
    assert view["their_units_you_see_elsewhere"] == "1 Scout"
    assert "their_units_you_see_near_your_cities" not in fair_view(GANDHI, {"cities": {}, "units": {}})


def test_unmet_civs_are_never_named():
    congress = {"last_session": [{"resolution": "Mercenary Companies",
                                  "votes": ["Peter the Great: 3 votes for A", "Gandhi: 1 vote for B"]}],
                "up_for_a_vote_now": [{"resolution": "Luxuries", "targets": ["Russia", "India"]}]}
    hidden = hide_unmet(congress, ["Peter the Great", "Russia"])
    assert "Peter" not in json.dumps(hidden) and "Russia" not in json.dumps(hidden)
    assert hidden["last_session"][0]["votes"] == ["a civ you haven't met: 3 votes for A", "Gandhi: 1 vote for B"]


class FairGame:
    """The game as the advisor reads it: you (0) have met Gandhi (1), not Peter (2)."""

    turn = 30

    def __init__(self, language="ru"):
        self.lang_code = language
        self.civs_ = [SimpleNamespace(id=0, leader="Hojo", name="Japan"), SimpleNamespace(id=1, leader="Gandhi", name="India"),
                      SimpleNamespace(id=2, leader="Peter the Great", name="Russia")]

    def snapshot(self, viewer):
        return {"turn": 30, "you": {"id": 0, "cities": 2}, "others": [GANDHI],
                "world_wars": ["Gandhi vs Hojo"], "world_alliances": [], "recent_events": [],
                "headlines": ["Gandhi has nuclear weapons: 1 Nuclear Device.", "Your city Kyoto is under attack."],
                "world_congress": {"last_session": [{"votes": ["Peter the Great: 3 votes for A"]}]}}

    def seen_by(self, viewer):
        return {"cities": {1: {"Agra"}}, "units": {}}

    def civs(self):
        return self.civs_

    def steering_options(self, viewer):
        return {"can_research": {"TECH_POTTERY": "Гончарное дело"}, "can_study": {"CIVIC_CODE_OF_LAWS": "Свод законов"}}

    def pending_proposals(self, viewer):
        return []

    def civ(self, cid):
        return self.civs_[cid]

    def language(self):
        return self.lang_code


def fair_council(language="auto", game=None):
    council = build(make_parser().parse_args([]))
    council.game = game or FairGame()
    council.language = language
    return council


def test_the_advisors_briefing_has_no_fog_of_war_secrets():
    council = fair_council()
    ctx = Advisor(SimpleNamespace(name="test")).context(council)
    text = json.dumps(ctx, ensure_ascii=False)
    for secret in ("Peter", "Russia", "their_army", "Nuclear", "districts", "Delhi"):
        assert secret not in text, secret
    met = ctx["leaders_you_have_met"][0]
    assert met["their_cities_you_have_seen"] == ["Agra (Pangaea, size 2)"]
    assert ctx["headlines"] == ["Your city Kyoto is under attack."]
    assert ctx["world_congress"]["last_session"][0]["votes"] == ["a civ you haven't met: 3 votes for A"]


def test_the_advisor_writes_in_the_games_language_and_names_picks_as_the_game_does():
    council = fair_council()
    sent = []

    class Client:
        name = "claude-code:sonnet"

        def complete(self, system, messages, max_tokens=1200):
            sent.append(messages[0]["content"])
            return json.dumps({"headline": "Стройте амбар.", "research": {"pick": "TECH_POTTERY", "why": "еда"},
                               "civic": {"pick": "CIVIC_CODE_OF_LAWS", "why": "политики"}})

    advisor = Advisor(Client())
    picks = advisor.picks(council)
    assert "Write every word meant for the player in Russian" in sent[0]
    assert picks["research"] == {"pick": "TECH_POTTERY", "why": "еда", "name": "Гончарное дело"}
    assert picks_text(picks, "ru") == "Исследование: Гончарное дело · Социальный институт: Свод законов"
    english = fair_council(game=FairGame("en"))
    Advisor(Client()).picks(english)
    assert "Write every word" not in sent[-1]


class PicksClient:
    name = "claude-code:sonnet"

    def complete(self, system, messages, max_tokens=1200):
        return json.dumps({"headline": "Пора расширяться.", "research": {"pick": "TECH_POTTERY", "why": "еда"},
                           "civic": {"pick": "CIVIC_CODE_OF_LAWS", "why": "карточки"},
                           "cities": [{"city": "Киото", "build": "Поселенец", "why": "места"},
                                      {"city": "Нара", "build": "Монумент", "why": "культура"}]})


def test_what_youre_already_doing_isnt_given_as_advice():
    game = FairGame()
    options = game.steering_options(0)
    game.steering_options = lambda viewer: {**options, "researching": "TECH_POTTERY", "studying": "CIVIC_FOREIGN_TRADE"}
    game.production = lambda viewer: {"cities_are_building": {"Киото": "Поселенец (3 turns left)", "Нара": "nothing"},
                                      "your_civilian_units": "1 Строитель"}
    council = fair_council(game=game)
    picks = Advisor(PicksClient()).picks(council)
    assert picks["research"]["current"] is True and "current" not in picks["civic"]
    assert picks["cities"][0]["current"] is True and "current" not in picks["cities"][1]
    assert picks_text(picks, "ru") == "Социальный институт: Свод законов · Нара: Монумент"


def test_the_advisors_notification_puts_the_picks_on_a_line_of_their_own():
    council = fair_council(language="ru")
    sent = []
    council.game.notify = lambda sender, head, body: sent.append((head, body)) or True
    council.advisor = Advisor(PicksClient())
    council.advisor_picks()
    head, body = sent[-1]
    assert head == "Советник (Совет цивилизаций)"
    assert body == ("Пора расширяться.[NEWLINE]Исследование: Гончарное дело · Социальный институт: Свод законов"
                    " · Киото: Поселенец · Нара: Монумент")


def test_reading_what_your_cities_build():
    link = StubLink(["PROD|Киото|Поселенец|3", "PROD|Нара||", "CIVUNIT|Строитель", "CIVUNIT|Строитель",
                     "CIVUNIT|Поселенец", "PRODOK|ok"])
    prod = civ6_game.Civ6Game(link=link).production(0)
    assert prod == {"cities_are_building": {"Киото": "Поселенец (3 turns left)", "Нара": "nothing"},
                    "your_civilian_units": "2 Строитель, 1 Поселенец"}
    with pytest.raises(civ6_game.GameNotReady):
        civ6_game.Civ6Game(link=StubLink([])).production(0)


def test_civs_notifications_follow_the_games_language():
    council = fair_council(language="ru")
    heads = []
    council.game.notify = lambda sender, head, body: heads.append(head) or True
    council.groups = {}
    council._civ_notification(1, "message", "Привет", 1)
    council._civ_notification("world", "message", "Всем привет", 1)
    council._civ_notification(1, "proposal", "Дружба?", 1)
    assert heads == ["Gandhi пишет вам (Совет цивилизаций)", "Gandhi обращается ко всем (Совет цивилизаций)",
                     "Предложение: Gandhi (Совет цивилизаций)"]
    assert fair_council(language="auto").lang() == "ru"   # the game's own
    assert build(make_parser().parse_args([])).lang() == "en"   # the offline demo has no language: English


# ---- the game's side of it ----------------------------------------------------------------------
class StubLink:
    def __init__(self, lines):
        self.lines, self.sent = lines, []

    def run(self, lua, ui=False):
        self.sent.append((lua, ui))
        return self.lines


def test_reading_what_you_see():
    link = StubLink(["SEENCITY|1|Дели", "SEENUNIT|1|Воин|1", "SEENUNIT|1|Лучник|0", "SEENUNIT|3|Воин|0", "SEEN|ok"])
    seen = civ6_game.Civ6Game(link=link).seen_by(0)
    assert seen == {"cities": {1: {"Дели"}}, "units": {1: [("Воин", True), ("Лучник", False)], 3: [("Воин", False)]}}
    assert link.sent[0][0].startswith("local ME, NEAR = 0, 3\n") and link.sent[0][1] is False
    with pytest.raises(civ6_game.GameNotReady):
        civ6_game.Civ6Game(link=StubLink(["SEEN|none"])).seen_by(0)


def test_the_games_language_is_read_once():
    link = StubLink(["LANG|ru_RU"])
    game = civ6_game.Civ6Game(link=link)
    assert game.language() == "ru" and game.language() == "ru"
    assert len(link.sent) == 1 and link.sent[0][1] is True   # InGame, once
    assert civ6_game.Civ6Game(link=StubLink(["LANG|"])).language() == "en"


def test_reading_your_policy_cards():
    link = StubLink(["PSLOT|SLOT_MILITARY|Дисциплина", "PSLOT|SLOT_ECONOMIC|", "PSLOT|SLOT_WILDCARD|",
                     "PCARD|SLOT_MILITARY|Дисциплина|+5 к силе против варваров",
                     "PCARD|SLOT_ECONOMIC|Градостроительство|+1 производства во всех городах", "POL|ok"])
    cards = civ6_game.Civ6Game(link=link).policies(0)
    assert cards["your_slots"] == [{"slot": "military", "card": "Дисциплина"}, {"slot": "economic", "card": None},
                                   {"slot": "wildcard", "card": None}]
    assert cards["cards_you_can_slot"] == {"military": ["Дисциплина: +5 к силе против варваров"],
                                           "economic": ["Градостроительство: +1 производства во всех городах"]}
    assert link.sent[0][0].startswith("local ME = 0\n") and link.sent[0][1] is True   # InGame, like Civ's screen
    assert "changing_cards_now" not in cards and "needs no new government" in cards["how"]   # no state read


@pytest.mark.parametrize("state, now", [
    ("PSTATE|false|0|2|true|false", "yes, free this turn (a civic just completed)"),
    ("PSTATE|false|0|1|false|false", "yes, free this turn"),
    ("PSTATE|false|60|0|false|false", "yes, for 60 gold"),
    ("PSTATE|false|40|0|false|true", "yes, for 40 faith"),
    ("PSTATE|true|0|0|false|false", "no: you already changed them this turn"),
])
def test_whether_the_cards_can_change_now(state, now):
    cards = civ6_game.Civ6Game(link=StubLink(["PSLOT|SLOT_MILITARY|", state, "POL|ok"])).policies(0)
    assert cards["changing_cards_now"] == now


def test_unread_policy_cards_are_an_error():
    with pytest.raises(civ6_game.GameNotReady):
        civ6_game.Civ6Game(link=StubLink([])).policies(0)


def test_the_advisor_sees_your_policy_cards():
    game = FairGame()
    game.policies = lambda viewer: {"your_slots": [{"slot": "economic", "card": None}],
                                    "cards_you_can_slot": {"economic": ["Градостроительство: +1 производства"]}}
    ctx = Advisor(SimpleNamespace(name="test")).context(fair_council(game=game))
    assert ctx["options"]["policy_cards"]["cards_you_can_slot"] == {"economic": ["Градостроительство: +1 производства"]}


def test_reading_your_pantheon_choices():
    link = StubLink(["RPAN||true|29|25", "RBEL|Богиня охоты|+1 еды от лагерей",
                     "RBEL|Божество огня|+2 веры от геотермальных разломов", "REL|ok"])
    options = civ6_game.Civ6Game(link=link).pantheon_options(0)
    assert options["your_pantheon"] is None and options["can_found_one_now"] is True
    assert (options["your_faith"], options["faith_it_takes"]) == (29, 25)
    assert options["beliefs_still_free"] == ["Богиня охоты: +1 еды от лагерей",
                                             "Божество огня: +2 веры от геотермальных разломов"]
    assert link.sent[0][1] is True   # InGame, like Civ's religion screen
    assert civ6_game.Civ6Game(link=StubLink(["RPAN|Религиозные поселения|false|3|50", "REL|ok"])).pantheon_options(0) \
        == {"your_pantheon": "Религиозные поселения"}
    with pytest.raises(civ6_game.GameNotReady):
        civ6_game.Civ6Game(link=StubLink([])).pantheon_options(0)


def test_the_advisor_sees_your_pantheon_choices():
    game = FairGame()
    game.pantheon_options = lambda viewer: {"your_pantheon": None, "can_found_one_now": True,
                                            "beliefs_still_free": ["Богиня охоты: +1 еды от лагерей"]}
    ctx = Advisor(SimpleNamespace(name="test")).context(fair_council(game=game))
    assert ctx["options"]["pantheon"]["beliefs_still_free"] == ["Богиня охоты: +1 еды от лагерей"]


def test_the_new_lua_compiles():
    lua51 = pytest.importorskip("lupa.lua51")
    L = lua51.LuaRuntime()
    for chunk in (civ6_game.SEEN_LUA, civ6_game.LANG_LUA, civ6_game.POLICIES_LUA, civ6_game.PANTHEON_LUA,
                  civ6_game.PRODUCTION_LUA, civ6_game.MILITARY_LUA):
        L.execute("local f = function()\n" + chunk + "\nend")   # compiled, not run


# ---- the site for your next city: a pin on your map, not a tile number -----------------------------
class SiteClient:
    name = "claude-code:sonnet"

    def __init__(self, tile):
        self.tile = tile

    def complete(self, system, messages, max_tokens=1200):
        return json.dumps({"headline": "Веди поселенца на точку (2784), пока соседи не заняли.",
                           "diplomacy": ["Иди к точке 2784 с воином."],
                           "settle": {"tile": self.tile, "where": "4 клетки на северо-восток от Киото, у побережья",
                                      "why": "пряности и холмы"}})


def site_council():
    game = FairGame()
    options = game.steering_options(0)
    game.steering_options = lambda viewer: {**options, "city_sites": [{"tile": 2784, "where": "4 tiles NE of Kyoto"}]}
    return fair_council(language="ru", game=game)


def test_the_advisor_pins_the_site_and_never_says_its_number():
    council = site_council()
    picks = Advisor(SiteClient(2784)).picks(council)
    assert picks["settle"] == {"tile": 2784, "where": "4 клетки на северо-восток от Киото, у побережья",
                               "why": "пряности и холмы"}
    assert "2784" not in picks["headline"] and "2784" not in picks["diplomacy"][0]
    assert picks_text(picks, "ru") == "Новый город: место отмечено на карте"
    assert "settle" not in Advisor(SiteClient(9999)).picks(site_council())   # not a site the game offered


def test_the_advisors_site_goes_on_your_map_as_its_one_pin():
    council = site_council()
    pins = []
    council.game.pin = lambda *a, **kw: pins.append((a, kw))
    council.game.notify = lambda *a: True
    council.advisor = Advisor(SiteClient(2784))
    council.advisor_picks()
    assert pins == [((-1, 2784, "место для города"), {"who": "Советник", "keep": 1})]


def test_a_pin_signed_by_the_advisor_replaces_its_last_one():
    game = civ6_game.Civ6Game(link=StubLink(["RES|ok|7|2784"]))
    assert game.pin(-1, 2784, "место для города", who="Советник", keep=1).ok
    assert game.pins[-1] == [{"id": 7, "tile": 2784, "name": "Советник: место для города"}]
    game.link = StubLink(["RES|ok|8|3001"])
    game.pin(-1, 3001, "место для города", who="Советник", keep=1)
    sent = game.link.sent[0][0]
    assert "local DROP = {{7, " in sent   # the old pin goes first
    assert game.pins[-1] == [{"id": 8, "tile": 3001, "name": "Советник: место для города"}]


# ---- where your units stand: the advisor knows a warrior already guards the city ---------------------------
MAP_STUBS = r"""
DirectionTypes = {DIRECTION_NORTHEAST = 0, DIRECTION_EAST = 1, DIRECTION_SOUTHEAST = 2, DIRECTION_SOUTHWEST = 3,
                  DIRECTION_WEST = 4, DIRECTION_NORTHWEST = 5}
-- a hex map in axial coordinates: (x+1, y-1) is northeast, (x, y-1) northwest, (x+1, y) east
local STEP = {[0] = {1, -1}, [1] = {1, 0}, [2] = {0, 1}, [3] = {-1, 1}, [4] = {-1, 0}, [5] = {0, -1}}
local function plot(x, y)
  return {GetX = function() return x end, GetY = function() return y end, GetIndex = function() return y * 100 + x end,
          GetImprovementType = function() return (x == 7 and y == 10) and 7 or -1 end}
end
Map = {
  GetPlotDistance = function(x1, y1, x2, y2)
    local dq, dr = x2 - x1, y2 - y1
    return (math.abs(dq) + math.abs(dr) + math.abs(dq + dr)) / 2
  end,
  GetAdjacentPlot = function(x, y, d) return plot(x + STEP[d][1], y + STEP[d][2]) end,
  GetPlot = plot, GetPlotCount = function() return 2 end,
  GetPlotByIndex = function(i) return i == 0 and plot(7, 10) or plot(20, 20) end,
}
local NAMES = {LOC_WARRIOR = "Воин", LOC_BUILDER = "Строитель", LOC_OSAKA = "Осака"}
Locale = {Lookup = function(k) return NAMES[k] or k end}
GameInfo = {Units = {[1] = {Name = "LOC_WARRIOR", Combat = 20}, [2] = {Name = "LOC_BUILDER", Combat = 0}},
            Improvements = {IMPROVEMENT_BARBARIAN_CAMP = {Index = 7}}}
local function list(items)
  return {Members = function() local i = 0 return function() i = i + 1 if items[i] then return i, items[i] end end end}
end
local function unit(t, x, y, damage)
  return {GetX = function() return x end, GetY = function() return y end, GetType = function() return t end,
          GetDamage = function() return damage or 0 end, GetMaxDamage = function() return 100 end}
end
local osaka = {GetX = function() return 10 end, GetY = function() return 10 end, GetName = function() return "LOC_OSAKA" end}
Players = {
  [0] = {GetCities = function() return list({osaka}) end,
         GetUnits = function() return list({unit(1, 11, 9), unit(2, 10, 10)}) end,
         GetDiplomacy = function()
           return {HasMet = function(_, id) return id == 1 end, IsAtWarWith = function(_, id) return id == 1 end}
         end},
  [1] = {IsBarbarian = function() return false end, IsMajor = function() return true end,
         GetUnits = function() return list({unit(1, 12, 10), unit(1, 13, 13), unit(2, 10, 11)}) end},
  [63] = {IsBarbarian = function() return true end, IsMajor = function() return false end,
          GetUnits = function() return list({unit(1, 8, 10, 40)}) end},
}
PlayersVisibility = {[0] = {IsVisible = function(_, i) return true end, IsRevealed = function(_, i) return true end}}
PlayerManager = {GetAliveIDs = function() return {0, 1, 63} end}
OUT = {}
print = function(s) OUT[#OUT + 1] = s end
"""


def world_with_gandhi(fresh=False):
    return SimpleNamespace(civs={1: SimpleNamespace(leader="Gandhi")}, city_states={7: SimpleNamespace(name="Кабул")})


def test_your_units_are_placed_from_your_nearest_city():
    lua51 = pytest.importorskip("lupa.lua51")
    L = lua51.LuaRuntime()
    L.execute(MAP_STUBS)
    L.execute("local ME, NEAR, CAMPS = 0, 5, 6\n" + civ6_game.MILITARY_LUA)
    out = L.eval("OUT")
    lines = [out[i] for i in range(1, len(out) + 1)]
    assert "MYUNIT|Воин|20|100|100|Осака|1|northeast:1" in lines        # the warrior next to Osaka
    assert "MYUNIT|Строитель|0|100|100|Осака|0|" in lines               # the builder in it
    assert "THEIRUNIT|63|barbarian|false|false|Воин|20|60|100|Осака|2|west:2|Воин|3" in lines
    assert "THEIRUNIT|1|major|true|true|Воин|20|100|100|Осака|2|east:2|Воин|2" in lines
    assert not any("|13|13|" in x or "Строитель" in x for x in lines if x.startswith("THEIRUNIT"))  # far, unarmed
    assert "CAMPSEEN|Осака|3|west:3" in lines and lines[-1] == "MILOK|ok"
    game = civ6_game.Civ6Game(link=StubLink(lines))
    game.world = world_with_gandhi
    view = game.military_view(0)
    assert view == {
        "your_units_and_where_they_stand": ["Воин (strength 20): 1 tile northeast of Осака", "Строитель: in Осака"],
        "armed_units_you_see_near_your_cities": [
            "Gandhi's Воин (strength 20, at war with you): 2 tiles east of Осака; your nearest armed unit, Воин, "
            "is 2 tiles from it",
            "a barbarian Воин (strength 20, 60/100 health): 2 tiles west of Осака; your nearest armed unit, Воин, "
            "is 3 tiles from it"],
        "barbarian_camps_you_have_found": ["a barbarian camp 3 tiles west of Осака"]}


def test_reading_where_your_units_stand():
    link = StubLink(["MYUNIT|Строитель|0|100|100|Киото|0|", "MYUNIT|Лучник|25|60|100|Киото|2|northeast:1,northwest:1",
                     "MYUNIT|Строитель|0|100|100|Киото|0|",
                     "THEIRUNIT|2|major|false|false|Воин|20|100|100|Киото|4|east:4|Лучник|5",
                     "THEIRUNIT|7|minor|true|false|Лучник|25|100|100|Киото|3|southeast:3|Лучник|2",
                     "CAMPSEEN|Киото|5|southwest:3,west:2", "MILOK|ok"])
    game = civ6_game.Civ6Game(link=link)
    game.world = world_with_gandhi
    view = game.military_view(0)
    assert view["your_units_and_where_they_stand"] == ["Строитель: in Киото (2 of them)",
                                                       "Лучник (strength 25, 60/100 health): 2 tiles north of Киото"]
    assert view["armed_units_you_see_near_your_cities"] == [
        "an unmet civ's Воин (strength 20): 4 tiles east of Киото; your nearest armed unit, Лучник, is 5 tiles from it",
        "the city-state Кабул's Лучник (strength 25): 3 tiles southeast of Киото; your nearest armed unit, Лучник, "
        "is 2 tiles from it"]
    assert view["barbarian_camps_you_have_found"] == ["a barbarian camp 5 tiles southwest of Киото"]
    assert link.sent[0][0].startswith("local ME, NEAR, CAMPS = 0, 5, 6\n") and link.sent[0][1] is False
    with pytest.raises(civ6_game.GameNotReady):
        civ6_game.Civ6Game(link=StubLink(["MILOK|none"])).military_view(0)


@pytest.mark.parametrize("way, side", [("northeast:1", "northeast"), ("northeast:1,northwest:1", "north"),
                                       ("east:2,northeast:1", "east"), ("southeast:2,southwest:2", "south"),
                                       ("west:3", "west"), ("", "")])
def test_a_walk_on_the_hex_map_is_one_compass_point(way, side):
    assert civ6_game.compass(way) == side


class ArmyGame(FairGame):
    def __init__(self, army=None):
        super().__init__()
        self.army = army

    def snapshot(self, viewer):
        snap = super().snapshot(viewer)
        snap["you"] = {"id": 0, "your_army": "1 Warrior", "barbarians_near_you": ["1 barbarian unit next to Осака",
                                                                                  "a barbarian camp 4 tiles from Киото"]}
        return snap

    def military_view(self, viewer):
        if self.army is None:
            raise civ6_game.GameNotReady("busy")
        return self.army


def test_the_advisor_sees_where_your_units_stand_and_only_the_barbarians_you_see():
    army = {"your_units_and_where_they_stand": ["Воин (strength 20): 1 tile northeast of Осака"],
            "armed_units_you_see_near_your_cities": ["a barbarian Воин (strength 20): 2 tiles west of Осака; your "
                                                     "nearest armed unit, Воин, is 3 tiles from it"]}
    ctx = Advisor(SimpleNamespace(name="test")).context(fair_council(game=ArmyGame(army)))
    assert ctx["you"]["your_units_and_where_they_stand"] == army["your_units_and_where_they_stand"]
    assert ctx["you"]["armed_units_you_see_near_your_cities"] == army["armed_units_you_see_near_your_cities"]
    assert "barbarians_near_you" not in ctx["you"] and ctx["you"]["your_army"] == "1 Warrior"
    busy = Advisor(SimpleNamespace(name="test")).context(fair_council(game=ArmyGame(None)))
    assert "barbarians_near_you" not in busy["you"]   # counted through the fog: never, even when the read fails


def test_the_advisor_is_told_to_look_at_your_units_before_advising_a_guard():
    prompt = Advisor(SimpleNamespace(name="test"))._prompt(fair_council(game=ArmyGame({})), "Advise.")
    assert "you.your_units_and_where_they_stand" in prompt


def test_what_the_advisor_knows_can_be_read():
    from civ_council.web import Server
    srv = Server(build(make_parser().parse_args([])))
    view = srv.advisor_view()
    assert view["ok"] and "you" in view["briefing"] and "leaders_you_have_met" in view["briefing"]
    json.dumps(view)


# ---- the turn's picks: read when your turn begins, dropped once it's over -----------------------------------
class TurnGame(FairGame):
    """FairGame whose turn_now answers from a list, call by call (the last answer repeats)."""

    def __init__(self, *answers):
        super().__init__()
        self.answers = list(answers)

    def turn_now(self):
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


def picks_council(*answers, client=None):
    council = fair_council(game=TurnGame(*answers))
    council.game.notify = lambda *a: True
    council.advisor = Advisor(client or PicksClient())
    return council


def test_picks_are_labelled_with_the_turn_they_were_read_for():
    council = picks_council((37, True))
    assert council.advisor_picks(37)
    assert [e["turn"] for e in council.entries if e["kind"] == "picks"] == [37]   # the game's cache still says 30


def test_picks_for_a_turn_you_ended_meanwhile_are_dropped():
    for later in ((38, True), (37, False)):   # the next turn began, or you pressed End Turn while it thought
        council = picks_council((37, True), later)
        assert council.advisor_picks(37) is None
        assert not [e for e in council.entries if e["kind"] == "picks"]


def test_picks_for_a_turn_already_over_arent_even_asked_for():
    calls = []

    class Counting(PicksClient):
        def complete(self, *a, **kw):
            calls.append(1)
            return super().complete(*a, **kw)
    council = picks_council((38, True), client=Counting())
    assert council.advisor_picks(37) is None and calls == []   # turn 38's picks are on their way instead


def test_without_a_turn_the_picks_go_out_as_before():
    council = picks_council((99, False))   # the practice world and a button press: no turn to check
    assert council.advisor_picks()



# ---- city sites: the civs on their continent, only as far as you know them -----------------------------------
class SitesGame(FairGame):
    def __init__(self, seen=True):
        super().__init__()
        self.seen = seen

    def seen_by(self, viewer):
        if not self.seen:
            raise RuntimeError("busy")
        return super().seen_by(viewer)

    def steering_options(self, viewer):
        return {"city_sites": [{"tile": 3626, "where": "5 tiles northeast of Фукуока", "continent": "Америка",
                                "other_civs_on_this_continent": ["Gandhi", "Peter the Great"]},
                               {"tile": 3700, "where": "3 tiles south of Киото",
                                "other_civs_on_this_continent": ["Peter the Great"],
                                "next_to_borders_of": ["Peter the Great", "a city-state"]}]}


def test_a_city_sites_neighbours_are_only_the_leaders_you_know():
    ctx = Advisor(SimpleNamespace(name="test")).context(fair_council(game=SitesGame()))
    sites = ctx["options"]["city_sites"]
    assert sites[0]["other_civs_on_this_continent"] == ["Gandhi"]   # met, and you've seen their Agra
    assert "other_civs_on_this_continent" not in sites[1]            # only Peter there: you've never met him
    assert sites[1]["next_to_borders_of"] == ["a city-state", "a civ you haven't met"]   # borders you see
    assert "Peter" not in json.dumps(ctx, ensure_ascii=False)
    blind = Advisor(SimpleNamespace(name="test")).context(fair_council(game=SitesGame(seen=False)))
    assert all("other_civs_on_this_continent" not in s for s in blind["options"]["city_sites"])   # can't tell: none


# ---- what cities can build, and saying "I can't see it" rather than guessing ---------------------------------
CAN_BUILD_WORLD = r"""
OUT = {}
print = function(s) OUT[#OUT + 1] = s end
local function rows(list) return function() local i = 0 return function() i = i + 1 return list[i] end end end
local NAMES = {LOC_CAMPUS = "Кампус", LOC_ENCAMPMENT = "Военный лагерь", LOC_CC = "Центр города", LOC_MONUMENT = "Монумент",
               LOC_PYRAMIDS = "Пирамиды", LOC_BAZAAR = "Базар", LOC_LIBRARY = "Библиотека", LOC_WARRIOR = "Воин",
               LOC_SETTLER = "Поселенец", LOC_MONK = "Монах", LOC_PROJECT = "Учения", LOC_KYOTO = "Киото"}
Locale = {Lookup = function(k) return NAMES[k] or k end}
MilitaryFormationTypes = {STANDARD_MILITARY_FORMATION = 0}
GameInfo = {
  Districts = rows({{Hash = 101, Index = 1, DistrictType = "DISTRICT_CAMPUS", Name = "LOC_CAMPUS"},
                    {Hash = 102, Index = 2, DistrictType = "DISTRICT_ENCAMPMENT", Name = "LOC_ENCAMPMENT"},
                    {Hash = 103, Index = 3, DistrictType = "DISTRICT_CITY_CENTER", Name = "LOC_CC"},
                    {Hash = 104, Index = 4, DistrictType = "DISTRICT_WONDER", Name = "LOC_W", InternalOnly = true}}),
  Buildings = rows({{Hash = 201, Name = "LOC_MONUMENT"}, {Hash = 202, Name = "LOC_PYRAMIDS", IsWonder = true},
                    {Hash = 203, Name = "LOC_BAZAAR", MustPurchase = true}, {Hash = 204, Name = "LOC_LIBRARY"}}),
  Units = rows({{Hash = 301, Name = "LOC_WARRIOR"}, {Hash = 302, Name = "LOC_SETTLER"},
                {Hash = 303, Name = "LOC_MONK", MustPurchase = true}}),
  Projects = rows({{Hash = 401, Name = "LOC_PROJECT"}}),
}
local CAN = {[102] = true, [103] = true, [104] = true, [201] = true, [202] = true, [203] = true, [301] = true,
             [302] = true, [303] = true, [401] = true}
local TURNS = {DISTRICT_ENCAMPMENT = 8, [201] = 5, [202] = 30, [301] = 3, [401] = 10}
local queue = {
  CanProduce = function(_, what, _) local h = type(what) == "table" and what.UnitType or what return CAN[h] == true end,
  GetTurnsLeft = function(_, what) return TURNS[what] end,
  GetCurrentProductionTypeHash = function() return 302 end,
}
local kyoto = {GetName = function() return "LOC_KYOTO" end, GetBuildQueue = function() return queue end,
               GetDistricts = function() return {HasDistrict = function(_, i) return i == 3 end} end}
Players = {[0] = {GetCities = function() return {Members = function()
  local done = false
  return function() if done then return nil end done = true return 1, kyoto end
end} end}}
"""


def test_reading_what_a_city_can_build_as_civs_production_panel_does():
    lua51 = pytest.importorskip("lupa.lua51")
    L = lua51.LuaRuntime()
    L.execute(CAN_BUILD_WORLD)
    L.execute("local ME = 0\n" + civ6_game.CAN_BUILD_LUA)
    out = L.eval("OUT")
    lines = [out[i] for i in range(1, len(out) + 1)]
    assert lines == ["CB|Киото|district|Военный лагерь|8", "CB|Киото|building|Монумент|5", "CB|Киото|wonder|Пирамиды|30",
                     "CB|Киото|unit|Воин|3", "CB|Киото|project|Учения|10", "CBOK|ok"]
    built = civ6_game.Civ6Game(link=StubLink(lines)).city_options(0)
    assert built == {"Киото": {"districts": ["Военный лагерь (8 turns)"], "buildings": ["Монумент (5 turns)"],
                               "wonders": ["Пирамиды (30 turns)"], "units": ["Воин (3 turns)"],
                               "projects": ["Учения (10 turns)"]}}
    with pytest.raises(civ6_game.GameNotReady):
        civ6_game.Civ6Game(link=StubLink([])).city_options(0)


class BusyGame(FairGame):
    """The game mid-turn: the big read fails; the light one and the cities' lists may still come."""

    def __init__(self, can_build=True):
        super().__init__()
        self.can_build = can_build

    def steering_options(self, viewer):
        raise civ6_game.GameNotReady("busy")

    def research_options(self, viewer):
        return {"researching": "TECH_IRON_WORKING", "can_research": {"TECH_WRITING": "Письменность"},
                "studying": None, "can_study": {}}

    def city_options(self, viewer):
        if not self.can_build:
            raise civ6_game.GameNotReady("busy")
        return {"Киото": {"districts": ["Военный лагерь (8 turns)"]}}


def test_the_advisor_sees_what_cities_can_build_and_says_what_it_couldnt_read():
    ctx = Advisor(SimpleNamespace(name="test")).context(fair_council(game=BusyGame()))
    assert ctx["what_your_cities_can_build_now"] == {"Киото": {"districts": ["Военный лагерь (8 turns)"]}}
    assert ctx["options"]["can_research"] == {"TECH_WRITING": "Письменность"}   # from the light read
    assert ctx["could_not_read_this_time"] == ["city sites, trade options, envoys and government"]
    blind = Advisor(SimpleNamespace(name="test")).context(fair_council(game=BusyGame(can_build=False)))
    assert "what your cities can build" in blind["could_not_read_this_time"]
    assert "what_your_cities_can_build_now" not in blind


def test_the_advisor_is_told_to_say_only_what_its_lists_show():
    prompt = Advisor(SimpleNamespace(name="test"))._prompt(fair_council(game=BusyGame()), "Answer.")
    assert "what_your_cities_can_build_now" in prompt and "could_not_read_this_time" in prompt
    assert "agree only if they show it" in prompt


def test_the_new_reads_compile():
    lua51 = pytest.importorskip("lupa.lua51")
    lua51.LuaRuntime().execute("local f = function()\nlocal ME = 0\n" + civ6_game.CAN_BUILD_LUA + "\nend")


# ---- governments: as Civ's government screen shows them, and the advisor's say on them ---------------------
GOV_WORLD = r"""
OUT = {}
print = function(s) OUT[#OUT + 1] = s end
local function rows(list) return function() local i = 0 return function() i = i + 1 return list[i] end end end
local NAMES = {LOC_CHIEF = "Вождество", LOC_OLIG = "Олигархия", LOC_AUTO = "Автократия", LOC_REP = "Классическая республика",
               LOC_OLIG_BONUS = "+4 к силе ближнего боя", LOC_OLIG_GROW = "+опыт"}
Locale = {Lookup = function(k) return NAMES[k] or k end}
local GOVS = {{Index = 0, Hash = 10, GovernmentType = "GOVERNMENT_CHIEFDOM", Name = "LOC_CHIEF", InherentBonusDesc = "", AccumulatedBonusShortDesc = ""},
              {Index = 1, Hash = 11, GovernmentType = "GOVERNMENT_OLIGARCHY", Name = "LOC_OLIG", InherentBonusDesc = "LOC_OLIG_BONUS", AccumulatedBonusShortDesc = "LOC_OLIG_GROW"},
              {Index = 2, Hash = 12, GovernmentType = "GOVERNMENT_MONARCHY", Name = "LOC_MON", InherentBonusDesc = "", AccumulatedBonusShortDesc = ""}}
GameInfo = {Governments = setmetatable({}, {__call = rows(GOVS), __index = function(_, i) return GOVS[i + 1] end}),
            Government_SlotCounts = rows({{GovernmentType = "GOVERNMENT_CHIEFDOM", GovernmentSlotType = "SLOT_MILITARY", NumSlots = 1},
                                          {GovernmentType = "GOVERNMENT_CHIEFDOM", GovernmentSlotType = "SLOT_ECONOMIC", NumSlots = 1},
                                          {GovernmentType = "GOVERNMENT_OLIGARCHY", GovernmentSlotType = "SLOT_MILITARY", NumSlots = 2},
                                          {GovernmentType = "GOVERNMENT_OLIGARCHY", GovernmentSlotType = "SLOT_ECONOMIC", NumSlots = 1},
                                          {GovernmentType = "GOVERNMENT_OLIGARCHY", GovernmentSlotType = "SLOT_WILDCARD", NumSlots = 1}})}
local culture = {GetCurrentGovernment = function() return 0 end, CanChangeGovernmentAtAll = function() return true end,
                 GovernmentChangeMade = function() return false end, CivicCompletedThisTurn = function() return true end,
                 IsGovernmentUnlocked = function(_, h) return h == 10 or h == 11 end}
Players = {[0] = {GetCulture = function() return culture end}}
"""


def test_reading_your_governments_as_civs_screen_shows_them():
    lua51 = pytest.importorskip("lupa.lua51")
    L = lua51.LuaRuntime()
    L.execute(GOV_WORLD)
    L.execute("local ME = 0\n" + civ6_game.GOVERNMENT_LUA)
    out = L.eval("OUT")
    lines = [out[i] for i in range(1, len(out) + 1)]
    gov = civ6_game.Civ6Game(link=StubLink(lines)).government_options(0)
    assert gov["current"] == "Вождество" and gov["current_type"] == "GOVERNMENT_CHIEFDOM"
    assert gov["can_change_now"].startswith("yes, this turn")
    assert gov["governments"] == [
        {"type": "GOVERNMENT_CHIEFDOM", "name": "Вождество", "policy_slots": {"military": 1, "economic": 1}, "bonus": ""},
        {"type": "GOVERNMENT_OLIGARCHY", "name": "Олигархия", "policy_slots": {"military": 2, "economic": 1, "wildcard": 1},
         "bonus": "+4 к силе ближнего боя", "grows_with_time": "+опыт"}]   # Monarchy isn't unlocked
    L.execute("OUT = {}; culture_completed = false")
    L.execute('Players[0]:GetCulture().CivicCompletedThisTurn = function() return false end')
    L.execute("local ME = 0\n" + civ6_game.GOVERNMENT_LUA)
    out = L.eval("OUT")
    later = civ6_game.Civ6Game(link=StubLink([out[i] for i in range(1, len(out) + 1)])).government_options(0)
    assert later["can_change_now"].startswith("no")                         # only on a turn a civic completes


class GovGame(FairGame):
    def __init__(self, can=True):
        super().__init__()
        self.can = can

    def government_options(self, viewer):
        return {"current": "Вождество", "current_type": "GOVERNMENT_CHIEFDOM",
                "can_change_now": "yes, this turn (a civic just completed); free" if self.can else "no: only on a turn",
                "governments": [{"type": "GOVERNMENT_CHIEFDOM", "name": "Вождество"},
                                {"type": "GOVERNMENT_OLIGARCHY", "name": "Олигархия"}]}

    def policies(self, viewer):
        return {"changing_cards_now": "yes, free this turn (a civic just completed)" if self.can else "no"}


class GovClient:
    name = "claude-code:sonnet"

    def __init__(self, pick):
        self.pick = pick

    def complete(self, system, messages, max_tokens=1200):
        return json.dumps({"headline": "Пора менять правление.", "government": {"pick": self.pick, "why": "больше слотов"},
                           "policies": ["Агоге (военная)", "Городское планирование (экономическая)"]})


@pytest.mark.parametrize("pick, want", [
    ("GOVERNMENT_OLIGARCHY", {"pick": "GOVERNMENT_OLIGARCHY", "name": "Олигархия", "why": "больше слотов"}),
    ("Олигархия", {"pick": "GOVERNMENT_OLIGARCHY", "name": "Олигархия", "why": "больше слотов"}),   # by its name
    ("KEEP", {"keep": True, "name": "Вождество", "why": "больше слотов"}),
    ("GOVERNMENT_DEMOCRACY", None),                                                        # not one you have
])
def test_the_advisor_says_whether_to_change_government(pick, want):
    council = fair_council(game=GovGame())
    picks = Advisor(GovClient(pick)).picks(council)
    assert picks.get("government") == want
    assert picks["policies"] == ["Агоге (военная)", "Городское планирование (экономическая)"]


def test_no_government_advice_on_a_turn_it_cant_change():
    picks = Advisor(GovClient("GOVERNMENT_OLIGARCHY")).picks(fair_council(game=GovGame(can=False)))
    assert "government" not in picks and "policies" not in picks


def test_the_turn_card_is_asked_for_without_extended_thinking():
    """With "alwaysThinkingEnabled" in Claude Code's settings the card took ~54 s and 4000 tokens; 16 s without."""
    from civ_council.llm import ClaudeCodeClient
    client = ClaudeCodeClient("sonnet", binary="claude")
    assert "--settings" not in client._cmd("system.txt")              # the leaders and chat: as your settings say
    adv = Advisor(client)
    assert adv.client is client and adv.card_client.model == "sonnet" and adv.card_client.think is False
    assert adv.card_client._cmd("system.txt")[-2:] == ["--settings", '{"alwaysThinkingEnabled": false}']
    assert Advisor(SimpleNamespace(name="test")).card_client.name == "test"   # other clients: as they are
