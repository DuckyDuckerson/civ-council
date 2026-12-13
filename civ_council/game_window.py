"""The Civ Council window inside Civ 6 (mod/CivCouncil): the browser's chats, in the game.

Civ's Lua has no network or files, so this side does the talking, through the tuner port. About once
a second it asks the window what you did there (messages, answers to offers, diplomacy buttons) and
hands that to the council exactly as the browser would; then it sends the window what changed: new
chat entries, the channel list, which offers are still open, who is thinking.

The window's Lua lives in its own UI context. It's reached from the InGame state through
ExposedMembers.CivCouncil, which the mod sets up, or failing that in its own Lua state. Without the
mod this finds no window and quietly checks again now and then.
"""
from __future__ import annotations

import json
import math
import re
import threading
import time

from . import words

WINDOW_STATE = "CivCouncil"   # the mod's UI context (its Lua state in the tuner's list)
HISTORY = 60                  # entries per chat sent when the window (re)starts
CHUNK_CHARS = 24000           # Lua source per call to the game
NOTIFY_KINDS = ("proposal", "pact", "membership")


# ---- Lua literals -----------------------------------------------------------------------
def lua_str(text) -> str:
    """A Lua string literal. Every byte outside printable ASCII is written as \\ddd, so UTF-8 text
    (Cyrillic) reaches the game byte for byte whatever the tuner does to its payload."""
    out = ['"']
    for b in str(text).encode("utf-8"):
        out.append(chr(b) if 32 <= b < 127 and b not in (34, 92) else f"\\{b:03d}")
    out.append('"')
    return "".join(out)


def lua_value(v) -> str:
    """Python value -> Lua literal. Dict entries that are None are left out (nil in Lua anyway)."""
    if v is None:
        return "nil"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return repr(v) if math.isfinite(v) else "0"
    if isinstance(v, str):
        return lua_str(v)
    if isinstance(v, (list, tuple)):
        return "{" + ",".join(lua_value(x) for x in v) + "}"
    if isinstance(v, dict):
        return "{" + ",".join(f"[{lua_value(k)}]={lua_value(x)}" for k, x in v.items() if x is not None) + "}"
    raise TypeError(f"can't send {type(v).__name__} to Lua")


def unhex(text: str) -> str:
    try:
        return bytes.fromhex(text).decode("utf-8", "replace")
    except ValueError:
        return ""


# ---- what the window shows -----------------------------------------------------------------
STATUS_PATTERNS = [
    (re.compile(r"^Your advisor is thinking"), "advisor_thinking"),
    (re.compile(r"^Your advisor is looking over"), "advisor_review"),
    (re.compile(r"^Getting to know the leaders"), "intro"),
    (re.compile(r"^(\d+) leaders? (?:is|are) planning a grand strategy"), "strategy"),
    (re.compile(r"^(\d+) leaders are thinking"), "many"),
    (re.compile(r"^(.+) is thinking…$"), "thinking"),
    (re.compile(r"^(.+) is reflecting on the past…$"), "reflecting"),
]


def status_view(status: str | None) -> dict:
    """The council's status line in a form the window words in its own language."""
    s = (status or "").strip()
    if not s:
        return {}
    for rx, kind in STATUS_PATTERNS:
        m = rx.match(s)
        if m:
            if kind in ("thinking", "reflecting"):
                return {"kind": kind, "who": m.group(1)}
            if kind in ("strategy", "many"):
                return {"kind": kind, "n": int(m.group(1))}
            return {"kind": kind}
    return {"text": s}


def leader_actions(leader: dict, pending=frozenset()) -> list[dict]:
    """The diplomacy buttons above a leader's chat, as on the browser page. An offer of yours still waiting for
    their answer (`pending`, by kind) shows as such, and can't be sent again."""
    s = leader.get("stance_with_you")
    acts: list[dict] = []

    def add(kind: str, danger: bool = False) -> None:
        acts.append({"type": kind, "danger": danger, **({"pending": True} if kind in pending else {})})

    if s == "war":
        add("make_peace")
    if s == "peace":
        add("propose_friendship")
    if s in ("peace", "declared_friends"):
        add("propose_alliance")
    if s in ("declared_friends", "allied"):
        add("break_alliance", True)
    if not leader.get("you_denounced_them"):
        add("denounce", True)
    if s in ("peace", "declared_friends"):
        add("declare_war", True)
    return acts


def talk_actions(leader: dict, diplomatic_service: bool | None, pending=frozenset()) -> list[dict]:
    """The negotiation buttons under the diplomacy ones: a deal, a pact, and Civ's delegation (before Diplomatic
    Service) or embassy (after it), where you have none yet. Your gold goes only if they accept."""
    kinds = ["ties", "deal", "pact"]   # what's in force with them, then new offers
    acc = leader.get("access")
    if isinstance(acc, dict) and diplomatic_service is not None and leader.get("stance_with_you") != "war":
        if not diplomatic_service and not acc.get("delegation"):
            kinds.append("send_delegation")
        elif diplomatic_service and not acc.get("embassy"):
            kinds.append("open_embassy")
    waiting = {"deal": "propose_deal"}
    return [{"type": k, **({"pending": True} if waiting.get(k, k) in pending else {})} for k in kinds]


def channel_list(st: dict) -> list[dict]:
    """The chats on the left, in the browser's order: channels, your group chats, secret ones (Spy), leaders."""
    me, spy = st["me"]["id"], bool(st.get("spy"))
    out = [{"key": "world", "kind": "world", "section": "channels"},
           {"key": "news", "kind": "news", "section": "channels"}]
    if st.get("advisor"):
        out.append({"key": "advisor", "kind": "advisor", "section": "channels"})
    if spy:
        out += [{"key": "spy", "kind": "spy", "section": "channels"},
                {"key": "minds", "kind": "minds", "section": "channels"}]
    for secret in (False, True):
        if secret and not spy:
            break
        for g in st.get("groups", []):
            members = list(g.get("members") or [])
            was = me in (g.get("ever") or members)
            if was == secret:
                continue
            member = me in members and not g.get("closed")
            names = list(g.get("member_names") or [])
            others = [n for i, n in zip(members, names) if i != me]
            row = {"key": str(g["id"]), "kind": "group", "section": "secret" if secret else "groups",
                   "title": g.get("name") or str(g["id"]), "sub": ", ".join(others),
                   "state": "closed" if g.get("closed") else "left" if was and not member else None,
                   "can_write": member}
            if member:   # invite someone you've met, or walk out
                row["talks"] = [{"type": "invite"}, {"type": "leave", "danger": True}]
                row["invite"] = [{"id": str(x["id"]), "name": x["leader"]} for x in st.get("leaders", [])
                                 if x["id"] not in members]
            out.append(row)
    for leader in st.get("leaders", []):
        pending = {o["kind"] for o in st.get("my_offers", []) if o.get("to") == leader["id"]}   # yours, unanswered
        out.append({"key": str(leader["id"]), "kind": "leader", "section": "leaders", "title": leader["leader"],
                    "sub": leader.get("civ") or "", "stance": leader.get("stance_with_you") or "peace",
                    "denounced": bool(leader.get("they_denounced_you")), "actions": leader_actions(leader, pending),
                    "talks": talk_actions(leader, st.get("diplomatic_service"), pending),
                    **({"ties": leader["ties"]} if leader.get("ties") else {})})
    for dead in st.get("eliminated", []):
        out.append({"key": str(dead["id"]), "kind": "dead", "section": "leaders", "title": dead["leader"],
                    "sub": dead.get("civ") or ""})
    return out


def for_me(e: dict, me: int) -> bool:
    """Worth a chime and an unread mark: someone wrote to you or made you an offer (the page's rule)."""
    sender = e.get("sender")
    if e.get("advisor"):
        return e.get("kind") in ("message", "picks") and sender != me
    if sender is None or sender == me:
        return False
    if str(e.get("channel")) in ("spy", "minds") or e.get("secret"):
        return False
    kind = e.get("kind")
    if kind in NOTIFY_KINDS:
        return True
    if kind == "error":
        return isinstance(e.get("channel"), int)   # an offer to you that failed or expired
    return kind == "message"


def news_text(e: dict) -> str:
    lines = []
    for sec in e.get("sections") or []:
        lines.append(str(sec.get("title", "")))
        lines += [f"• {item}" for item in sec.get("items", [])]
    return "\n".join(lines) or str(e.get("text") or "")


def picks_text(p: dict) -> str:
    out = [str(p["headline"])] if p.get("headline") else []
    for label, key in (("Research", "research"), ("Civic", "civic")):
        v = p.get(key)
        if isinstance(v, dict) and v.get("pick"):
            out.append(f"{label}: {v['pick']}" + (f" ({v['why']})" if v.get("why") else ""))
    if p.get("cities"):
        out.append("Cities:")
        out += [f"• {x.get('city')}: {x.get('build')}" + (f" ({x['why']})" if x.get("why") else "") for x in p["cities"]]
    if p.get("diplomacy"):
        out.append("Diplomacy:")
        out += [f"• {x}" for x in p["diplomacy"]]
    if p.get("watch_out"):
        out.append("Watch out:")
        out += [f"! {x}" for x in p["watch_out"]]
    return "\n".join(out)


def item_view(e: dict, me: int, spy: bool) -> dict | None:
    """One chat entry as the window draws it, or None where the browser wouldn't show it either."""
    if e.get("secret") and not spy:
        return None
    ch, kind, sender = str(e.get("channel")), e.get("kind") or "line", e.get("sender")
    if kind == "turn":
        ch = "world"
    if ch == "minds" and ((kind == "thought" and e.get("quiet")) or (kind == "orders" and sender is None)):
        return None   # the browser hides these quiet ones too
    if kind == "info" and ch != "minds" and str(e.get("text") or "").startswith("Civ's own AI sent you"):
        return None   # a pop-up of Civ's own AI that Civ Council closed: nothing for you to do (older chats kept these)
    if ch == "spy" and kind in ("proposal", "pact"):
        kind = "line"
    # Civ's fonts have no emoji: they'd show as boxes
    it = {"id": int(e["id"]), "ch": ch, "kind": kind, "turn": e.get("turn"), "text": words.plain(e.get("text") or "")}
    if sender is not None and sender == me:
        it["mine"] = True
        offer = YOUR_OFFER.match(it["text"]) if kind == "message" else None
        if offer:
            it["offer"] = int(offer.group(1) or offer.group(2))
    who = e.get("sender_name")
    if ch == "spy" and e.get("to_name"):
        who = f"{e.get('sender_name')} → {e['to_name']}"
    if kind == "thought":
        who = " · ".join(str(x) for x in (e.get("sender_name"), e.get("model"), e.get("why")) if x)
    if who:
        it["who"] = words.plain(who)
    if isinstance(e.get("reply_to"), dict):
        it["quote"] = words.plain(f"{e['reply_to'].get('name', '')}: {e['reply_to'].get('text', '')}")
    if e.get("rumor_about"):
        it["rumor"] = str(e["rumor_about"])
    if kind == "proposal" and e.get("proposal_id") is not None:
        it["prop"] = int(e["proposal_id"])
    if kind == "pact" and e.get("pact_id") is not None:
        it["pact"] = f"pact-{e['pact_id']}"
    if kind == "news":
        it["text"] = news_text(e)
    if kind == "picks":
        it["text"] = picks_text(e.get("picks") or {})   # a fallback: the window words the card itself
        if isinstance(e.get("picks"), dict):
            it["picks"] = e["picks"]
    if kind == "turn":
        it["text"] = ""   # the window says "Turn N" in its own language
    if for_me(e, me):
        it["notify"] = True
    return it


def offers_view(st: dict) -> tuple[dict, dict]:
    """Offers to you still open (by proposal id) and your pacts (by pact id), for the cards' buttons."""
    props = {int(p["id"]): {**({"expires": p["expires_in"]} if p.get("expires_in") is not None else {}),
                            **({"deal": True} if p.get("kind") == "propose_deal" else {})}   # a deal: counter it
             for p in st.get("proposals", [])}
    pacts = {}
    for p in st.get("pacts", []):
        needs = p["needs_you"] if "needs_you" in p else not p.get("from_me")
        is_open = p.get("status") == "offered" and bool(needs)
        v = {"open": is_open, "status": p.get("status")}
        if is_open and p.get("expires_in") is not None:
            v["expires"] = p["expires_in"]
        if p.get("status") == "offered" and p.get("group") and not is_open:
            v["waiting"] = ", ".join(p.get("waiting_for") or [])
        pacts[str(p["id"])] = v
    return props, pacts


def window_view(st: dict) -> dict:
    """Everything the window shows besides the chat entries themselves."""
    props, pacts = offers_view(st)
    return {"turn": st.get("turn"), "channels": channel_list(st), "props": props, "pacts": pacts,
            "status": status_view(st.get("status")), "advisor_status": status_view(st.get("advisor_status")),
            "met": [{"id": str(x["id"]), "name": x["leader"]} for x in st.get("leaders", [])],   # for a new group chat
            "my_offers": {int(o["id"]): True for o in st.get("my_offers", [])},   # yours, still awaiting an answer
            # Next Turn waits while the council thinks, and until it has seen your turn begin (ActionPanel_CivCouncil)
            "thinking": bool(st.get("thinking")),
            **({"seen_turn": int(st["seen_turn"])} if st.get("seen_turn") is not None else {})}


TRANSLATED_KINDS = ("news", "event", "info", "war", "treaty", "declined", "membership", "error", "line", "proposal",
                    "pact")
# Your offers as Civ Council words them in your chat (see Council.offer_*): the proposal id, to say "awaiting answer"
YOUR_OFFER = re.compile(r"^(?:Deal offer|Peace offer|Counter-offer|Delegation offer|Embassy offer) #(\d+)|"
                        r"^I offer you .+ \(proposal #(\d+)\)\.$")
LATIN = re.compile(r"[A-Za-z]{3,}")   # a line with English words in it (names in the game's language have none)


def translatable_lines(it: dict) -> list[tuple[str, str]] | None:
    """An entry Civ Council's own code wrote (news, events, offers), as (bullet, text) lines; None if there's
    nothing English in it. Messages, thoughts and picks are the models' own words, already in the language."""
    if it.get("kind") not in TRANSLATED_KINDS or not it.get("text"):
        return None
    lines = []
    for line in str(it["text"]).split("\n"):
        bullet = next((b for b in ("• ", "! ") if line.startswith(b)), "")
        lines.append((bullet, line[len(bullet):]))
    return lines if any(LATIN.search(t) for _, t in lines) else None


def recent(items: list[dict], per_chat: int = HISTORY) -> list[dict]:
    """The last `per_chat` entries of every chat, in their original order."""
    seen: dict[str, int] = {}
    keep = []
    for it in reversed(items):
        if seen.get(it["ch"], 0) < per_chat:
            seen[it["ch"]] = seen.get(it["ch"], 0) + 1
            keep.append(it)
    return keep[::-1]


# ---- talking to the game ----------------------------------------------------------------------
def parse_poll(lines: list[str]) -> tuple[tuple[str, int, str] | None, list[tuple[str, str, str]]]:
    """The window's answer to Poll(): (session, rev, boot) and the events, put back together from parts."""
    hello = None
    parts: dict[str, dict] = {}
    order: list[str] = []
    for line in lines:
        if line.startswith("CCW|"):
            f = line.split("|")
            if len(f) >= 4:
                try:
                    hello = (f[1], int(f[2]), unhex(f[3]))
                except ValueError:
                    hello = (f[1], 0, unhex(f[3]))
        elif line.startswith("CCQ|"):
            f = line.split("|")
            if len(f) < 5:
                continue
            seq, i, n, chunk = f[1], f[2], f[3], f[4].strip()
            if seq not in parts:
                parts[seq] = {"n": int(n) if n.isdigit() else 1, "parts": {}}
                order.append(seq)
            if i.isdigit():
                parts[seq]["parts"][int(i)] = chunk
    events = []
    for seq in order:
        p = parts[seq]
        if len(p["parts"]) < p["n"]:
            continue   # a part went missing: drop the event rather than guess
        raw = bytes.fromhex("".join(p["parts"][i] for i in sorted(p["parts"])))
        fields = [x.decode("utf-8", "replace") for x in raw.split(b"\0")]
        if len(fields) == 3:
            events.append((fields[0], fields[1], fields[2]))
    return hello, events


class GameWindow:
    """Keeps the in-game window (mod/CivCouncil) in step with the council. Runs on its own thread."""

    def __init__(self, server, link, poll: float = 1.0, refresh: float = 2.0, probe_every: float = 10.0,
                 names_every: float = 60.0, busy_poll: float = 2.5):
        self.server, self.link = server, link
        self.poll, self.refresh, self.probe_every = poll, refresh, probe_every
        # While the council thinks, the window is asked less often: the game has one channel, and every poll holds
        # up the leaders' briefings. Under the window's 6 s "Civ Council isn't running" (CivCouncil.lua LINK_QUIET)
        self.busy_poll = busy_poll
        self.names: dict[str, str] = {}   # TECH_X and the like as the game names them (the leaders' orders lines)
        self.names_at, self.names_every = -1e9, names_every   # when they were last asked for; again if none came
        self.route: str | None = None   # "ingame" (ExposedMembers) or "direct" (the window's own state)
        self.session: str | None = None
        self.rev = 0
        self.sent_id = 0
        self.last_view: dict | None = None
        self.last_refresh = 0.0
        self.last_probe = -1e9
        self.out: dict = {}   # one-off news for the window with the next delivery: trade options, a chat to open
        self.unknown: set[str] = set()   # lines the phrase table had no template for (logged once)
        self._stop = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True, name="civ-council-window").start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.step()
            except Exception:   # the game loading, busy or gone: try again shortly
                self.route = None
            self._stop.wait(self.interval())

    def interval(self) -> float:
        """Seconds to the next poll: once a second, every busy_poll seconds while the council thinks."""
        srv = self.server
        busy = getattr(srv, "pending", 0) > 0 or getattr(srv, "advisor_pending", 0) > 0
        return max(self.poll, self.busy_poll) if busy else self.poll

    # ---- one tick -------------------------------------------------------------------------
    def step(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        if self.route is None:
            if now - self.last_probe < self.probe_every:
                return
            self.last_probe = now
            self.route = self._find()
            if self.route is None:
                return
        hello, events = parse_poll(self._call("Poll()"))
        if hello is None:   # the window went away (a save loading, the mod turned off)
            self.route = None
            return
        session, _rev, boot = hello
        notice = None
        for kind, a, b in events:
            notice = self._apply(kind, a, b) or notice
        if session != self.session or boot != self.server.boot:
            self.session = session
            self._send_all(notice)
            self.last_refresh = now
        elif events or now - self.last_refresh >= self.refresh:
            self._send_changes(notice)
            self.last_refresh = now

    def _find(self) -> str | None:
        """Where the window answers: through ExposedMembers from InGame, else in its own Lua state."""
        lines = self.link.run('print("CCR|" .. tostring(ExposedMembers ~= nil and ExposedMembers.CivCouncil ~= nil))',
                              ui=True)
        if "CCR|true" in lines:
            return "ingame"
        run_in = getattr(self.link, "run_in", None)
        if run_in is not None:
            lines = run_in(WINDOW_STATE, 'print("CCR|" .. tostring(CC_Poll ~= nil))')
            if lines and "CCR|true" in lines:
                return "direct"
        return None

    def _call(self, call: str) -> list[str]:
        if self.route == "direct":
            return self.link.run_in(WINDOW_STATE, "CC_" + call) or []
        return self.link.run("if ExposedMembers.CivCouncil == nil then return end\nExposedMembers.CivCouncil." + call,
                             ui=True)

    # ---- what you did in the window ---------------------------------------------------------
    def _apply(self, kind: str, a: str, b: str) -> dict | None:
        """Hand one event to the council like the browser would. A refusal comes back as a notice."""
        handle = self.server.handle
        try:
            if kind == "say":
                res = handle("/api/advisor", {"text": b}) if a == "advisor" else handle("/api/say", {"to": a, "text": b})
            elif kind == "respond":
                res = handle("/api/respond", {"id": int(a), "accept": b == "1"})
            elif kind == "pact":
                res = handle("/api/pact_answer", {"id": a, "accept": b == "1"})
            elif kind == "act":
                res = handle("/api/act", {"type": a, "target": int(b)})
            elif kind == "trade":   # the deal form opened: what each side could put in (and their offer, to counter)
                self.out["trade"] = self._trade(a, b)
                return None
            elif kind == "deal":
                d = json.loads(b or "{}")
                res = handle("/api/deal", {"to": int(a), "give": d.get("give") or {}, "ask": d.get("ask") or {},
                                           "note": str(d.get("note") or ""), "counter_to": d.get("counter_to")})
            elif kind == "pact_offer":
                d = json.loads(b or "{}")
                res = handle("/api/pact", {"to": int(a), "title": d.get("title"), "terms": d.get("terms"),
                                           "turns": d.get("turns"), "note": str(d.get("note") or "")})
            elif kind == "group_new":
                res = handle("/api/group", {"name": a, "members": json.loads(b or "[]")})
                if res.get("ok") and isinstance(res.get("group"), dict):
                    self.out["select"] = str(res["group"]["id"])   # the new chat opens
            elif kind == "group_invite":
                res = handle("/api/group_invite", {"id": a, "member": int(b)})
            elif kind == "group_leave":
                res = handle("/api/group_leave", {"id": a})
            else:
                return None
        except (ValueError, KeyError, TypeError) as e:
            res = {"ok": False, "error": str(e)}
        if res.get("ok"):
            return None
        ch = b if kind == "act" else None if kind in ("respond", "pact", "group_new") else a
        return {"ch": ch, "text": self._say(str(res.get("error") or ""))}

    def _trade(self, to: str, counter: str) -> dict:
        """What you and that leader could put in a deal, as Civ's trade screen lists it; with `counter`, the
        id of their deal offer the form starts from (what they'd give, what they asked)."""
        try:
            out = {"to": str(int(to)), **self.server.trade(int(to))}
        except (TypeError, ValueError) as e:
            return {"to": str(to), "ok": False, "error": self._say(str(e))}
        if not out.get("ok"):
            out["error"] = self._say(str(out.get("error") or ""))
        if str(counter or "").isdigit():
            c = self.server.c
            theirs = next((q for q in c.game.pending_proposals(c.human_id)
                           if q.id == int(counter) and q.kind == "propose_deal"), None)
            if theirs is not None:
                out["counter"] = {"id": theirs.id, "you_give": theirs.terms.get("ask") or {},
                                  "you_get": theirs.terms.get("give") or {}}
        return out

    def _say(self, text: str) -> str:
        """A line of Civ Council's own for the window (a refusal, a note), in the game's language."""
        return self._tr(text)

    # ---- what changed, to the window ------------------------------------------------------------
    def _items(self, st: dict) -> list[dict]:
        me, spy = st["me"]["id"], bool(st.get("spy"))
        return [it for it in (item_view(e, me, spy) for e in st.get("entries", [])) if it is not None]

    def _send_all(self, notice: dict | None = None) -> None:
        st = self.server.state(0)
        entries = st.get("entries", [])
        self.sent_id = max((e["id"] for e in entries), default=0)
        view = window_view(st)
        self.rev += 1
        head = {"reset": True, "boot": self.server.boot, "rev": self.rev, **view, **self._take_out()}
        if notice:
            head["notice"] = notice
        items = recent(self._items(st))
        self._localize(items)
        self._deliver(head, items)
        self.last_view = view

    def _send_changes(self, notice: dict | None = None) -> None:
        st = self.server.state(self.sent_id)
        entries = st.get("entries", [])
        if entries:
            self.sent_id = max(self.sent_id, max(e["id"] for e in entries))
        items = self._items(st)
        self._localize(items)
        view = window_view(st)
        if not items and view == self.last_view and not notice and not self.out:
            return
        self.rev += 1
        head = {"rev": self.rev, **view, **self._take_out()}
        if notice:
            head["notice"] = notice
        self._deliver(head, items)
        self.last_view = view

    def _take_out(self) -> dict:
        out, self.out = self.out, {}
        return out

    # ---- Civ Council's English lines, in the game's language ---------------------------------
    def _lang(self) -> str:
        try:
            return self.server.c.lang()
        except Exception:   # an offline demo or the game busy: as Civ Council wrote it
            return "en"

    def _tr(self, text: str) -> str:
        """One of Civ Council's lines in the game's language, from its phrase table (words.py); a line the table
        doesn't know as it is (logged once, for a template to be added)."""
        if not LATIN.search(text):
            return text
        lang = self._lang()
        said = words.localize(text, lang)
        if said is not None:
            return said
        self._unknown(lang, text)
        return text

    def _unknown(self, lang: str, text: str) -> None:
        if lang != "en" and text not in self.unknown:   # a line the phrase table should learn: logged once
            self.unknown.add(text)
            print(f"[words] no {lang} template for: {text}", flush=True)

    def _names(self) -> dict[str, str]:
        """The game's names for the codes in the leaders' orders (TECH_X...): read once, again a minute later if
        the game was busy."""
        if not self.names and time.time() - self.names_at >= self.names_every:
            self.names_at = time.time()
            read = getattr(getattr(self.server.c, "game", None), "type_names", None)
            if not callable(read):   # an offline game: no names to read
                return self.names
            try:
                self.names = dict(read())
                print(f"[window] the game's names for {len(self.names)} types (leaders' orders)", flush=True)
            except Exception as e:   # the game busy: the codes stay codes this time
                self.names = {}
                print(f"[window] the game's names aren't readable yet: {e}", flush=True)
        return self.names

    def _localize(self, items: list[dict]) -> None:
        """Lines Civ Council wrote in English, in the game's language, before they go out: from the phrase
        table at once. The leaders' and the advisor's own words are in the game's language already."""
        lang = self._lang()
        for it in items:
            if it.get("kind") == "message" and (it.get("mine") or not it.get("who")):   # worded by Civ Council
                said = words.localize(it["text"], lang)
                if said is not None:
                    it["text"] = said
                continue
            if it.get("kind") == "orders":   # a leader's orders and what came of them (Minds)
                said, unknown = words.localize_orders(it["text"], lang, self._names())
                if said is not None:
                    it["text"] = said
                for part in unknown:
                    self._unknown(lang, part)
                continue
            lines = translatable_lines(it)
            if lines:
                it["text"] = "\n".join(p + self._tr(t) for p, t in lines)

    def _deliver(self, head: dict, items: list[dict]) -> None:
        """Send the window `head` and the items, in calls small enough for the tuner."""
        batch: list[dict] = []
        size = len(lua_value(head))
        first = True
        for it in items:
            lit = lua_value(it)
            if batch and size + len(lit) > CHUNK_CHARS:
                self._call_deliver(head if first else {"rev": head["rev"]}, batch)
                first, batch, size = False, [], 0
            batch.append(it)
            size += len(lit) + 1
        self._call_deliver(head if first else {"rev": head["rev"]}, batch)

    def _call_deliver(self, head: dict, items: list[dict]) -> None:
        self._call("Deliver(" + lua_value({**head, "items": items}) + ")")
