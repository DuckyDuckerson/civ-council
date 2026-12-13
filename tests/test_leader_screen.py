"""Civ's leader screen and Civ Council's hook that keeps it closed (bridge QUIET_LUA): it must never stay stuck.

Lua 5.1 (lupa, skipped when it isn't installed) runs the hook against a stand-in for Civ: its event system, the
leader screen (DiplomacyActionView.lua: the parts that open and close it, with Civ's own logic) and InGame's
bulk hide of the HUD. The engine is asynchronous: a closed session and a loaded leader come in later frames.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
import civ6_game as cg  # noqa: E402

CIV = r"""
PRINTED = {}
function print(...)
  local t = {}
  for i = 1, select("#", ...) do t[#t+1] = tostring(select(i, ...)) end
  PRINTED[#PRINTED+1] = table.concat(t, "\t")
end

-- Civ's events: E.Add(f), E.Remove(f); E(...) calls the handlers in the order they were added
local function event()
  local e = { handlers = {} }
  function e.Add(f) table.insert(e.handlers, f) end
  function e.Remove(f)
    for i, h in ipairs(e.handlers) do if h == f then table.remove(e.handlers, i) return end end
  end
  return setmetatable(e, { __call = function(self, ...)
    local now = {}
    for i, h in ipairs(self.handlers) do now[i] = h end
    for _, h in ipairs(now) do h(...) end
  end })
end
local function events()
  return setmetatable({}, { __index = function(t, k) local e = event() rawset(t, k, e) return e end })
end
Events, LuaEvents = events(), events()

-- The engine: what it does comes a frame later
QUEUE = {}
function Later(f) QUEUE[#QUEUE+1] = f end
function Frame() local q = QUEUE QUEUE = {} for _, f in ipairs(q) do f() end end

TURN = 101
Game = { GetLocalPlayer = function() return 0 end, GetCurrentGameTurn = function() return TURN end }
Players = setmetatable({}, { __index = function(_, id) return { IsMajor = function() return id >= 0 and id < 8 end } end })
CLOSED = {}
DiplomacyManager = {
  GetKeyName = function(k) return k end,   -- statements are passed by name here
  CloseSession = function(sid) CLOSED[#CLOSED+1] = sid Later(function() Events.DiplomacySessionClosed(sid) end) end,
}
SOUNDS = {}
UI = { PlaySound = function(s) SOUNDS[#SOUNDS+1] = s end,
       SetSoundStateValue = function(k, v) SOUNDS[#SOUNDS+1] = k .. "=" .. v end }

-- The 3D leader
LEADER = { loading = nil, shown = nil, hidden = 0 }
Events.ShowLeaderScreen = function(name) LEADER.loading = name end
Events.HideLeaderScreen = function() LEADER.hidden = LEADER.hidden + 1 LEADER.shown = nil end
function LeaderLoads()   -- the engine has the leader ready (it does even when the screen has closed meanwhile)
  LEADER.shown, LEADER.loading = LEADER.loading, nil
  Events.LeaderScreenFinishedLoading()
end

local function control(hidden)
  local c = { hidden = hidden }
  function c:IsHidden() return self.hidden end
  function c:SetHide(h)
    local was = self.hidden
    self.hidden = h
    if was ~= h and h and self.onHide then self.onHide() end
  end
  return c
end
SCREEN = control(true)
ContextPtr = { LookUpControl = function(_, path) if path == "/InGame/DiplomacyActionView" then return SCREEN end end }

-- InGame.lua: the HUD hidden under the leader screen (a count, never below 0) and the input context
BULK, INPUT = 0, 0
LuaEvents.DiplomacyActionView_HideIngameUI.Add(function() BULK = BULK + 1 INPUT = INPUT + 1 end)
LuaEvents.DiplomacyActionView_ShowIngameUI.Add(function() BULK = math.max(0, BULK - 1) INPUT = INPUT - 1 end)
LuaEvents.NaturalWonderPopup_Shown.Add(function() BULK = BULK + 1 end)
LuaEvents.NaturalWonderPopup_Closed.Add(function() BULK = math.max(0, BULK - 1) end)

-- DiplomacyActionView.lua, the parts that open and close it
OVERVIEW, CONVERSATION, CINEMA, DEAL = 1, 2, 3, 4
DAV = { initialized = false, mode = -1, session = nil, other = -1, initiator = -1, showing = "", requested = false }
local function OnLeaderLoaded()
  DAV.requested = false
  if not DAV.initialized then return end           -- "Getting this a little late?"
  if SCREEN:IsHidden() then SCREEN:SetHide(false) end   -- the leader has loaded: show the screen
end
local function InitializeView()
  if not DAV.initialized then
    Events.LeaderScreenFinishedLoading.Add(OnLeaderLoaded)
    LuaEvents.DiplomacyActionView_HideIngameUI()
    DAV.initialized = true
  end
end
local function UninitializeView()
  if DAV.initialized == false then return false end   -- a screen that's closed: nothing to do
  SCREEN:SetHide(true)
  if LEADER.shown ~= nil or DAV.requested then Events.HideLeaderScreen() end
  DAV.requested, DAV.initialized, DAV.session, DAV.mode, DAV.other, DAV.showing = false, false, nil, -1, -1, ""
  return true
end
function Close()
  local clean = UninitializeView()
  LuaEvents.DiploScene_SceneClosed()
  UI.PlaySound("Stop_Leader_Music")
  UI.PlaySound("Exit_Leader_Screen")
  UI.SetSoundStateValue("Game_Views", "Normal_View")
  if clean then LuaEvents.DiplomacyActionView_ShowIngameUI() end
end
local function ShowLeader(name)
  if name ~= DAV.showing then
    DAV.showing, DAV.requested = name, true
    Events.ShowLeaderScreen(name)
  elseif not DAV.requested then
    OnLeaderLoaded()
  end
end
function Open(player, mode)   -- clicking their portrait (OnOpenDiplomacyActionView), or a statement to you
  DAV.other = player
  InitializeView()
  DAV.mode = mode or OVERVIEW
  ShowLeader("LEADER_" .. player)
end
function Esc()   -- Esc or the close button (CloseFocusedState)
  if DAV.mode == CONVERSATION and DAV.session ~= nil then return end   -- ExitConversationMode
  if DAV.mode == DEAL then return end
  Close()                                                              -- (a cinema fades out, then closes)
end
SCREEN.onHide = function()   -- OnHide
  Events.LeaderScreenFinishedLoading.Remove(OnLeaderLoaded)
  DAV.showing = ""
end
-- LateInitialize: in place when the game loads, before Civ Council
Events.DiplomacySessionClosed.Add(function(sid)
  if not DAV.initialized then DAV.session = nil return end
  if DAV.session ~= nil and DAV.session == sid then
    DAV.session = nil
    if DAV.initiator == DAV.other then Close() else DAV.mode = OVERVIEW end   -- they started it: just exit
  end
end)
Events.DiplomacyStatement.Add(function(from, to, kv)
  if to ~= 0 and from ~= 0 then return end
  DAV.session, DAV.initiator = kv.SessionID, from
  Open(from == 0 and to or from, kv.StatementType:find("WAR") and CINEMA or CONVERSATION)
end)
LuaEvents.NaturalWonderPopup_Shown.Add(function()   -- OnBlockingPopupShown -> OnForceClose
  if not SCREEN:IsHidden() then
    if DAV.mode == DEAL then Close() else Esc() end
  end
end)

function Say(from, to, sid, statement)   -- a diplomacy statement reaches the UI
  Events.DiplomacyStatement(from, to, { SessionID = sid, StatementType = statement, StatementSubType = "NONE" })
end
"""


class LuaCiv:
    """The stand-in, with a Link's run(): Civ6Game installs and checks its hook here as in the game."""

    def __init__(self, before: str = ""):
        lua51 = pytest.importorskip("lupa.lua51")
        self.L = lua51.LuaRuntime()
        self.L.execute(CIV)
        self.L.execute(before)   # what was in the game already

    def run(self, lua: str, ui: bool = False) -> list[str]:
        self.L.execute("PRINTED = {}")
        self.L.execute("(function()\n" + lua + "\nend)()")
        return [self.L.eval(f"PRINTED[{i}]") for i in range(1, int(self.L.eval("#PRINTED")) + 1)]

    def __call__(self, code: str):
        self.L.execute(code)

    def ev(self, expr: str):
        return self.L.eval(expr)

    def stuck(self) -> bool:
        """Showing, and Esc can't take it away."""
        if self.ev("SCREEN:IsHidden()"):
            return False
        self("Esc()")
        return not self.ev("SCREEN:IsHidden()")

    def hud_back(self) -> bool:
        return self.ev("BULK") == 0 and self.ev("INPUT") == 0


# The hook as it was until December 2026, in what mattered here: it closed Civ's AI's pop-ups to you and, when a
# leader had loaded, showed the screen to force-close it, whether that screen was still open or not.
OLD_HOOK = r"""
CC_QUIETED, CC_SESSIONS, CC_QUIET_ON, CC_BLOCK_SCREEN = {}, {}, true, true
CC_ON_STATEMENT = function(from, to, kv)
  if from ~= 0 and not kv.StatementType:find("FIRST_MEET") then DiplomacyManager.CloseSession(kv.SessionID) end
end
CC_ON_LEADER_LOADED = function()
  if not CC_BLOCK_SCREEN or CC_ALLOW_SCREEN then return end
  if SCREEN:IsHidden() then SCREEN:SetHide(false) end
  LuaEvents.NaturalWonderPopup_Shown()
  LuaEvents.NaturalWonderPopup_Closed()
end
CC_ON_SCENE_CLOSED = function() CC_ALLOW_SCREEN = false end
CC_STATEMENT_HOOKED, CC_SCREEN_HOOKED = true, true
Events.DiplomacyStatement.Add(function(...) if CC_ON_STATEMENT then CC_ON_STATEMENT(...) end end)
Events.LeaderScreenFinishedLoading.Add(function(...) if CC_ON_LEADER_LOADED then CC_ON_LEADER_LOADED(...) end end)
LuaEvents.DiploScene_SceneClosed.Add(function(...) if CC_ON_SCENE_CLOSED then CC_ON_SCENE_CLOSED(...) end end)
"""


def game(civ: LuaCiv) -> cg.Civ6Game:
    g = cg.Civ6Game(link=civ)
    g._quiet_hook()   # as on connecting: Civ's own AI kept quiet, its leader screen closed
    return g


# ---- clicking a leader's portrait ------------------------------------------------------------------------
def test_a_leader_you_open_is_closed_once_they_load():
    civ = LuaCiv()
    g = game(civ)
    civ("Open(6)")
    assert civ.ev("SCREEN:IsHidden()")        # nothing to see until the leader has loaded
    civ("LeaderLoads()")
    assert civ.ev("SCREEN:IsHidden()") and not civ.ev("DAV.initialized")
    assert civ.hud_back() and civ.ev("LEADER.hidden") == 1
    g._quiet_hook()
    assert g.take_quieted() == [(101, -1, "YOU_OPENED")]


# ---- the hang: a leader who loads after the screen has closed -----------------------------------------------
def ai_message_closed_while_the_leader_loads(civ: LuaCiv):
    """Civ's own AI speaks to you; the screen opens for it; Civ Council closes the session; then the leader loads."""
    civ('Say(7, 0, 41, "MAKE_DEAL")')
    assert civ.ev("CLOSED[1]") == 41            # the AI's pop-up, closed
    civ("Frame()")                               # the screen closes with its session
    assert not civ.ev("DAV.initialized")
    civ("LeaderLoads()")                         # the leader was still loading


def test_a_leader_who_loads_after_the_screen_closed_leaves_nothing_on_screen():
    civ = LuaCiv()
    game(civ)
    ai_message_closed_while_the_leader_loads(civ)
    assert civ.ev("SCREEN:IsHidden()") and not civ.stuck()
    assert civ.hud_back()


def test_the_old_hook_left_that_screen_stuck():
    """What happened at turn 101, Civ's AI having just declared war twice: the hook showed a closed screen."""
    civ = LuaCiv(before=OLD_HOOK)
    ai_message_closed_while_the_leader_loads(civ)
    assert civ.stuck()


# ---- war: Civ's own screen, as for a first meeting ------------------------------------------------------
@pytest.mark.parametrize("war", ["DECLARE_FORMAL_WAR", "DECLARE_SURPRISE_WAR", "DECLARE_HOLY_WAR"])
def test_a_declaration_of_war_is_shown_and_closes_as_usual(war):
    civ = LuaCiv()
    g = game(civ)
    civ(f'Say(6, 0, 50, "{war}")')
    civ("Frame() LeaderLoads()")
    assert civ.ev("#CLOSED") == 0 and not civ.ev("SCREEN:IsHidden()")   # the declaration, on screen
    g.keep_quiet_hook()                                                  # the turn watcher leaves it alone
    assert not civ.ev("SCREEN:IsHidden()")
    civ("Esc()")
    assert civ.ev("SCREEN:IsHidden()") and civ.hud_back()
    civ("Open(7) LeaderLoads()")                                         # and portraits are closed again
    assert civ.ev("SCREEN:IsHidden()") and civ.hud_back()


# ---- the watchdog: a screen showing after it closed, however it got there --------------------------------
def leave_a_closed_screen_showing(civ: LuaCiv):
    civ("Open(6) LeaderLoads()")                 # closed by the hook
    civ("SCREEN.hidden = false")                 # and yet showing
    assert civ.stuck()


def test_a_closed_screen_left_showing_is_hidden_by_the_turn_watcher(capsys):
    civ = LuaCiv()
    g = game(civ)
    leave_a_closed_screen_showing(civ)
    shown_before = civ.ev("LEADER.hidden")
    g.keep_quiet_hook()                          # every few seconds
    assert civ.ev("SCREEN:IsHidden()") and civ.hud_back()   # the HUD was given back when it closed: still is
    assert civ.ev("LEADER.hidden") == shown_before + 1
    g._quiet_hook()
    assert "leader screen was still showing after it closed" in capsys.readouterr().out
    assert all(kind != "a message" for _, _, kind in g.take_quieted())


def test_an_open_screen_is_never_hidden_by_the_watchdog():
    civ = LuaCiv()
    g = cg.Civ6Game(link=civ)
    civ("Open(6) LeaderLoads()")                 # opened before Civ Council was there: it can't know
    g._quiet_hook()
    g.keep_quiet_hook()
    assert not civ.ev("SCREEN:IsHidden()")
    civ("Esc()")
    assert civ.ev("SCREEN:IsHidden()") and civ.hud_back()


def test_a_game_running_the_old_hook_gets_the_new_one_within_seconds():
    civ = LuaCiv(before=OLD_HOOK)
    g = cg.Civ6Game(link=civ)
    g.keep_quiet_hook()                          # the turn watcher sees it isn't all there
    assert civ.ev("CC_OPEN_HOOKED") is True
    g.keep_quiet_hook()                          # and once it is, leaves it
    assert civ.ev("#LuaEvents.DiplomacyActionView_HideIngameUI.handlers") == 2   # InGame's, and one of ours
    assert civ.ev("#Events.LeaderScreenFinishedLoading.handlers") == 1
    ai_message_closed_while_the_leader_loads(civ)
    assert not civ.stuck() and civ.hud_back()


# ---- the hook in the right Lua state, even after the game numbers its states again -------------------------
class Renumbering:
    """Civ's tuner as the link sees it: Lua states by number, and the numbers can change (a save loaded)."""

    def __init__(self):
        self.names = ["FrontEnd", "GameCore_Tuner", "InGame", "AdvisorPopup", "CivCouncil"]
        self.ran: list[tuple[str, str]] = []   # (the state it ran in, what ran)

    def connect(self, **_):
        game = self

        class Connection:
            def __init__(self):
                self.states = list(game.names)   # as they were numbered when this connection was made

            def handshake(self):
                return self.states

            def index_of(self, wanted):
                return self.states.index(wanted) if wanted in self.states else None

            def run(self, index, lua):
                where = game.names[index]        # what that number is now
                game.ran.append((where, lua))
                meant = lua.split('id ~= "', 1)[1].split('"', 1)[0] if 'id ~= "' in lua else where
                return f"{cg.MOVED}|{where}" if meant != where else f"ran in {where}"

            def close(self):
                pass

        return Connection()


def test_ui_lua_runs_only_in_its_own_state_even_after_the_states_are_numbered_again():
    game = Renumbering()
    link = cg.Link(connect=game.connect)
    assert link.run('print("x")', ui=True) == ["ran in InGame"]
    game.names = ["FrontEnd", "GameCore_Tuner", "AdvisorPopup", "InGame", "CivCouncil"]   # a save loaded
    assert link.run('print("x")', ui=True) == ["ran in InGame"]
    assert [where for where, _ in game.ran] == ["InGame", "AdvisorPopup", "InGame"]   # there, it only looked
    game.names = ["FrontEnd", "GameCore_Tuner", "CivCouncil", "AdvisorPopup", "InGame"]
    assert link.run_in("CivCouncil", "CC_Poll()") == ["ran in CivCouncil"]
    assert link.run("print(1)") == ["ran in GameCore_Tuner"]   # GameCore has no UI context to ask


def test_the_hook_check_finds_the_moved_state_within_one_look():
    """The turn watcher's check every few seconds is UI Lua too: a stale number is caught there, not installed in."""
    game = Renumbering()
    g = cg.Civ6Game(link=cg.Link(connect=game.connect))
    g.keep_quiet_hook()
    game.names = ["FrontEnd", "GameCore_Tuner", "AdvisorPopup", "InGame", "CivCouncil"]
    g.keep_quiet_hook()
    assert all(where == "InGame" for where, lua in game.ran if cg.QUIET_LUA in lua)


# ---- Civ's trade screen for an offer of Civ's own AI ------------------------------------------------------
TRADE = r"""
Players = setmetatable({}, { __index = function(_, id)
  return { IsMajor = function() return id >= 0 and id < 8 end, IsHuman = function() return id == 0 end } end })
OPEN = {}
local close = DiplomacyManager.CloseSession
DiplomacyManager.CloseSession = function(sid) OPEN[sid] = nil close(sid) end
DiplomacyManager.FindOpenSessionID = function(a, b)
  for sid, s in pairs(OPEN) do if (s[1] == a and s[2] == b) or (s[1] == b and s[2] == a) then return sid end end
end
local say = Say
function Say(from, to, sid, statement) OPEN[sid] = { from, to } say(from, to, sid, statement) end
DEALS = {}
DealProposalAction = { REJECTED = 3 }
DealManager = { SendWorkingDeal = function(action, a, b) DEALS[#DEALS + 1] = action .. "|" .. a .. "|" .. b end }
-- DiplomacyDealView.lua: shown on the leader screen's word, put away on DiploPopup_HideDeal (in place before us)
DEAL_VIEW = { shown = false }
LuaEvents.DiploPopup_ShowMakeDeal.Add(function(other) DEAL_VIEW.shown, DEAL_VIEW.other = true, other end)
LuaEvents.DiploPopup_ShowMakeDemand.Add(function(other) DEAL_VIEW.shown, DEAL_VIEW.other = true, other end)
LuaEvents.DiploPopup_HideDeal.Add(function() DEAL_VIEW.shown = false end)
"""


def test_civs_own_trade_offer_never_stays_on_screen():
    """Pedro II's own AI offered incense for gold: the hook closed the conversation, and the trade screen came up
    anyway once the leader had loaded, with Accept on it (December 2026). Turned down and put away at once now."""
    civ = LuaCiv(before=TRADE)
    game(civ)
    civ("Say(5, 0, 77, 'MAKE_DEAL')")                 # Civ's AI offers you a deal: its conversation closed
    assert civ.ev("OPEN[77]") is None
    civ("LuaEvents.DiploPopup_ShowMakeDeal(5)")       # the leader screen puts the trade screen up, a little late
    assert civ.ev("DEAL_VIEW.shown") is False and civ.ev("DEALS[1]") == "3|0|5"
    civ("Say(4, 0, 78, 'MAKE_DEMAND'); LuaEvents.DiploPopup_ShowMakeDemand(4)")   # a demand: only put away
    assert civ.ev("DEAL_VIEW.shown") is False and int(civ.ev("#DEALS")) == 1


def test_your_own_trade_screen_and_a_loud_game_are_left_alone():
    civ = LuaCiv(before=TRADE)
    game(civ)
    civ("OPEN[88] = { 0, 5 }; LuaEvents.DiploPopup_ShowMakeDeal(5)")   # you opened trade with Pedro
    assert civ.ev("DEAL_VIEW.shown") is True and int(civ.ev("#DEALS")) == 0
    civ("CC_QUIET_ON = false; OPEN = {}; LuaEvents.DiploPopup_ShowMakeDeal(5)")   # Civ's AI allowed to speak
    assert civ.ev("DEAL_VIEW.shown") is True and int(civ.ev("#DEALS")) == 0


def test_a_game_running_last_versions_hook_gets_the_trade_screen_part_too():
    civ = LuaCiv(before=TRADE + "CC_STATEMENT_HOOKED, CC_OPEN_HOOKED, CC_QUIET_ON = true, true, true")
    g = cg.Civ6Game(link=civ)
    g.keep_quiet_hook()                               # all there but the version: put back
    assert civ.ev("CC_DEAL_HOOKED") is True and civ.ev("CC_QUIET_VERSION") == 2
