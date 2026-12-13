"""Your negotiations: Civ's delegation and embassy as offers the leaders answer, by Civ's rules."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import civ6_game as cg  # noqa: E402
from test_civ6_game import make_game  # noqa: E402

from civ_council.agent import LeaderAgent  # noqa: E402
from civ_council.cli import build, make_parser  # noqa: E402
from civ_council.council import Council  # noqa: E402
from civ_council.llm import ScriptedClient  # noqa: E402
from civ_council.personas import persona_for  # noqa: E402
from civ_council.web import Server  # noqa: E402


# ---- the practice world -------------------------------------------------------------------------------
def demo():
    c = build(make_parser().parse_args([]))
    return c, next(iter(c.agents))


def test_a_delegation_is_an_offer_and_costs_gold_only_once_accepted():
    c, them = demo()
    me = c.game.civ(c.human_id)
    gold = me.gold
    res, responders = c.offer_access(them, "send_delegation")
    assert res.ok and responders == [them] and me.gold == gold          # offered, not paid
    asked = [e for e in c.entries if e.get("channel") == them and e.get("sender") == c.human_id]
    assert asked[-1]["text"].startswith(f"🤝 Delegation offer #{res.proposal_id}")
    again, _ = c.offer_access(them, "send_delegation")
    assert not again.ok and "already pending" in again.message
    assert c.game.resolve_proposal(res.proposal_id, them, True).ok
    assert me.gold == gold - 25 and c.game.access(c.human_id)["delegations_at"] == [them]
    once_more, _ = c.offer_access(them, "send_delegation")
    assert not once_more.ok and once_more.message == "you already have a delegation there"


def test_a_refused_embassy_costs_nothing():
    c, them = demo()
    gold = c.game.civ(c.human_id).gold
    res, _ = c.offer_access(them, "open_embassy")
    assert res.ok
    assert "rejected" in c.game.resolve_proposal(res.proposal_id, them, False).message
    assert c.game.civ(c.human_id).gold == gold and c.game.access(c.human_id)["embassies_at"] == []


def test_no_delegations_at_war_or_to_strangers():
    c, them = demo()
    c.game.apply(c.human_id, {"type": "declare_war", "target": them})
    res, responders = c.offer_access(them, "send_delegation")
    assert not res.ok and res.message == "not while at war" and responders == []
    assert not c.offer_access(c.human_id, "send_delegation")[0].ok      # not an AI leader
    assert not c.offer_access(them, "send_gifts")[0].ok


def test_the_page_and_the_window_offer_it_through_act():
    c, them = demo()
    srv = Server(c)
    assert srv.handle("/api/act", {"type": "send_delegation", "target": them})["ok"]
    assert any(str(e.get("text", "")).startswith("🤝 Delegation offer") for e in c.entries)
    st = srv.state(0)
    assert st["diplomatic_service"] is False
    assert all(x["access"] == {"delegation": False, "embassy": False} for x in st["leaders"])
    refused = srv.handle("/api/act", {"type": "send_delegation", "target": them})
    assert refused == {"ok": False, "error": refused["error"]} and "already" in refused["error"]


# ---- the real game, through the bridge ----------------------------------------------------------------
def test_the_bridge_checks_civs_rules_first_and_pays_when_they_accept():
    g, link = make_game()
    res = g.apply(0, {"type": "send_delegation", "target": 1})
    assert res.ok and "(proposal #" in res.message and "25 gold if accepted" in res.message
    assert "local P, B, CHECK = 0, 1, true\n" in link.calls[-1]   # only whether it could be sent
    link.calls.clear()
    done = g.resolve_proposal(res.proposal_id, 1, True)
    assert done.ok and done.message == "Elizabeth I of England sent a delegation to Pedro II of Brazil."
    sent = [x for x in link.calls if "SetHasDelegationAt" in x]
    assert sent and sent[-1].startswith("local P, B = 0, 1\n")    # now for real


def test_the_bridge_passes_on_civs_refusal():
    g, link = make_game()
    link.replies["delegation"] = "RES|no|a delegation costs 25 gold"
    res = g.apply(0, {"type": "send_delegation", "target": 1})
    assert not res.ok and res.message == "a delegation costs 25 gold"
    assert g.pending_proposals(1) == []


def test_a_leader_answers_your_delegation_in_your_chat():
    g, link = make_game()
    offer = {}

    def reply(system, messages):
        return json.dumps({"proposal_responses": [{"id": offer["id"], "accept": True}],
                           "messages": [{"to": 0, "text": "Welcome, envoys."}]})
    agents = {1: LeaderAgent(1, persona_for("LEADER_PEDRO", "Pedro II", "Brazil"), ScriptedClient(reply))}
    c = Council(g, agents, human_id=0, summarize_after=0)
    res, responders = c.offer_access(1, "send_delegation")
    offer["id"] = res.proposal_id
    assert responders == [1]
    c.answer(responders)
    mine = [e for e in c.entries if e["channel"] == 1]
    said = [e for e in mine if e["kind"] == "treaty"]
    assert said[-1]["text"] == f"Pedro II accepted your delegation (proposal #{offer['id']})."   # in your chat with him


class AccessLink:
    def __init__(self, lines):
        self.lines, self.sent = lines, []

    def run(self, lua, ui=False):
        self.sent.append(lua)
        return self.lines


def test_reading_your_delegations_and_embassies_is_kept_a_few_seconds():
    link = AccessLink(["ACC|true", "ACCAT|1|true|false", "ACCAT|2|false|true"])
    g = cg.Civ6Game(link=link)
    assert g.access(0) == {"diplomatic_service": True, "delegations_at": [1], "embassies_at": [2],
                           "delegations_from": [], "embassies_from": []}
    g.access(0)
    assert len(link.sent) == 1 and link.sent[0].startswith("local P = 0\n")
    with pytest.raises(cg.GameNotReady):
        cg.Civ6Game(link=AccessLink([])).access(0)


# ---- Civ's rules in the Lua itself ---------------------------------------------------------------------
LUA_WORLD = r"""
GOLD, HAS_DS, SENT, OUT = 100, false, {}, {}
print = function(s) OUT[#OUT + 1] = s end
GameInfo = { Civics = { CIVIC_DIPLOMATIC_SERVICE = { Index = 9 } } }
local diplo = { HasMet = function() return true end, IsAtWarWith = function() return false end,
  HasDelegationAt = function() return false end, HasEmbassyAt = function() return false end,
  SetHasDelegationAt = function(_, b) SENT[#SENT + 1] = "delegation " .. b end,
  SetHasEmbassyAt = function(_, b) SENT[#SENT + 1] = "embassy " .. b end }
Players = { [0] = {
  GetDiplomacy = function() return diplo end,
  GetCulture = function() return { HasCivic = function(_, i) return HAS_DS and i == 9 end } end,
  GetTreasury = function() return { GetGoldBalance = function() return GOLD end,
                                    ChangeGoldBalance = function(_, n) GOLD = GOLD + n end } end } }
"""


def run_lua(chunk: str, prefix: str, ds: bool = False):
    lua51 = pytest.importorskip("lupa.lua51")
    L = lua51.LuaRuntime()
    L.execute(LUA_WORLD)
    L.execute(f"HAS_DS = {'true' if ds else 'false'}")
    L.execute(prefix + chunk)
    out = L.eval("OUT")
    sent = L.eval("SENT")
    return ([out[i] for i in range(1, len(out) + 1)], [sent[i] for i in range(1, len(sent) + 1)], L.eval("GOLD"))


def test_checking_a_delegation_costs_nothing_and_sending_it_does():
    assert run_lua(cg.DELEGATION_LUA, "local P, B, CHECK = 0, 1, true\n") == (["RES|ok|a delegation can be sent"], [], 100)
    assert run_lua(cg.DELEGATION_LUA, "local P, B = 0, 1\n") == (["RES|ok|delegation sent (25 gold)"], ["delegation 1"], 75)


def test_after_diplomatic_service_its_an_embassy_not_a_delegation():
    out, sent, gold = run_lua(cg.DELEGATION_LUA, "local P, B, CHECK = 0, 1, true\n", ds=True)
    assert out[0].startswith("RES|no|with the Diplomatic Service civic") and gold == 100
    assert run_lua(cg.EMBASSY_LUA, "local P, B, CHECK = 0, 1, true\n", ds=True)[0] == ["RES|ok|an embassy can be opened"]
    assert run_lua(cg.EMBASSY_LUA, "local P, B = 0, 1\n", ds=True)[1:] == (["embassy 1"], 50)
    assert run_lua(cg.EMBASSY_LUA, "local P, B, CHECK = 0, 1, true\n")[0] == ["RES|no|embassies need the Diplomatic Service civic"]


def test_the_access_read_compiles():
    lua51 = pytest.importorskip("lupa.lua51")
    lua51.LuaRuntime().execute("local f = function()\nlocal P = 0\n" + cg.ACCESS_LUA + "\nend")


# ---- friendship, alliance, peace: offered in the leader's chat, answered there ------------------------------
def test_your_friendship_offer_is_answered_in_your_chat_with_them():
    g, link = make_game()
    offer = {}

    def reply(system, messages):
        return json.dumps({"proposal_responses": [{"id": offer["id"], "accept": True}],
                           "messages": [{"to": 0, "text": "Friends it is."}]})
    agents = {1: LeaderAgent(1, persona_for("LEADER_PEDRO", "Pedro II", "Brazil"), ScriptedClient(reply))}
    c = Council(g, agents, human_id=0, summarize_after=0)
    res, responders = c.offer_stance(1, "propose_friendship")
    offer["id"] = res.proposal_id
    assert res.ok and responders == [1]
    mine = [e for e in c.entries if e["channel"] == 1 and e["sender"] == 0]
    assert mine[-1]["text"] == f"🤝 I offer you friendship (proposal #{res.proposal_id})."
    again, _ = c.offer_stance(1, "propose_friendship")
    assert not again.ok and again.message == "that proposal is already pending"
    c.answer(responders)
    chat = [e["text"] for e in c.entries if e["channel"] == 1]
    assert f"Pedro II accepted your offer of friendship (proposal #{offer['id']})." in chat and "Friends it is." in chat
    assert not any("declared friends" in str(e["text"]) for e in c.entries if e["channel"] == "world")


def test_what_you_do_and_how_you_answer_shows_in_that_leaders_chat():
    c, them = demo()
    c.act({"type": "denounce", "target": them})
    assert c.entries[-1]["channel"] == them and "denounced" in c.entries[-1]["text"]
    res = c.game.apply(them, {"type": "propose_deal", "target": c.human_id, "give": {"gold": 5}, "ask": {"gold": 1}})
    c.respond(res.proposal_id, False)
    last = c.entries[-1]
    assert last["channel"] == them and last["kind"] == "declined"
    assert last["text"] == f"You declined {c.game.civ(them).leader}'s deal #{res.proposal_id}."


def test_the_page_and_the_window_offer_friendship_through_act_and_see_refusals():
    c, them = demo()
    srv = Server(c)
    assert srv.handle("/api/act", {"type": "propose_friendship", "target": them})["ok"]
    assert any(str(e.get("text", "")).startswith("🤝 I offer you friendship") for e in c.entries)
    assert srv.state(0)["my_offers"][-1]["kind"] == "propose_friendship"
    refused = srv.handle("/api/act", {"type": "propose_friendship", "target": them})
    assert refused == {"ok": False, "error": "that proposal is already pending"}



def test_outcomes_are_said_from_your_side_and_in_russian():
    from civ_council.words import localize
    g, link = make_game()
    answers = []

    def reply(system, messages):
        return json.dumps({"proposal_responses": [answers.pop(0)]})
    agents = {1: LeaderAgent(1, persona_for("LEADER_PEDRO", "Pedro II", "Brazil"), ScriptedClient(reply))}
    c = Council(g, agents, human_id=0, summarize_after=0)
    res, who = c.offer_deal(1, {"gold": 10}, {"gold": 5})
    answers.append({"id": res.proposal_id, "accept": True})
    c.answer(who)
    done = c.entries[-1]
    assert (done["kind"], done["text"]) == ("treaty", f"Deal #{res.proposal_id} done: you give 10 gold; Pedro II gives 5 gold.")
    assert localize(done["text"], "ru") == (f"Сделка #{res.proposal_id} заключена\n• Вы отдаёте: 10 золота\n"
                                            "• Pedro II отдаёт: 5 золота")
    res, who = c.offer_stance(1, "propose_friendship")
    answers.append({"id": res.proposal_id, "accept": False})
    c.answer(who)
    no = c.entries[-1]
    assert (no["kind"], no["text"]) == ("declined", f"Pedro II declined your offer of friendship (proposal #{res.proposal_id}).")
    assert localize(no["text"], "ru") == f"Pedro II отклоняет дружбу (предложение #{res.proposal_id})."


def test_names_keep_their_letters_at_the_start_of_a_line():
    c, them = demo()
    c.game.civ(them).leader = "педру II"
    g = c.create_group("Союз", [them])
    c.vote_out(c.human_id, g["id"], them, True)
    assert not any("ii" in str(e["text"]) for e in c.entries if e["channel"] == g["id"])


# ---- Civ's own AI kept out after a save loads; what's in force with each leader ------------------------
class HookLink:
    def __init__(self, hooked):
        self.hooked, self.sent = hooked, []

    def run(self, lua, ui=False):
        self.sent.append(lua)
        if lua == cg.QUIET_CHECK_LUA:
            return [f"HOOKED|{'true' if self.hooked else 'false'}"]
        return ["QUIET|true", "QD|80|1|MAKE_DEAL"]


def test_the_pop_up_hook_comes_back_at_once_after_a_save_loads():
    gone = cg.Civ6Game(link=HookLink(False))
    gone.keep_quiet_hook()
    assert "local QUIET, BLOCK = true, true" in gone.link.sent[1]   # put back with the current settings
    assert gone.take_quieted() == [(80, 1, "a trade offer")]       # and what slipped meanwhile is reported
    there = cg.Civ6Game(link=HookLink(True))
    there.keep_quiet_hook()
    assert len(there.link.sent) == 1                                # in place: nothing to do


def test_the_deals_in_force_with_each_leader():
    g, link = make_game()
    link.deals = ["DL|0|1|0|RESOURCES|RESOURCE_IVORY|1|78", "DL|0|1|1|RESOURCES|RESOURCE_SPICES|1|78",
                  "DL|0|1|0|GOLD|PER_TURN|5|78", "DL|0|1|1|AGREEMENTS|OPEN_BORDERS|0|78", "DL|1|2|1|GOLD|PER_TURN|3|80"]
    deals = g.deals_of(0)
    assert list(deals) == [1]                                       # only yours
    assert {(d["from_me"], d["kind"], d.get("name"), d["amount"], d["ends_in"]) for d in deals[1]} == {
        (True, "resource", "Ivory", 1, 18), (False, "resource", "Spices", 1, 18),
        (True, "gold_per_turn", None, 5, 18), (False, "open_borders", None, 0, 18)}


def test_the_window_gets_whats_in_force_with_each_leader():
    c, them = demo()
    srv = Server(c)
    c.offer_access(them, "send_delegation")
    p = c.game.pending_proposals(them)[-1]
    c.game.resolve_proposal(p.id, them, True)
    res, _ = c.human_offer_pact(them, "Граница", "Не селиться за рекой", 10)
    ties = next(x for x in srv.state(0)["leaders"] if x["id"] == them)["ties"]
    assert ties["my_delegation"] is True and ties["their_embassy"] is False and ties["deals"] == []
    assert ties["pacts"] == [{"title": "Граница", "terms": "Не селиться за рекой", "status": "offered", "mine": True}]
