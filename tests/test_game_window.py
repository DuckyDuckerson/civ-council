"""The Civ Council window inside Civ 6 (mod/CivCouncil).

The Python half (civ_council/game_window.py) is tested directly. The window's own Lua runs in a real
Lua 5.1 (lupa, skipped when it isn't installed) against stand-ins for Civ's UI: Controls,
InstanceManager, ContextPtr, Events, UI and Locale. Both halves then talk through the same calls the
game would carry, so the whole round trip (Cyrillic included) is exercised without Civ 6.
"""
import json
import time
from pathlib import Path

import pytest

from civ_council import game_window as gw
from civ_council.cli import build, make_parser
from civ_council.web import Server

MOD_LUA = Path(__file__).resolve().parents[1] / "mod" / "CivCouncil" / "UI" / "CivCouncil.lua"


# ---- the Python half ----------------------------------------------------------------------------
def test_lua_strings_keep_only_plain_ascii_as_is():
    assert gw.lua_str('say "hi"\\') == '"say \\034hi\\034\\092"'
    assert gw.lua_str("П\n") == '"\\208\\159\\010"'


def test_lua_values():
    assert gw.lua_value({"a": 1, "b": None, "c": [True, "x"], 2: 1.5}) == '{["a"]=1,["c"]={true,"x"},[2]=1.5}'
    with pytest.raises(TypeError):
        gw.lua_value(object())


def test_status_is_sent_as_words_the_window_can_translate():
    assert gw.status_view("") == {}
    assert gw.status_view("Gandhi is thinking…") == {"kind": "thinking", "who": "Gandhi"}
    assert gw.status_view("Your advisor is thinking…") == {"kind": "advisor_thinking"}
    assert gw.status_view("3 leaders are planning a grand strategy…") == {"kind": "strategy", "n": 3}
    assert gw.status_view("1 leader is planning a grand strategy…") == {"kind": "strategy", "n": 1}
    assert gw.status_view("4 leaders are thinking…") == {"kind": "many", "n": 4}
    assert gw.status_view("Something else") == {"text": "Something else"}


@pytest.mark.parametrize("stance, denounced, kinds", [
    ("war", False, ["make_peace", "denounce"]),
    ("peace", False, ["propose_friendship", "propose_alliance", "denounce", "declare_war"]),
    ("declared_friends", False, ["propose_alliance", "break_alliance", "denounce", "declare_war"]),
    ("allied", True, ["break_alliance"]),
])
def test_leader_buttons_follow_the_page(stance, denounced, kinds):
    acts = gw.leader_actions({"stance_with_you": stance, "you_denounced_them": denounced})
    assert [a["type"] for a in acts] == kinds
    assert all(a["danger"] == (a["type"] in ("break_alliance", "denounce", "declare_war")) for a in acts)


def state(**over):
    st = {"me": {"id": 0}, "spy": False, "advisor": True, "turn": 7, "status": "",
          "groups": [{"id": "g1", "name": "North", "members": [0, 1], "member_names": ["Me", "Gandhi"], "ever": [0, 1]},
                     {"id": "g2", "name": "Plot", "members": [1, 2], "member_names": ["Gandhi", "Peter"], "ever": [1, 2]},
                     {"id": "g3", "name": "Old", "members": [1, 2], "member_names": ["Gandhi", "Peter"], "ever": [0, 1, 2]}],
          "leaders": [{"id": 1, "leader": "Gandhi", "civ": "India", "stance_with_you": "peace", "they_denounced_you": False}],
          "eliminated": [{"id": 3, "leader": "Pedro", "civ": "Brazil"}],
          "proposals": [], "pacts": [], "entries": []}
    st.update(over)
    return st


def test_channels_in_the_browser_order():
    rows = gw.channel_list(state())
    assert [(r["key"], r["section"]) for r in rows] == [
        ("world", "channels"), ("news", "channels"), ("advisor", "channels"),
        ("g1", "groups"), ("g3", "groups"), ("1", "leaders"), ("3", "leaders")]
    g1, g3 = rows[3], rows[4]
    assert g1["can_write"] is True and g1["sub"] == "Gandhi" and g1["state"] is None
    assert g3["can_write"] is False and g3["state"] == "left"
    spy = gw.channel_list(state(spy=True))
    assert ("spy", "channels") in [(r["key"], r["section"]) for r in spy]
    assert ("g2", "secret") in [(r["key"], r["section"]) for r in spy]


def test_entries_as_the_window_shows_them():
    me, entry = 0, lambda **kw: {"id": 1, "turn": 3, "channel": 1, "kind": "message", "sender": 1,
                                 "sender_name": "Gandhi", "text": "hi", **kw}
    it = gw.item_view(entry(), me, False)
    assert it == {"id": 1, "ch": "1", "kind": "message", "turn": 3, "text": "hi", "who": "Gandhi", "notify": True}
    assert gw.item_view(entry(sender=0, sender_name="you"), me, False)["mine"] is True
    assert "notify" not in gw.item_view(entry(sender=0), me, False)
    assert gw.item_view(entry(secret=True), me, False) is None
    assert gw.item_view(entry(secret=True), me, True)["ch"] == "1"
    turn = gw.item_view(entry(channel="news", kind="turn", sender=None, text="Turn 3 begins"), me, False)
    assert turn["ch"] == "world" and turn["text"] == ""
    assert gw.item_view(entry(channel="minds", kind="thought", quiet=True), me, True) is None
    prop = gw.item_view(entry(kind="proposal", proposal_id=9), me, False)
    assert prop["prop"] == 9 and prop["notify"] is True
    news = gw.item_view(entry(channel="news", kind="news", sender=None,
                              sections=[{"title": "Wars", "items": ["A attacked B"]}]), me, False)
    assert news["text"] == "Wars\n• A attacked B" and "notify" not in news


def test_offers_and_pacts_for_the_cards():
    props, pacts = gw.offers_view(state(
        proposals=[{"id": 4, "expires_in": 2}, {"id": 5}],
        pacts=[{"id": "pact-1", "status": "offered", "from_me": False, "expires_in": 3},
               {"id": "pact-2", "status": "active", "from_me": True},
               {"id": "gpact-3", "status": "offered", "group": "g1", "needs_you": False, "waiting_for": ["Peter"]}]))
    assert props == {4: {"expires": 2}, 5: {}}
    assert pacts["pact-1"] == {"open": True, "status": "offered", "expires": 3}
    assert pacts["pact-2"] == {"open": False, "status": "active"}
    assert pacts["gpact-3"]["waiting"] == "Peter"


def hex_event(seq, kind, a, b, chunk=None):
    h = (kind + "\0" + a + "\0" + b).encode("utf-8").hex().upper()
    chunk = chunk or len(h)
    parts = [h[i:i + chunk] for i in range(0, len(h), chunk)]
    return [f"CCQ|{seq}|{i + 1}|{len(parts)}|{p}" for i, p in enumerate(parts)]


def test_poll_answer_is_put_back_together():
    lines = (["CCW|abc|3|" + "boot".encode().hex()] + hex_event(1, "say", "world", "Привет всем", chunk=10)
             + hex_event(2, "respond", "4", "1")[:1] + ["noise"])
    hello, events = gw.parse_poll(lines)
    assert hello == ("abc", 3, "boot")
    assert events == [("say", "world", "Привет всем"), ("respond", "4", "1")]
    broken = hex_event(3, "say", "1", "x" * 40, chunk=20)[:1]   # a part went missing
    assert gw.parse_poll(["CCW|a|0|"] + broken)[1] == []


def test_deliveries_stay_small_and_reset_only_once():
    calls = []

    class Link:
        def run(self, lua, ui=False):
            calls.append(lua)
            return []

    win = gw.GameWindow(server=None, link=Link())
    win.route = "ingame"
    items = [{"id": i, "ch": "world", "kind": "message", "text": "Ж" * 400} for i in range(60)]
    win._deliver({"reset": True, "rev": 1, "channels": []}, items)
    assert len(calls) > 1
    assert all(len(c) < gw.CHUNK_CHARS + 4000 for c in calls)
    assert calls[0].count('["reset"]=true') == 1 and all('["reset"]' not in c for c in calls[1:])


def demo_server():
    return Server(build(make_parser().parse_args([])))


def test_what_you_do_in_the_window_reaches_the_council():
    srv = demo_server()
    win = gw.GameWindow(srv, link=None)
    assert win._apply("say", "world", "Здравствуйте") is None
    assert win._apply("say", "advisor", "Что строить?") is None
    assert any(e["text"] == "Здравствуйте" and e["sender"] == 0 for e in srv.c.entries)
    refused = win._apply("act", "explode", "1")
    assert refused == {"ch": "1", "text": "unknown action"}
    assert win._apply("respond", "x", "1")["text"]   # not a number: refused with a reason, no crash
    assert win._apply("nonsense", "", "") is None


# ---- the window's Lua, in a real Lua 5.1 ------------------------------------------------------
STUBS = r"""
PRINTED = {}
print = function(s) PRINTED[#PRINTED + 1] = tostring(s) end
SOUNDS = {}
IMS = {}
local function NewControl(name)
  local c = { name = name, text = "", hidden = false, callbacks = {}, sizeY = 600, scroll = 1 }
  function c:SetText(t) self.text = t end
  function c:GetText() return self.text end
  function c:SetHide(h) self.hidden = h and true or false end
  function c:IsHidden() return self.hidden end
  function c:RegisterCallback(ev, fn) self.callbacks[ev] = fn end
  function c:RegisterCommitCallback(fn) self.commit = fn end
  function c:RegisterLostFocusCallback(fn) self.lost = fn end
  function c:CalculateSize() end
  function c:CalculateInternalSize() end
  function c:SetScrollValue(v) self.scroll = v end
  function c:GetScrollValue() return self.scroll end
  function c:SetSizeY(v) self.sizeY = v end
  function c:GetSizeY() return self.sizeY end
  function c:SetOffsetY(v) self.offsetY = v end
  function c:SetColor(v) end
  function c:SetDisabled(d) self.disabled = d end
  function c:SetToolTipString(s) self.tip = s end
  function c:TakeFocus() self.focus = true end
  function c:HasFocus() return self.focus == true end
  function c:DropFocus() self.focus = false; if self.lost then self.lost() end end
  function c:ClearString() self.text = "" end
  return c
end
local function Bag() return setmetatable({}, { __index = function(t, k) local c = NewControl(k); rawset(t, k, c); return c end }) end
Controls = Bag()
Controls.Window:SetHide(true)
InstanceManager = {}
function InstanceManager:new(name, root, parent)
  local im = { name = name, allocated = {} }
  function im:GetInstance() local inst = Bag(); table.insert(self.allocated, inst); return inst end
  function im:ResetInstances() self.allocated = {} end
  if IMS[name] == nil then IMS[name] = im end   -- the first of a kind by its name; every one by its stack
  if parent ~= nil and parent.name ~= nil then IMS[parent.name] = im end
  return im
end
function include(name) end
ContextPtr = {}
function ContextPtr:SetInputHandler(fn) INPUT = fn end
function ContextPtr:SetUpdate(fn) UPDATE = fn end
function ContextPtr:SetHide(h) CONTEXT_HIDDEN = h end
Events = { LoadScreenClose = { Add = function(fn) LOADED = fn end } }
ExposedMembers = {}
UI = { GetColorValue = function() return 0 end, PlaySound = function(s) SOUNDS[#SOUNDS + 1] = s end }
LOOKUP = {}
Locale = { GetCurrentLanguage = function() return { Type = "LANG" } end, Lookup = function(k) return LOOKUP[k] or k end }
GameInfo = { Technologies = {}, Civics = {},
  Resources = { RESOURCE_IRON = { Name = "LOC_IRON", ResourceClassType = "RESOURCECLASS_STRATEGIC" },
                RESOURCE_SILK = { Name = "LOC_SILK", ResourceClassType = "RESOURCECLASS_LUXURY" } } }
LOOKUP.LOC_IRON = "Железо"
LOOKUP.LOC_SILK = "Шёлк"
Mouse = { eLClick = 1 }
KeyEvents = { KeyDown = 1, KeyUp = 2 }
Keys = { VK_ESCAPE = 27, VK_RETURN = 13, VK_F = 70 }
function Rows(name, field)
  local out = {}
  for _, inst in ipairs(IMS[name].allocated) do out[#out + 1] = inst[field].text end
  return out
end
function Click(name, index, field)
  local inst = IMS[name].allocated[index]
  inst[field or "Button"].callbacks[1]()
end
-- The form's line whose caption or toggle says `text`
function RowWith(text)
  for _, inst in ipairs(IMS.RowInstance.allocated) do
    if string.find(inst.Caption.text or "", text, 1, true) or string.find(inst.Toggle.text or "", text, 1, true) then
      return inst
    end
  end
end
"""


class LuaGame:
    """Civ 6's InGame side as far as the window can tell: a Lua 5.1 with stand-ins for Civ's UI and the
    mod's script loaded. Has the Link interface (run, run_in), so a GameWindow talks to it as to Civ."""

    def __init__(self, lang: str = "ru_RU"):
        lua51 = pytest.importorskip("lupa.lua51")
        self.L = lua51.LuaRuntime()
        self.L.execute(STUBS.replace("LANG", lang))
        self.load()

    def load(self):
        """(Re)load the window, as Civ does when a save is loaded: it starts closed."""
        self.L.execute("Controls.Window:SetHide(true)")
        self.L.execute(MOD_LUA.read_text(encoding="utf-8"))

    def run(self, lua: str, ui: bool = False) -> list[str]:
        self.L.execute("PRINTED = {}")
        self.L.execute("(function()\n" + lua + "\nend)()")
        return [self.L.eval(f"PRINTED[{i}]") for i in range(1, int(self.L.eval("#PRINTED")) + 1)]

    def run_in(self, state: str, lua: str):
        return None

    def ev(self, expr: str):
        return self.L.eval(expr)

    def ex(self, code: str):
        self.L.execute(code)

    def rows(self, name: str, field: str) -> list[str]:
        t = self.L.eval(f'Rows("{name}", "{field}")')
        return [t[i] for i in range(1, len(t) + 1)]

    def poll(self):
        return gw.parse_poll(self.run("ExposedMembers.CivCouncil.Poll()"))[1]

    def deliver(self, payload: dict):
        self.run("ExposedMembers.CivCouncil.Deliver(" + gw.lua_value(payload) + ")")

    def tick(self, seconds: float = 0.2):
        """Time passes in the game (Civ calls the window's update every frame)."""
        self.L.globals().UPDATE(seconds)


def settle(srv):
    for _ in range(200):
        if srv.pending == 0:
            return
        time.sleep(0.02)


def test_the_window_and_the_council_talk_end_to_end():
    srv = demo_server()
    game = LuaGame("ru_RU")
    win = gw.GameWindow(srv, game)
    win.step(now=100)
    assert win.route == "ingame" and win.session
    game.ex("Controls.OpenButton.callbacks[1]()")   # open the window
    names = game.rows("ChannelInstance", "Name")
    assert names[0] == "[COLOR_Grey]Каналы[ENDCOLOR]"
    assert {"Мир", "Новости мира", "Советник", "Gilgamesh", "Gandhi"} <= set(names)
    assert game.ev("Controls.Title.text") == "Совет цивилизаций"

    game.ex('SelectChannel("1")')
    game.tick(1)   # you type
    game.ex('Controls.InputBox.text = "  Привет, Гильгамеш!  "; Controls.InputBox.commit()')
    game.tick()
    assert game.ev("Controls.InputBox.text") == ""
    win.step(now=101)
    assert any(e["text"] == "Привет, Гильгамеш!" and e["sender"] == 0 and e["channel"] == 1 for e in srv.c.entries)
    settle(srv)
    win.step(now=103)   # the reply (the demo's rule-based leader) reaches the window
    texts = game.rows("ItemInstance", "Text")
    assert "Привет, Гильгамеш!" in texts
    assert len(texts) >= 3   # a turn divider, your message and Gilgamesh's answer

    game.load()   # a save loaded: the window starts empty, Civ Council sends everything again
    win.step(now=104)
    game.ex('Controls.OpenButton.callbacks[1](); SelectChannel("1")')
    assert "Привет, Гильгамеш!" in game.rows("ItemInstance", "Text")


def payload(**over):
    p = {"reset": True, "boot": "b", "rev": 1, "turn": 5,
         "channels": [{"key": "world", "kind": "world", "section": "channels"},
                      {"key": "1", "kind": "leader", "section": "leaders", "title": "Gandhi", "sub": "India",
                       "stance": "peace", "actions": gw.leader_actions({"stance_with_you": "peace"})}],
         "props": {}, "pacts": {}, "status": {}, "items": []}
    p.update(over)
    return p


def test_an_offer_gets_answer_buttons():
    game = LuaGame()
    game.deliver(payload(props={7: {"expires": 2}},
                         items=[{"id": 1, "ch": "1", "kind": "proposal", "prop": 7, "turn": 5,
                                 "text": "Gandhi offers friendship", "notify": True}]))
    game.ex('Controls.OpenButton.callbacks[1](); SelectChannel("1")')
    assert game.rows("ItemInstance", "Note")[-1] == "Истекает через 2 х."
    game.ex('Click("ItemInstance", #IMS.ItemInstance.allocated, "Yes")')
    assert game.poll() == [("respond", "7", "1")]
    assert game.rows("ItemInstance", "Note")[-1] == "Ответ дан или срок истёк"


def test_a_dangerous_button_wants_a_second_click():
    game = LuaGame()
    game.deliver(payload())
    game.ex('Controls.OpenButton.callbacks[1](); SelectChannel("1")')
    labels = game.rows("ActionInstance", "Button")
    assert labels == ["Предложить дружбу", "Предложить союз", "Осудить", "Объявить войну"]
    game.ex("Click('ActionInstance', 4)")
    assert game.poll() == []
    assert game.rows("ActionInstance", "Button")[3] == "Точно? Ещё раз"
    game.ex("Click('ActionInstance', 4)")
    assert game.poll() == [("act", "declare_war", "1")]
    game.ex("Click('ActionInstance', 1)")   # a safe one goes at once
    assert game.poll() == [("act", "propose_friendship", "1")]


def test_unread_and_a_chime_when_the_window_is_closed():
    game = LuaGame()
    game.deliver(payload())
    game.deliver(payload(reset=False, rev=2, items=[
        {"id": 2, "ch": "1", "kind": "message", "turn": 5, "text": "Здравствуй", "who": "Gandhi", "notify": True},
        {"id": 3, "ch": "world", "kind": "line", "turn": 5, "text": "news"}]))
    assert game.ev("Controls.OpenButton.text") == "Совет цивилизаций  (1)"
    assert game.ev("SOUNDS[1]") == "Play_MP_Chat_Message_Received"
    game.ex('Controls.OpenButton.callbacks[1](); SelectChannel("1")')
    assert game.ev("Controls.OpenButton.text") == "Совет цивилизаций"


def test_escape_closes_and_long_messages_survive_the_trip():
    game = LuaGame()
    game.deliver(payload())
    game.ex('Controls.OpenButton.callbacks[1](); SelectChannel("1")')
    game.tick(1)
    text = "Длинное послание. " * 150
    game.ex(f"Controls.InputBox.text = {gw.lua_str(text)}; Controls.InputBox.commit()")
    game.tick()
    lines = game.run("ExposedMembers.CivCouncil.Poll()")
    assert sum(line.startswith("CCQ|") for line in lines) > 1   # cut into parts for the tuner
    assert gw.parse_poll(lines)[1] == [("say", "1", text.strip())]
    key = game.L.table_from({"GetMessageType": lambda self: 2, "GetKey": lambda self: 27})
    assert game.L.globals().INPUT(key) is True
    assert game.ev("Controls.Window.hidden") is True


def test_every_message_is_signed():
    game = LuaGame()
    game.deliver(payload(
        channels=payload()["channels"] + [{"key": "advisor", "kind": "advisor", "section": "channels"}],
        items=[{"id": 1, "ch": "advisor", "kind": "message", "turn": 5, "text": "Что строить?", "mine": True},
               {"id": 2, "ch": "advisor", "kind": "message", "turn": 5, "text": "Разведчика."},
               {"id": 3, "ch": "advisor", "kind": "picks", "turn": 5, "text": "Research: Pottery"},
               {"id": 4, "ch": "1", "kind": "message", "turn": 5, "text": "Привет."}]))
    game.ex('Controls.OpenButton.callbacks[1](); SelectChannel("advisor")')
    authors = game.rows("ItemInstance", "Author")[1:]   # after the turn divider
    assert authors == ["[COLOR_LIGHTBLUE]Вы[ENDCOLOR]", "Советник", "Советник: советы на ход"]
    game.ex('SelectChannel("1")')
    assert game.rows("ItemInstance", "Author")[1:] == ["Gandhi"]


def test_the_advisor_status_shows_in_its_own_chat():
    game = LuaGame()
    game.deliver(payload(
        channels=payload()["channels"] + [{"key": "advisor", "kind": "advisor", "section": "channels"}],
        status={"kind": "many", "n": 7}, advisor_status={"kind": "advisor_thinking"}))
    game.ex('Controls.OpenButton.callbacks[1](); SelectChannel("advisor")')
    assert game.ev("Controls.Status.text") == "Советник думает…"
    game.ex('SelectChannel("world")')
    assert game.ev("Controls.Status.text") == "Лидеры думают: 7"


def test_the_advisors_picks_card_speaks_the_games_language():
    game = LuaGame()
    game.ex('GameInfo.Technologies.TECH_POTTERY = { Name = "LOC_TECH_POTTERY_NAME" }; '
            'LOOKUP.LOC_TECH_POTTERY_NAME = "Гончарное дело"')
    picks = {"headline": "Стройте амбар.", "research": {"pick": "TECH_POTTERY", "why": "еда"},
             "civic": {"pick": "CIVIC_CODE_OF_LAWS", "name": "Свод законов"},
             "cities": [{"city": "Киото", "build": "Монумент", "why": "культура"}],
             "diplomacy": ["Ничего не обещайте Ганди"], "watch_out": ["Варвары на севере"]}
    game.deliver(payload(
        channels=payload()["channels"] + [{"key": "advisor", "kind": "advisor", "section": "channels"}],
        items=[{"id": 1, "ch": "advisor", "kind": "picks", "turn": 5, "text": "fallback", "picks": picks}]))
    game.ex('Controls.OpenButton.callbacks[1](); SelectChannel("advisor")')
    assert game.rows("ItemInstance", "Text")[-1] == "[NEWLINE]".join([
        "Стройте амбар.", "",
        "[COLOR_LIGHTBLUE]Исследование[ENDCOLOR]", "Гончарное дело", "[COLOR_Grey]еда[ENDCOLOR]", "",
        "[COLOR_LIGHTBLUE]Социальный институт[ENDCOLOR]", "Свод законов", "",
        "[COLOR_LIGHTBLUE]Города[ENDCOLOR]", "• Киото: Монумент", "    [COLOR_Grey]культура[ENDCOLOR]", "",
        "[COLOR_LIGHTBLUE]Дипломатия[ENDCOLOR]", "• Ничего не обещайте Ганди", "",
        "[COLOR_RED]Осторожно[ENDCOLOR]", "• Варвары на севере"])   # headings, the pick, why in grey under it


def test_the_picks_card_says_what_youre_already_doing():
    game = LuaGame()
    picks = {"research": {"pick": "TECH_POTTERY", "name": "Гончарное дело", "why": "еда", "current": True},
             "cities": [{"city": "Киото", "build": "Поселенец", "why": "места", "current": True}]}
    game.deliver(payload(
        channels=payload()["channels"] + [{"key": "advisor", "kind": "advisor", "section": "channels"}],
        items=[{"id": 1, "ch": "advisor", "kind": "picks", "turn": 5, "text": "", "picks": picks}]))
    game.ex('Controls.OpenButton.callbacks[1](); SelectChannel("advisor")')
    assert game.rows("ItemInstance", "Text")[-1] == "[NEWLINE]".join([
        "[COLOR_LIGHTBLUE]Исследование[ENDCOLOR]", "Гончарное дело  ·  уже изучаете", "",
        "[COLOR_LIGHTBLUE]Города[ENDCOLOR]", "• Киото: Поселенец  ·  уже строится"])


def test_the_picks_card_points_to_the_pin_on_the_map():
    game = LuaGame()
    picks = {"settle": {"tile": 2784, "where": "4 клетки на северо-восток от Киото", "why": "пряности"}}
    game.deliver(payload(
        channels=payload()["channels"] + [{"key": "advisor", "kind": "advisor", "section": "channels"}],
        items=[{"id": 1, "ch": "advisor", "kind": "picks", "turn": 5, "text": "", "picks": picks}]))
    game.ex('Controls.OpenButton.callbacks[1](); SelectChannel("advisor")')
    assert game.rows("ItemInstance", "Text")[-1] == "[NEWLINE]".join([
        "[COLOR_LIGHTBLUE]Новый город[ENDCOLOR]",
        "4 клетки на северо-восток от Киото  ·  отмечено на карте меткой «Советник»", "[COLOR_Grey]пряности[ENDCOLOR]"])


def key(game, message, code):
    struct = game.L.table_from({"GetMessageType": lambda self: message, "GetKey": lambda self: code})
    return game.L.globals().INPUT(struct)


def test_enter_sends_what_you_typed():
    game = LuaGame()
    game.deliver(payload())
    game.ex('Controls.OpenButton.callbacks[1](); SelectChannel("1")')
    game.tick(1)   # you type
    # Enter: the box hands the text to its commit callback and may read empty by then (Civ's ChatPanel.lua);
    # it keeps the focus, so a moment later that's clearly Enter
    game.ex('Controls.InputBox.text = ""; Controls.InputBox.commit("Привет, Ганди")')
    game.tick()
    assert game.poll() == [("say", "1", "Привет, Ганди")]
    # Enter's key coming up right after the commit vouches for it at once, and it goes once
    game.ex('Controls.InputBox.text = "Как дела?"; Controls.InputBox.commit("Как дела?")')
    assert key(game, 2, 13) is True
    assert game.poll() == [("say", "1", "Как дела?")]
    game.tick()
    game.tick()
    assert game.poll() == []
    # And if the box doesn't commit by itself, Enter is caught on its way up
    game.ex('Controls.InputBox.text = "Ещё раз"')
    assert key(game, 2, 13) is True
    game.tick(0.4)
    assert game.poll() == [("say", "1", "Ещё раз")]


def test_a_click_elsewhere_keeps_what_you_typed_unsent():
    game = LuaGame()
    game.deliver(payload())
    game.ex('Controls.OpenButton.callbacks[1](); SelectChannel("1")')
    game.tick(1)   # you type
    # Civ's box commits as it loses focus: a click on the map
    game.ex('Controls.InputBox.text = "Черновик"; Controls.InputBox:DropFocus(); Controls.InputBox.commit("Черновик")')
    game.tick()
    game.tick()
    assert game.poll() == [] and game.ev("Controls.InputBox.text") == "Черновик"
    # the commit before the focus is gone, the loss a frame later: still not Enter
    game.ex('Controls.InputBox:TakeFocus(); Controls.InputBox.commit("Черновик")')
    game.tick(0.05)
    game.ex("Controls.InputBox:DropFocus()")
    game.tick()
    assert game.poll() == []


def test_switching_chats_doesnt_send_your_draft_to_the_other_one():
    game = LuaGame()
    game.deliver(payload())
    game.ex('Controls.OpenButton.callbacks[1](); SelectChannel("1")')
    game.tick(1)   # you type
    game.ex('Controls.InputBox.text = "Только для Ганди"; Controls.InputBox.commit("Только для Ганди")')
    game.ex('SelectChannel("world")')   # the click on another chat: the box takes the focus again
    game.tick()
    game.tick()
    assert game.poll() == [] and game.ev("Controls.InputBox.text") == "Только для Ганди"
    game.ex('Controls.InputBox.commit("Только для Ганди")')
    key(game, 2, 27)                    # Esc closes the window: the box commits on its way out
    game.tick()
    assert game.poll() == []


def test_the_send_button_sends_once_even_as_the_box_loses_focus():
    game = LuaGame()
    game.deliver(payload())
    game.ex('Controls.OpenButton.callbacks[1](); SelectChannel("1")')
    game.tick(1)   # you type
    game.ex('Controls.InputBox.text = "Кнопкой"; Controls.InputBox.commit("Кнопкой")')   # the click leaves the box
    game.ex("Controls.SendButton.callbacks[1]()")
    game.tick()
    game.tick()
    assert game.poll() == [("say", "1", "Кнопкой")]


def test_civs_hotkeys_stay_quiet_while_you_type():
    game = LuaGame()
    game.deliver(payload())
    game.ex('Controls.OpenButton.callbacks[1](); SelectChannel("1")')   # the box takes the focus
    assert key(game, 2, 70) is True           # "F" while typing: not Fortify
    game.ex("Controls.InputBox:DropFocus()")
    assert key(game, 2, 70) is False          # not typing: the game gets its key
    assert game.poll() == []


def test_english_outside_russian():
    game = LuaGame("en_US")
    assert game.ev("Controls.Title.text") == "Civ Council"



# ---- negotiating in the window: deals, pacts, delegations, group chats -----------------------------------
def talk_payload(**over):
    leader = {"key": "1", "kind": "leader", "section": "leaders", "title": "Ганди", "sub": "Индия", "stance": "peace",
              "actions": gw.leader_actions({"stance_with_you": "peace"}),
              "talks": gw.talk_actions({"stance_with_you": "peace", "access": {"delegation": False, "embassy": False}},
                                       False)}
    return payload(channels=[{"key": "world", "kind": "world", "section": "channels"}, leader],
                   met=[{"id": "1", "name": "Ганди"}, {"id": "2", "name": "Пётр"}], **over)


def opened(game, ch="1"):
    game.ex(f'Controls.OpenButton.callbacks[1](); SelectChannel("{ch}")')
    game.tick(1)


TRADE = {"to": "1", "ok": True, "at_war": False,
         "you_can_give": {"gold": 167, "resources": {"RESOURCE_IRON": 12}, "open_borders": True},
         "they_can_give": {"favor": 40, "resources": {"RESOURCE_SILK": 1}, "cities": ["Дели"]}}


def test_a_leaders_chat_has_the_negotiation_buttons():
    game = LuaGame()
    game.deliver(talk_payload())
    opened(game)
    assert game.rows("TalkStack", "Button") == ["Договорённости", "Сделка", "Договор", "Делегация 25[ICON_Gold]"]
    assert game.ev("Controls.TalkStack:IsHidden()") is False
    game.ex('Click("TalkStack", 4)')
    assert game.poll() == [("act", "send_delegation", "1")]


def test_the_deal_form_offers_what_civ_lets_you_trade():
    game = LuaGame()
    game.deliver(talk_payload())
    opened(game)
    game.ex('Click("TalkStack", 2)')
    assert game.poll() == [("trade", "1", "")]   # Civ Council is asked what can go in the deal
    assert game.ev("Controls.Panel:IsHidden()") is False and game.ev("Controls.InputArea:IsHidden()") is True
    assert game.ev("Controls.MessagePanel:IsHidden()") is True   # no stray click reaches the chat under the form
    assert game.ev("Controls.PanelOK.disabled") is True   # nothing to offer until the options come
    game.deliver({"rev": 2, "trade": TRADE})
    captions = [c for c in game.rows("RowInstance", "Caption") if c]
    assert captions[0] == "[COLOR_LIGHTBLUE]Вы отдаёте[ENDCOLOR]" and "Золото (можно до 167)" in captions
    assert "Железо (до 12)" in captions and "[COLOR_LIGHTBLUE]Ганди отдаёт[ENDCOLOR]" in captions
    game.ex('RowWith("Золото (можно").Amount.text = "100"')
    game.ex('RowWith("Железо").Amount.text = "500"')        # more than you have: as much as you have
    game.ex('RowWith("Шёлк").Toggle.callbacks[1]()')
    assert game.ev('RowWith("Шёлк").Toggle.text') == "[ICON_CheckSuccess] Шёлк"
    game.ex('RowWith("Город Дели").Toggle.callbacks[1]()')
    game.ex('RowWith("Сообщение").Field.text = "За мир на границе"')
    game.ex("Controls.PanelOK.callbacks[1]()")
    (kind, to, body), = game.poll()
    assert (kind, to) == ("deal", "1")
    assert json.loads(body) == {"give": {"gold": 100, "resources": {"RESOURCE_IRON": 12}},
                                "ask": {"resources": {"RESOURCE_SILK": 1}, "cities": ["Дели"]},
                                "note": "За мир на границе"}
    assert game.ev("Controls.Panel:IsHidden()") is True and game.ev("Controls.InputArea:IsHidden()") is False
    assert game.ev("Controls.MessagePanel:IsHidden()") is False


def test_an_empty_deal_isnt_sent():
    game = LuaGame()
    game.deliver(talk_payload())
    opened(game)
    game.ex('Click("TalkStack", 2)')
    game.poll()
    game.deliver({"rev": 2, "trade": TRADE})
    game.ex("Controls.PanelOK.callbacks[1]()")
    assert game.poll() == [] and game.ev("Controls.PanelStatus.text") == "Сначала положите что-нибудь в сделку."


def test_when_they_cant_trade_the_form_says_why():
    game = LuaGame()
    game.deliver(talk_payload())
    opened(game)
    game.ex('Click("TalkStack", 2)')
    game.deliver({"rev": 2, "trade": {"to": "1", "ok": False, "error": "вы ещё не встретились"}})
    assert game.ev("Controls.PanelHint.text") == "Сейчас торговать нельзя: вы ещё не встретились"
    assert game.ev("Controls.PanelOK.disabled") is True


def test_a_leaders_deal_can_be_countered():
    game = LuaGame()
    game.deliver(talk_payload(props={7: {"deal": True}}, items=[
        {"id": 1, "ch": "1", "kind": "proposal", "prop": 7, "turn": 5, "text": "Ганди предлагает сделку"}]))
    opened(game)
    assert game.rows("ItemInstance", "Other")[-1] == "Встречное"
    game.ex('Click("ItemInstance", #IMS.ItemInstance.allocated, "Other")')
    assert game.poll() == [("trade", "1", "7")]
    assert game.ev("Controls.PanelTitle.text") == "Встречное предложение: Ганди"
    game.deliver({"rev": 2, "trade": {**TRADE, "counter": {"id": 7, "you_give": {"gold": 50},
                                                           "you_get": {"resources": {"RESOURCE_SILK": 1}}}}})
    assert game.ev('RowWith("Золото (можно").Amount.text') == "50"   # their terms, to change
    assert game.ev('RowWith("Шёлк").Toggle.text') == "[ICON_CheckSuccess] Шёлк"
    game.ex('RowWith("Золото (можно").Amount.text = "30"; Controls.PanelOK.callbacks[1]()')
    (kind, to, body), = game.poll()
    assert json.loads(body) == {"give": {"gold": 30}, "ask": {"resources": {"RESOURCE_SILK": 1}}, "note": "",
                                "counter_to": 7}


def test_a_friendship_offer_has_no_counter_button():
    game = LuaGame()
    game.deliver(talk_payload(props={7: {}}, items=[
        {"id": 1, "ch": "1", "kind": "proposal", "prop": 7, "turn": 5, "text": "Ганди предлагает дружбу"}]))
    opened(game)
    assert game.ev("IMS.ItemInstance.allocated[#IMS.ItemInstance.allocated].Other:IsHidden()") is True


def test_a_pact_in_words():
    game = LuaGame()
    game.deliver(talk_payload())
    opened(game)
    game.ex('Click("TalkStack", 3)')
    assert game.ev("Controls.PanelTitle.text") == "Договор: Ганди"
    game.ex('RowWith("Название").Field.text = "Пакт о ненападении"')
    game.ex("Controls.PanelOK.callbacks[1]()")
    assert game.poll() == [] and game.ev("Controls.PanelStatus.text") == "У договора должны быть название и условия."
    game.ex('RowWith("Условия").Field.text = "Не нападать друг на друга"; RowWith("Срок").Amount.text = "20"')
    game.ex("Controls.PanelOK.callbacks[1]()")
    (kind, to, body), = game.poll()
    assert (kind, to) == ("pact_offer", "1")
    assert json.loads(body) == {"title": "Пакт о ненападении", "terms": "Не нападать друг на друга", "turns": 20,
                                "note": ""}


def test_a_new_group_chat_with_leaders_you_picked():
    game = LuaGame()
    game.deliver(talk_payload())
    opened(game, "world")
    assert game.ev("Controls.NewGroupButton:IsHidden()") is False
    game.ex("Controls.NewGroupButton.callbacks[1]()")
    game.ex("Controls.PanelOK.callbacks[1]()")
    assert game.poll() == [] and game.ev("Controls.PanelStatus.text") == "Выберите хотя бы одного лидера."
    game.ex('RowWith("Пётр").Toggle.callbacks[1](); RowWith("Название").Field.text = "Северный союз"')
    game.ex("Controls.PanelOK.callbacks[1]()")
    assert game.poll() == [("group_new", "Северный союз", "[2]")]
    group = {"key": "g1", "kind": "group", "section": "groups", "title": "Северный союз", "sub": "Пётр",
             "can_write": True, "talks": [{"type": "invite"}, {"type": "leave", "danger": True}],
             "invite": [{"id": "1", "name": "Ганди"}]}
    game.deliver({"rev": 3, "channels": talk_payload()["channels"] + [group], "select": "g1"})
    assert game.ev("Controls.ChanTitle.text") == "Северный союз"   # the new chat opens
    assert game.rows("TalkStack", "Button") == ["Пригласить", "Выйти из группы"]
    game.ex('Click("TalkStack", 1)')
    game.ex('RowWith("Ганди").Toggle.callbacks[1](); Controls.PanelOK.callbacks[1]()')
    assert game.poll() == [("group_invite", "g1", "1")]
    game.ex('Click("TalkStack", 2)')
    assert game.poll() == []                               # leaving wants a second click
    game.ex('Click("TalkStack", 2)')
    assert game.poll() == [("group_leave", "g1", "")]


def test_without_anyone_met_theres_no_new_group_button():
    game = LuaGame()
    game.deliver(payload(met=[]))
    opened(game, "world")
    assert game.ev("Controls.NewGroupButton:IsHidden()") is True


def test_escape_closes_the_form_first_and_its_fields_keep_civs_hotkeys_quiet():
    game = LuaGame()
    game.deliver(talk_payload())
    opened(game)
    game.ex('Click("TalkStack", 3)')
    game.ex('RowWith("Название").Field:TakeFocus()')
    assert key(game, 2, 70) is True                        # typing "F" in the form: not Fortify
    assert key(game, 2, 27) is True
    assert game.ev("Controls.Panel:IsHidden()") is True and game.ev("Controls.Window:IsHidden()") is False
    key(game, 2, 27)
    assert game.ev("Controls.Window:IsHidden()") is True


def test_switching_chats_closes_the_form():
    game = LuaGame()
    game.deliver(talk_payload())
    opened(game)
    game.ex('Click("TalkStack", 3)')
    game.ex('SelectChannel("world")')
    assert game.ev("Controls.Panel:IsHidden()") is True


# ---- the Python side of it -------------------------------------------------------------------------------
@pytest.mark.parametrize("leader, ds, extra", [
    ({"stance_with_you": "peace", "access": {"delegation": False, "embassy": False}}, False, ["send_delegation"]),
    ({"stance_with_you": "peace", "access": {"delegation": True, "embassy": False}}, False, []),
    ({"stance_with_you": "peace", "access": {"delegation": True, "embassy": False}}, True, ["open_embassy"]),
    ({"stance_with_you": "peace", "access": {"delegation": True, "embassy": True}}, True, []),
    ({"stance_with_you": "war", "access": {"delegation": False, "embassy": False}}, False, []),
    ({"stance_with_you": "peace"}, None, []),                          # unknown: no button rather than a wrong one
])
def test_the_negotiation_buttons_follow_civs_rules(leader, ds, extra):
    assert [a["type"] for a in gw.talk_actions(leader, ds)] == ["ties", "deal", "pact"] + extra


def test_your_group_chats_have_invite_and_leave_and_whom_to_invite():
    st = {"me": {"id": 0}, "leaders": [{"id": 1, "leader": "Ганди"}, {"id": 2, "leader": "Пётр"}],
          "groups": [{"id": "g1", "name": "Союз", "members": [0, 1], "member_names": ["Вы", "Ганди"], "ever": [0, 1]},
                     {"id": "g2", "name": "Старый", "members": [1, 2], "member_names": ["Ганди", "Пётр"],
                      "ever": [0, 1, 2]}]}
    rows = {c["key"]: c for c in gw.channel_list(st)}
    assert [a["type"] for a in rows["g1"]["talks"]] == ["invite", "leave"]
    assert rows["g1"]["invite"] == [{"id": "2", "name": "Пётр"}]
    assert "talks" not in rows["g2"]                     # you left that one
    assert gw.window_view({**st, "proposals": [{"id": 3, "kind": "propose_deal"}, {"id": 4, "kind": "propose_friendship"}],
                           "pacts": []})["props"] == {3: {"deal": True}, 4: {}}


def test_negotiating_from_the_window_reaches_the_council():
    srv = demo_server()
    c = srv.c
    win = gw.GameWindow(srv, link=None)
    them = next(iter(c.agents))
    assert win._apply("trade", str(them), "") is None
    trade = win.out["trade"]
    assert trade["ok"] and trade["to"] == str(them) and trade["you_can_give"]["gold"] > 0
    assert win._apply("deal", str(them), json.dumps({"give": {"gold": 10}, "ask": {}, "note": "подарок"})) is None
    assert win._apply("pact_offer", str(them), json.dumps({"title": "Мир", "terms": "Не воевать", "turns": 10})) is None
    assert any(e.get("kind") == "message" and "Мир" in str(e.get("text")) for e in c.entries)
    assert win._apply("group_new", "Совет", json.dumps([them])) is None
    gid = win.out["select"]
    assert c.groups[gid]["name"] == "Совет" and them in c.groups[gid]["members"]
    other = [a for a in c.agents if a != them][0]
    assert win._apply("group_invite", gid, str(other)) is None and other in c.groups[gid]["members"]
    assert win._apply("group_leave", gid, "") is None and c.human_id not in c.groups[gid]["members"]
    refused = win._apply("pact_offer", "99", json.dumps({"title": "x", "terms": "y"}))
    assert refused["ch"] == "99" and refused["text"]
    settle(srv)


def test_a_counter_offer_starts_from_their_deal():
    srv = demo_server()
    c = srv.c
    them = next(iter(c.agents))
    res = c.game.apply(them, {"type": "propose_deal", "target": c.human_id, "give": {"gold": 20}, "ask": {"gold": 5}})
    win = gw.GameWindow(srv, link=None)
    win._apply("trade", str(them), str(res.proposal_id))
    assert win.out["trade"]["counter"] == {"id": res.proposal_id, "you_give": {"gold": 5}, "you_get": {"gold": 20}}


def test_the_window_gets_the_trade_options_and_the_new_chat_with_the_next_delivery():
    srv = demo_server()
    game = LuaGame()
    win = gw.GameWindow(srv, game)
    win.step(now=100)
    them = str(next(iter(srv.c.agents)))
    game.ex(f'Controls.OpenButton.callbacks[1](); SelectChannel("{them}")')
    game.ex('Click("TalkStack", 2)')                      # the deal form: Civ Council fetches the options...
    win.step(now=101)
    assert game.ev('RowWith("Золото (можно")') is not None   # ...and they're in the form at once
    settle(srv)


def test_an_offer_waiting_for_their_answer_shows_on_its_button():
    st = {"me": {"id": 0}, "diplomatic_service": False,
          "leaders": [{"id": 1, "leader": "Ганди", "stance_with_you": "declared_friends",
                       "access": {"delegation": False, "embassy": False}}],
          "my_offers": [{"id": 9, "to": 1, "kind": "propose_alliance"}, {"id": 10, "to": 1, "kind": "send_delegation"},
                        {"id": 11, "to": 1, "kind": "propose_deal"}]}
    gandhi = next(c for c in gw.channel_list(st) if c["key"] == "1")
    assert {a["type"]: a.get("pending", False) for a in gandhi["actions"]}["propose_alliance"] is True
    assert [(a["type"], a.get("pending", False)) for a in gandhi["talks"]] == \
        [("ties", False), ("deal", True), ("pact", False), ("send_delegation", True)]


def test_the_button_says_its_waiting_and_cant_be_pressed_again():
    game = LuaGame()
    actions = gw.leader_actions({"stance_with_you": "declared_friends"}, {"propose_alliance"})
    game.deliver(payload(channels=[{"key": "1", "kind": "leader", "section": "leaders", "title": "Ганди",
                                    "stance": "declared_friends", "actions": actions, "talks": []}]))
    opened(game)
    labels = game.rows("ActionInstance", "Button")
    assert labels[0] == "Ждём ответа…" and game.ev("IMS.ActionInstance.allocated[1].Button.disabled") is True
    game.ex('Click("ActionInstance", 1)')
    assert game.poll() == []


def test_a_click_marks_the_offer_as_waiting_at_once():
    game = LuaGame()
    game.deliver(talk_payload())
    opened(game)
    assert game.rows("ActionInstance", "Button")[0] == "Предложить дружбу"
    game.ex('Click("ActionInstance", 1)')
    assert game.poll() == [("act", "propose_friendship", "1")]
    assert game.rows("ActionInstance", "Button")[0] == "Ждём ответа…"   # before Civ Council's next delivery
    game.ex('Click("ActionInstance", 1)')
    assert game.poll() == []                                               # no second offer



def test_your_offer_says_its_waiting_and_outcomes_stand_out():
    game = LuaGame()
    game.deliver(talk_payload(my_offers={12: True}, items=[
        {"id": 1, "ch": "1", "kind": "message", "turn": 5, "mine": True, "offer": 12,
         "text": "Предлагаю тебе союз (предложение #12)."},
        {"id": 2, "ch": "1", "kind": "treaty", "turn": 5, "text": "Сделка #3 заключена: вы отдаёте: 5 золота."},
        {"id": 3, "ch": "1", "kind": "declined", "turn": 5, "text": "Ганди отклоняет вашу сделку #4."}]))
    opened(game)
    texts, notes = game.rows("ItemInstance", "Text"), game.rows("ItemInstance", "Note")
    assert "Ждём ответа…" in notes                                        # under your offer, till they answer
    assert "[COLOR_GREEN][ICON_CheckSuccess] Сделка #3 заключена: вы отдаёте: 5 золота.[ENDCOLOR]" in texts
    assert "[COLOR_Grey][ICON_CheckFail] Ганди отклоняет вашу сделку #4.[ENDCOLOR]" in texts
    game.deliver({"rev": 2, "my_offers": {}})
    assert "Ждём ответа…" not in game.rows("ItemInstance", "Note")


def test_the_window_knows_which_of_your_messages_is_an_offer():
    e = {"id": 5, "channel": 1, "kind": "message", "turn": 9, "sender": 0, "text": "🤝 I offer you an alliance (proposal #12)."}
    assert gw.item_view(e, 0, False)["offer"] == 12
    e2 = {**e, "text": "Привет, #12 это мой любимый номер"}
    assert "offer" not in gw.item_view(e2, 0, False)
    assert gw.window_view({"me": {"id": 0}, "my_offers": [{"id": 12, "to": 1, "kind": "propose_alliance"}],
                           "proposals": [], "pacts": []})["my_offers"] == {12: True}
    assert gw.status_view("Ганди is reflecting on the past…") == {"kind": "reflecting", "who": "Ганди"}


def test_notes_about_civs_own_ai_pop_ups_stay_out_of_your_chats():
    e = {"id": 7, "channel": 1, "kind": "info", "turn": 67, "sender": None,
         "text": "Civ's own AI sent you a warning for Ганди; Civ Council closed it (Ганди speaks for itself here)."}
    assert gw.item_view(e, 0, False) is None                      # an old one, still in the leader's chat
    assert gw.item_view({**e, "channel": "minds"}, 0, True) is not None   # with Spy, among the leaders' thoughts



def test_the_agreements_view_shows_whats_in_force():
    game = LuaGame()
    ties = {"ends_in": 12, "my_delegation": True, "my_embassy": False, "their_delegation": False, "their_embassy": False,
            "deals": [{"from_me": True, "kind": "resource", "name": "Слоновая кость", "amount": 1, "ends_in": 22},
                      {"from_me": False, "kind": "gold_per_turn", "amount": 5, "ends_in": 1},
                      {"from_me": False, "kind": "open_borders", "amount": 0, "ends_in": 21}],
            "pacts": [{"title": "Граница", "terms": "Не селиться за рекой", "status": "active", "mine": True, "left": 3},
                      {"title": "Союз", "terms": "Вместе против Петра", "status": "offered", "mine": True}]}
    leader = {**talk_payload()["channels"][1], "stance": "declared_friends", "ties": ties}
    game.deliver(payload(channels=[leader]))
    opened(game)
    assert game.ev("Controls.ChanSub.text") == "Друзья (ещё 12 ходов)  ·  Индия"
    game.ex('Click("TalkStack", 1)')
    assert game.ev("Controls.PanelTitle.text") == "Договорённости: Ганди"
    assert game.ev("Controls.PanelCancel:IsHidden()") is True and game.ev("Controls.PanelOK.text") == "Закрыть"
    shown = [x for x in game.rows("RowInstance", "Caption") if x]
    for line in ("Друзья (ещё 12 ходов)", "Ваша делегация у них: есть", "Их посольство у вас: нет",
                 "Вы отдаёте: Слоновая кость (ещё 22 хода)", "Ганди отдаёт: 5 золота за ход (ещё 1 ход)",
                 "Ганди отдаёт: Открытые границы (ещё 21 ход)", "«Граница»: Не селиться за рекой (ещё 3 хода)",
                 "«Союз»: Вместе против Петра (ждёт ответа)"):
        assert any(line in x for x in shown), line
    game.ex("Controls.PanelOK.callbacks[1]()")
    assert game.ev("Controls.Panel:IsHidden()") is True and game.poll() == []   # read only: nothing sent


def test_with_nothing_in_force_it_says_so():
    game = LuaGame()
    leader = {**talk_payload()["channels"][1], "ties": {"deals": [], "pacts": []}}
    game.deliver(payload(channels=[leader]))
    opened(game)
    game.ex('Click("TalkStack", 1)')
    shown = [x for x in game.rows("RowInstance", "Caption") if x]
    assert any("Действующих сделок нет" in x for x in shown) and any("Договоров нет" in x for x in shown)


def test_the_picks_card_has_the_government_and_the_cards():
    game = LuaGame()
    picks = {"government": {"pick": "GOVERNMENT_OLIGARCHY", "name": "Олигархия", "why": "больше военных слотов"},
             "policies": ["Агоге (военная)", "Городское планирование (экономическая)"]}
    game.deliver(payload(
        channels=payload()["channels"] + [{"key": "advisor", "kind": "advisor", "section": "channels"}],
        items=[{"id": 1, "ch": "advisor", "kind": "picks", "turn": 5, "text": "", "picks": picks}]))
    game.ex('Controls.OpenButton.callbacks[1](); SelectChannel("advisor")')
    assert game.rows("ItemInstance", "Text")[-1] == "[NEWLINE]".join([
        "[COLOR_LIGHTBLUE]Правительство[ENDCOLOR]", "Олигархия", "[COLOR_Grey]больше военных слотов[ENDCOLOR]", "",
        "[COLOR_LIGHTBLUE]Карточки политик[ENDCOLOR]", "• Агоге (военная)", "• Городское планирование (экономическая)"])
    keep = {"government": {"keep": True, "name": "Вождество", "why": "пока хватает"}}
    game.deliver({"rev": 2, "items": [{"id": 2, "ch": "advisor", "kind": "picks", "turn": 6, "text": "", "picks": keep}]})
    assert game.rows("ItemInstance", "Text")[-1].split("[NEWLINE]")[1] == "Оставить: Вождество"
