"""Next Turn waits for the council: while its leaders or your advisor still think about your turn, Civ's
Next Turn button says so and the turn doesn't end (mod/CivCouncil/UI/ActionPanel_CivCouncil.lua).

The council says it is thinking (web.py state), the game window learns it (CivCouncil.lua: Gate) and the
Action Panel asks the window before the turn ends. Each step is tested here; the Lua in a real Lua 5.1
(lupa, skipped when it isn't installed) with stand-ins for Civ's own panel.
"""
import threading
from pathlib import Path

import pytest

from bridge import civ6_game as cg
from civ_council import game_window as gw
from tests.test_game_window import LuaGame, demo_server, payload

PANEL_LUA = Path(__file__).resolve().parents[1] / "mod" / "CivCouncil" / "UI" / "ActionPanel_CivCouncil.lua"
MODINFO = Path(__file__).resolve().parents[1] / "mod" / "CivCouncil" / "CivCouncil.modinfo"

GAME = r"""
TURN_NOW = 5
Game = { GetCurrentGameTurn = function() return TURN_NOW end }
RAISED = {}
LuaEvents = setmetatable({}, { __index = function(t, name)
  local ev = { fns = {} }
  ev.Add = function(fn) table.insert(ev.fns, fn) end
  setmetatable(ev, { __call = function(self, ...)
    RAISED[#RAISED + 1] = { name, ... }
    for _, fn in ipairs(self.fns) do fn(...) end
  end })
  rawset(t, name, ev)
  return ev
end })
"""


def gate(game) -> str:
    """What the window tells Next Turn: "words|tooltip" while it holds the turn, "" when it doesn't."""
    return game.ev("table.concat({ExposedMembers.CivCouncil.Gate()}, '|')")


def raised(game) -> list:
    return [game.ev(f"RAISED[{i}][2]") for i in range(1, int(game.ev("#RAISED")) + 1)]


# ---- the council ------------------------------------------------------------------------------------
def test_the_council_says_when_its_leaders_or_advisor_are_at_work():
    srv = demo_server()
    st = srv.state(0)
    assert st["thinking"] is False and st["seen_turn"] is None   # the demo has no turn watcher
    try:
        srv.pending = 1                                           # the leaders' turn, an answer to you
        assert srv.state(0)["thinking"] is True
        srv.pending, srv.advisor_pending = 0, 1                   # your advisor's card for this turn
        assert srv.state(0)["thinking"] is True
    finally:
        srv.pending = srv.advisor_pending = 0
    view = gw.window_view({**st, "thinking": True, "seen_turn": 12})
    assert view["thinking"] is True and view["seen_turn"] == 12
    assert "seen_turn" not in gw.window_view(st)


def test_a_turn_is_marked_seen_once_the_council_has_its_work_for_it():
    """The window holds Next Turn until the council has seen your turn begin: marked only after the council
    queued its work for it, so there's no moment where the turn looks seen and the council idle."""
    turns = iter(["NOW|5|true", "NOW|6|true"])

    class Link:
        def run(self, lua, ui=False):
            return [next(turns)] if lua == cg.TURN_LUA else []

    g = cg.Civ6Game(link=Link())
    g.keep_quiet_hook = lambda: None
    stop, marked = threading.Event(), []

    def on_new_turn(turn):
        marked.append((turn, g.seen_turn))
        stop.set()

    g.wait_for_turns(on_new_turn, stop=stop, poll=0)
    assert marked == [(6, 5)]   # turn 5 was seen on start (no thinking for it); 6 only after its work is queued
    assert g.seen_turn == 6


# ---- the game window --------------------------------------------------------------------------------
def test_the_window_holds_next_turn_while_the_council_thinks():
    game = LuaGame("ru_RU")
    game.ex(GAME)
    assert gate(game) == ""   # Civ Council hasn't spoken: the button is Civ's own
    game.deliver(payload(thinking=True, seen_turn=5, status={"kind": "many", "n": 3},
                         advisor_status={"kind": "advisor_thinking"}))
    assert gate(game) == "Совет думает…|Лидеры думают: 3[NEWLINE]Советник думает…"
    assert raised(game) == [True]
    game.deliver(payload(reset=False, rev=2, thinking=False, status={}, advisor_status={}))
    assert gate(game) == ""
    assert raised(game) == [True, False]


def test_a_new_turn_waits_until_the_council_has_seen_it():
    game = LuaGame("ru_RU")
    game.ex(GAME)
    game.deliver(payload(thinking=False, seen_turn=5))
    assert gate(game) == ""
    game.ex("TURN_NOW = 6")   # you ended turn 5: turn 6 begins before the council's watcher sees it
    assert gate(game) == "Совет думает…|Совет читает новый ход…"
    game.tick(0.6)
    assert raised(game)[-1] is True
    game.deliver(payload(reset=False, rev=2, thinking=True, seen_turn=6))
    assert gate(game) == "Совет думает…"
    game.deliver(payload(reset=False, rev=3, thinking=False, seen_turn=6))
    assert gate(game) == "" and raised(game)[-1] is False


def test_next_turn_is_yours_again_when_the_council_stops_answering():
    game = LuaGame("ru_RU")
    game.ex(GAME)
    game.deliver(payload(thinking=True, seen_turn=5))
    assert gate(game) == "Совет думает…"
    game.tick(4)
    assert gate(game) == "Совет думает…"
    game.tick(3)   # nothing from Civ Council for 7 s: it isn't running (crashed, quit)
    assert gate(game) == ""
    assert raised(game)[-1] is False


def test_the_window_learns_from_the_council_that_it_is_done():
    srv = demo_server()
    game = LuaGame("ru_RU")
    game.ex(GAME)
    win = gw.GameWindow(srv, game)
    try:
        srv.pending = 1
        win.step(now=100)
        assert gate(game).startswith("Совет думает…")
        srv.pending = 0
        win.step(now=103)
        assert gate(game) == ""
    finally:
        srv.pending = 0


# ---- Civ's Next Turn button ---------------------------------------------------------------------------
PANEL = r"""
CALLS = {}
local function call(what) CALLS[#CALLS + 1] = what end
local function Control()
  local c = { text = "", disabled = false }
  function c:SetText(t) self.text = t end
  function c:SetToolTipString(t) self.tip = t end
  function c:SetDisabled(d) self.disabled = d end
  return c
end
Controls = { EndTurnText = Control(), EndTurnButton = Control(), EndTurnButtonLabel = Control() }
INCLUDED = {}
-- Civ's own Action Panel, as far as the replacement uses it
function include(name)
  INCLUDED[#INCLUDED + 1] = name
  function DoEndTurn(blocker) call("end turn " .. tostring(blocker)) end
  function OnRefresh()
    call("refresh")
    Controls.EndTurnText:SetText("Следующий ход")
    Controls.EndTurnButton:SetToolTipString("Завершить ход")
    Controls.EndTurnButton:SetDisabled(false)
    Controls.EndTurnButtonLabel:SetDisabled(false)
  end
  function AllowAutoEndTurn_Expansion() return true end
  function LateInitialize() call("late initialize") end
  function CheckUnitsHaveMovesState() return UNITS_HAVE_MOVES == true end
  function CheckCityRangeAttackState() return false end
  function SetEndTurnFlashing(state) FLASHING = state end
  function CheckAutoEndTurn(blocker) call("auto end turn") end
end
ACTIVE = { ["4873eb62-8ccc-4574-b784-dda455e74e68"] = true }   -- Gathering Storm
Modding = { IsModActive = function(id) return ACTIVE[id] == true end }
Game = { GetLocalPlayer = function() return 0 end }
Players = { [0] = { IsTurnActive = function() return true end, IsTurnActiveComplete = function() return true end,
                    IsAlive = function() return true end } }
EndTurnBlockingTypes = { NO_ENDTURN_BLOCKING = -1 }
BLOCKER = -1
NotificationManager = { GetFirstEndTurnBlocking = function() return BLOCKER end }
UI = { IsProcessingMessages = function() return false end }
REFRESHES = 0
ContextPtr = { RequestRefresh = function(self) REFRESHES = REFRESHES + 1 end,
               SetRefreshHandler = function(self, fn) REFRESH_HANDLER = fn end }
LISTENERS = {}
LuaEvents = { CivCouncil_Gate = { Add = function(fn) LISTENERS[#LISTENERS + 1] = fn end } }
-- the game window's answer (CivCouncil.lua)
HOLD = nil
ExposedMembers = { CivCouncil = { Gate = function() if HOLD then return HOLD, "Лидеры думают: 3" end end } }
"""


class Panel:
    def __init__(self, before: str = ""):
        lua51 = pytest.importorskip("lupa.lua51")
        self.L = lua51.LuaRuntime()
        self.L.execute(PANEL + before)
        self.L.execute(PANEL_LUA.read_text(encoding="utf-8"))
        self.L.execute("LateInitialize()")

    def ex(self, code):
        self.L.execute(code)

    def ev(self, expr):
        return self.L.eval(expr)

    def calls(self):
        out = [self.ev(f"CALLS[{i}]") for i in range(1, int(self.ev("#CALLS")) + 1)]
        self.ex("CALLS = {}")
        return out


def test_the_panel_of_the_expansion_in_play_is_underneath():
    assert Panel().ev("INCLUDED[1]") == "ActionPanel_Expansion2.lua"
    rise = 'ACTIVE = { ["1B28771A-C749-434B-9053-D1380C553DE9"] = true }'
    assert Panel(rise).ev("INCLUDED[1]") == "ActionPanel_Expansion1.lua"
    assert Panel("ACTIVE = {}").ev("INCLUDED[1]") == "ActionPanel.lua"
    p = Panel()
    assert p.calls() == ["late initialize"]                     # the expansion's own start, then ours
    assert p.ev("REFRESH_HANDLER == OnRefresh") and int(p.ev("#LISTENERS")) == 1


def test_the_turn_doesnt_end_while_the_council_thinks():
    p = Panel()
    p.calls()
    p.ex('HOLD = "Совет думает…"')
    p.ex("DoEndTurn()")                                         # the button, Enter, the hotkey
    assert p.calls() == [] and int(p.ev("REFRESHES")) == 1
    p.ex("REFRESH_HANDLER()")
    assert p.ev("Controls.EndTurnText.text") == "Совет думает…"
    assert p.ev("Controls.EndTurnButton.tip") == "Лидеры думают: 3"
    assert p.ev("Controls.EndTurnButton.disabled") is True and p.ev("FLASHING") == 0
    assert p.ev("AllowAutoEndTurn_Expansion()") is False       # auto end turn waits too
    p.ex("HOLD = nil")
    p.calls()
    p.ex("LISTENERS[1](false)")                                 # the window: done thinking
    assert p.calls() == ["auto end turn"] and int(p.ev("REFRESHES")) == 2
    p.ex("REFRESH_HANDLER()")
    assert p.ev("Controls.EndTurnText.text") == "Следующий ход"
    assert p.ev("Controls.EndTurnButton.disabled") is False
    p.calls()
    p.ex("DoEndTurn()")
    assert p.calls() == ["end turn nil"]
    assert p.ev("AllowAutoEndTurn_Expansion()") is True


def test_civs_own_reasons_to_wait_come_first():
    p = Panel('HOLD = "Совет думает…"')
    p.calls()
    p.ex("BLOCKER = 7")                                         # a research to pick: Civ shows that one
    p.ex("DoEndTurn()")
    assert p.calls() == ["end turn nil"]
    p.ex("REFRESH_HANDLER()")
    assert p.ev("Controls.EndTurnText.text") == "Следующий ход" and p.ev("Controls.EndTurnButton.disabled") is False
    p.ex("BLOCKER = -1; UNITS_HAVE_MOVES = true")              # units with moves left: Civ selects the next one
    p.calls()
    p.ex("DoEndTurn()")
    assert p.calls() == ["end turn nil"]
    p.ex("UNITS_HAVE_MOVES = false")
    p.calls()
    p.ex("DoEndTurn(7)")                                        # a blocker's own button
    assert p.calls() == ["end turn 7"]


def test_without_the_window_the_button_is_civs_own():
    p = Panel("ExposedMembers = {}")
    p.calls()
    p.ex("DoEndTurn()")
    assert p.calls() == ["end turn nil"]
    p = Panel('ExposedMembers.CivCouncil.Gate = function() error("broken") end')
    p.calls()
    p.ex("DoEndTurn()")
    assert p.calls() == ["end turn nil"]


def test_the_mod_replaces_the_panel_in_civs_own_games_only():
    text = MODINFO.read_text(encoding="utf-8")
    assert "<LuaContext>ActionPanel</LuaContext>" in text and "<LuaReplace>UI/ActionPanel_CivCouncil.lua</LuaReplace>" in text
    assert "<RuleSetInUse>RULESET_STANDARD,RULESET_EXPANSION_1,RULESET_EXPANSION_2</RuleSetInUse>" in text
    assert text.count("<File>UI/ActionPanel_CivCouncil.lua</File>") == 2   # imported, and listed


def test_a_turn_that_began_while_civ_council_was_away_is_taken_on_start():
    """Restarted (or crashed) just as you ended a turn: the leaders take the turn found on start, if they took the
    turns before it, and Next Turn waits for them; a fresh game, or a turn they took already, isn't taken again."""
    turns = iter(["NOW|173|true"])

    class Link:
        def run(self, lua, ui=False):
            return [next(turns)] if lua == cg.TURN_LUA else []

    g = cg.Civ6Game(link=Link())
    g.keep_quiet_hook = lambda: None
    stop, first = threading.Event(), []

    def on_first(turn):
        first.append((turn, g.seen_turn))
        stop.set()

    g.wait_for_turns(lambda turn: None, stop=stop, poll=0, on_first=on_first)
    assert first == [(173, None)] and g.seen_turn == 173   # marked seen once its work is queued

    srv = demo_server()
    taken = []
    srv.new_game_turn = taken.append
    srv.c.turn_seconds = {}
    srv.first_turn(5)                      # a fresh game: nothing taken before, nothing to catch up
    srv.c.turn_seconds = {171: 182.0, 172: 218.0}
    srv.first_turn(172)                    # taken already
    srv.first_turn(173)                    # began while Civ Council was away
    assert taken == [173]


def test_the_turn_found_on_start_isnt_taken_while_the_ai_moves():
    turns = iter(["NOW|173|false", "NOW|174|true"])

    class Link:
        def run(self, lua, ui=False):
            return [next(turns)] if lua == cg.TURN_LUA else []

    g = cg.Civ6Game(link=Link())
    g.keep_quiet_hook = lambda: None
    stop, first, new = threading.Event(), [], []
    g.wait_for_turns(lambda turn: (new.append(turn), stop.set()), stop=stop, poll=0, on_first=first.append)
    assert first == [] and new == [174]    # not your move yet: the next turn comes the usual way


def test_the_window_is_asked_less_often_while_the_council_thinks():
    """The game has one channel: polls hold up the leaders' briefings. Still well under the window's 6 s
    "Civ Council isn't running", or Next Turn would be let go while the council thinks."""
    srv = demo_server()
    win = gw.GameWindow(srv, link=None)
    assert win.interval() == 1.0
    try:
        srv.pending = 1
        assert win.interval() == 2.5 < 6
        srv.pending, srv.advisor_pending = 0, 1
        assert win.interval() == 2.5
    finally:
        srv.pending = srv.advisor_pending = 0


def test_the_leaders_talk_among_themselves_isnt_waited_for():
    """After their turn (or an answer to you) the leaders answer each other on a worker of its own: Next Turn
    doesn't wait for it, and a new turn stops what's left (they read it in that turn)."""
    from civ_council.cli import build, make_parser
    c = build(make_parser().parse_args([]))
    queued = []
    c.background = queued.append
    c._inbox[2].append({"from_id": 1, "from": c.game.civ(1).leader, "to": "you", "text": "hello, neighbour"})
    c._settle_replies()
    assert len(queued) == 1 and c._inbox[2]          # handed on, not answered here
    queued[0]()
    assert c._inbox[2] == []                          # answered on the worker
    c._inbox[2].append({"from_id": 1, "from": c.game.civ(1).leader, "to": "you", "text": "and one more"})
    c._settle_replies()
    c.game.end_turn()                                 # a new turn begins before the worker gets to it
    queued[1]()
    assert c._inbox[2] != []                          # left for the turn: read there


def test_next_turn_waits_for_their_turn_and_their_answers_to_you_only():
    srv = demo_server()
    started, release = threading.Event(), threading.Event()

    def talk():   # the leaders still talking among themselves
        started.set()
        release.wait(5)

    srv.chatter_jobs.put(talk)
    assert started.wait(5)
    try:
        assert srv.state(0)["thinking"] is False
    finally:
        release.set()
