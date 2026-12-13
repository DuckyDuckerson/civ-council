"""Your advisor: a Claude that works for you, not for a rival.

It knows only what you'd know (your empire, the leaders you've met, what they've said to you and in public,
the world news you'd hear), never the leaders' private talk or their trust in you. You chat with it in the
browser's Advisor channel, and at the start of each of your turns it gives its own picks (research, civic,
what each city should build, diplomacy) alongside Civ's own recommendations.

Fog of war: of a leader you've met it gets what Civ itself shows you (the leader ribbon, World Rankings, the
leader screen, public news), their cities only where you've seen them, and their units only in your sight. A civ
you haven't met is never named. It writes in the game's language.
"""
from __future__ import annotations

import json
import re
import time
from collections import Counter

from .game import proposal_label

ADVISOR = "advisor"     # the browser channel
LANGUAGES = {"ru": "Russian", "en": "English", "de": "German", "fr": "French", "es": "Spanish", "it": "Italian",
             "pl": "Polish", "pt": "Portuguese", "ja": "Japanese", "ko": "Korean", "zh": "Chinese"}

# What Civ itself shows about a civ you've met: the leader ribbon (score, military, gold, faith, science,
# culture), World Rankings (techs researched, religion), the leader screen (government, relationship,
# grievances, agreements, trade) and news everyone gets (wonders, conquests). Civ Council's leaders get more
# (every city, the whole army, districts...): that stays out of your advisor's view.
VISIBLE_ABOUT_OTHERS = (
    "id", "leader", "civ", "is_human", "stance_with_you", "you_denounced_them", "they_denounced_you", "score",
    "military", "gold", "faith", "science_per_turn", "culture_per_turn", "techs_known", "religion", "wonders",
    "government", "era", "age", "trade_routes_between_you", "grievances", "alliance_ends_in_turns",
    "friendship_ends_in_turns", "your_friendship_renewal", "cities_they_conquered", "your_peoples_feelings",
    "their_feelings_about_you", "feelings_total", "city_states_backing_them")
UNMET = "a civ you haven't met"


def fair_view(other: dict, seen: dict | None) -> dict:
    """A leader you've met, as you could know them. `seen` is the game's fog-of-war read (Civ6Game.seen_by):
    their cities on tiles you've revealed, their units in your sight. Without one, both are left out."""
    out = {k: other[k] for k in VISIBLE_ABOUT_OTHERS if k in other}
    if seen is None:
        return out
    cid = other.get("id")
    names = seen.get("cities", {}).get(cid, set())
    cities = [c for c in other.get("their_cities", []) if str(c).split(" (")[0] in names]
    if cities:
        out["their_cities_you_have_seen"] = cities
    close = [c for c in other.get("cities_close_to_yours", [])
             if (m := re.match(r"their (.+) is \d+ tiles from your ", str(c))) and m.group(1) in names]
    if close:
        out["cities_close_to_yours"] = close
    units = seen.get("units", {}).get(cid, [])
    for key, near in (("their_units_you_see_near_your_cities", True), ("their_units_you_see_elsewhere", False)):
        count = Counter(name for name, by_you in units if by_you == near)
        if count:
            out[key] = ", ".join(f"{n} {name}" for name, n in count.most_common())
    return out


def fair_sites(sites, known: set[str]) -> list:
    """The city sites the game offers, naming among the civs on their continent only those `known` (met, and
    their cities seen). Civ Council's leaders get every civ there: you'd have no way to know of the others."""
    out = []
    for site in sites if isinstance(sites, list) else []:
        if not isinstance(site, dict):
            continue
        site = dict(site)
        civs = [c for c in site.get("other_civs_on_this_continent") or [] if c in known]
        if civs:
            site["other_civs_on_this_continent"] = civs
        else:
            site.pop("other_civs_on_this_continent", None)
        if site.get("next_to_borders_of"):   # borders you see, of civs you may not have met: name only the met
            site["next_to_borders_of"] = sorted({c if c in known or c == "a city-state" else "a civ you haven't met"
                                                 for c in site["next_to_borders_of"]})
        out.append(site)
    return out


def hide_unmet(value, names: list[str]):
    """`value` with every name of a civ you haven't met replaced, through lists and dicts (Congress votes)."""
    if isinstance(value, str):
        for name in names:
            value = value.replace(name, UNMET)
        return value
    if isinstance(value, list):
        return [hide_unmet(v, names) for v in value]
    if isinstance(value, dict):
        return {k: hide_unmet(v, names) for k, v in value.items()}
    return value
ADVISOR_NAME = "Advisor"

SYSTEM = """You are the human player's own advisor in a game of Civilization VI. You work for them alone.
The AI leaders they deal with are rivals played by other AIs, with their own agendas: they may bluff, flatter or
lie. Be the honest, sharp counselor a ruler wants: say what you'd do and why, warn about danger, call out an
offer that's bad for them, and say plainly when you don't know.

You only know what the player knows: their empire, the leaders they've met, what those leaders said to them and
in public, and the world news they'd hear. You never see the leaders' private talk. Never invent facts about
the map, units or other civs; when you're inferring, say so.

How this game works (Civ Council): the human plays Civ 6 normally and chats with the AI leaders in a browser.
Leaders can make deals, pacts (agreements in words that Civ doesn't enforce), group pacts, and war or peace.
Envoys can't be withdrawn by anyone, and AI civs can't move their governors. Talk like a person: short, plain,
no headers or bullet walls unless asked for a list. Use the player's own words for things."""

PICKS_TASK = """It's the start of the player's turn. Give your own recommendations, next to Civ's built-in ones.
Reply with ONE JSON object and nothing else:
{
  "headline": "one sentence: the most important thing this turn",
  "research": {"pick": "<a key of options.can_research, e.g. TECH_POTTERY>", "why": "short"},
  "civic": {"pick": "<a key of options.can_study, e.g. CIVIC_CODE_OF_LAWS>", "why": "short"},
  "cities": [{"city": "<one of your cities>", "build": "<what it should produce next>", "why": "short"}],
  "diplomacy": ["<at most 3 short, concrete moves or warnings about the leaders>"],
  "watch_out": ["<at most 2 dangers, only if real>"],
  "settle": {"tile": <the "tile" of one of options.city_sites>, "where": "where it is, in words: direction and distance from your city, what's there", "why": "short"},
  "government": {"pick": "<a type from options.government.governments, or KEEP>", "why": "short"},
  "policies": ["<a card from options.policy_cards.cards_you_can_slot> (<its slot>)"]
}
Pick research and civics only from the options given (leave a field out if there are none). Name 2-4 cities that
most need a decision, not every city. Give "settle" only when a settler is ready or being built: that site is
marked on the player's map with a pin, so in your other words just call it the site marked on the map.
Give "government" only when options.government.can_change_now says yes: switch (to which, by its slots and bonus)
or KEEP the current one. Give "policies" only when options.policy_cards.changing_cards_now says yes: the cards to
put in, by name, fitting the slots of the government you advise.
Be concrete and brief: the player reads this as a card at a glance. Every "why" is one short sentence (at most
12 words), every "build" a few words, every diplomacy and watch_out item one sentence (at most 20 words).
No parentheses inside them."""

ASK_TASK = """The player just asked you something (the last line of your conversation). Answer it as their
advisor, in 1-5 short sentences unless they asked for detail. Reply with plain text only."""

MAX_TALK = 16   # past advisor exchanges it remembers


def _name(game, cid) -> str:
    try:
        return game.civ(cid).leader
    except (KeyError, ValueError):
        return str(cid)


class Advisor:
    def __init__(self, client, usage_log: list | None = None):
        self.client = client
        self._card: tuple = (None, None)   # (client, its card client)
        self.usage_log = usage_log
        self.last_picks: dict | None = None
        self.names: dict[str, str] = {}   # TECH_/CIVIC_ type -> its name in the game's language (from options)
        self.current: dict[str, str | None] = {}   # what you're researching and studying now (from options)
        self.building: dict[str, str] = {}         # city -> what it's building now (from the game)
        self.sites: dict = {}                      # tile -> city site the game offers (options.city_sites)
        self.govs: dict[str, str] = {}             # GOVERNMENT_ type -> its name, the ones you've unlocked
        self.gov_now: tuple[str | None, str | None] = (None, None)   # your government now: (type, name)
        self.gov_can = False                       # it can be changed this turn
        self.cards_free = False                    # policy cards can be changed this turn, for free

    # ---- what it knows ---------------------------------------------------------------
    def context(self, council) -> dict:
        """Everything the player would know, and nothing they wouldn't."""
        game, me = council.game, council.human_id
        snap = game.snapshot(me)
        seen = None
        look = getattr(game, "seen_by", None)
        if look is not None:
            try:
                seen = look(me)
            except Exception:   # the game busy: what only the fog-of-war read could tell is left out
                seen = None
        missing: list[str] = []   # what the game didn't give this time: the advisor says so rather than guess
        if seen is None and look is not None:
            missing.append("what you see of other civs (fog of war)")
        others = snap.get("others", [])
        known = {me} | {o.get("id") for o in others}
        unmet = sorted({x for c in game.civs() if c.id not in known for x in (c.leader, c.name) if x},
                       key=len, reverse=True)
        you = snap.get("you")
        if isinstance(you, dict):
            # Barbarians near your cities as the game counts them, fog or not: what you see of them comes below
            you = {k: v for k, v in you.items() if k != "barbarians_near_you"}
            army = getattr(game, "military_view", None)
            if army is not None:
                try:   # where your units stand, and the armed units and camps you see near your cities
                    you.update(army(me))
                except Exception:   # the game busy: that's left out this time
                    missing.append("where your units are")
        ctx = {"turn": snap.get("turn"), "you": you,
               "leaders_you_have_met": [fair_view(o, seen) for o in others],
               "world": hide_unmet({"wars": snap.get("world_wars"), "alliances": snap.get("world_alliances"),
                                    "recent_events": snap.get("recent_events")}, unmet)}
        for k in ("headlines", "how_to_win", "city_states", "world_congress"):
            if snap.get(k):
                value = snap[k]
                if k == "headlines":   # Civ doesn't tell you anyone's nuclear arsenal
                    value = [h for h in value if "has nuclear weapons" not in h]
                ctx[k] = hide_unmet(value, unmet)
        options = getattr(game, "steering_options", None)
        if options:
            try:
                o = options(me)
                ctx["options"] = {k: o.get(k) for k in ("researching", "can_research", "studying", "can_study",
                                                        "government", "envoys_to_send", "city_states_you_know",
                                                        "settlers", "city_sites", "trade_options")
                                  if o.get(k) not in (None, [], {})}
                # Who else is on a site's continent: only leaders you've met and whose cities you've seen
                known = {x.get("leader") for x in others
                         if seen is not None and seen.get("cities", {}).get(x.get("id"))}
                if "city_sites" in ctx["options"]:
                    ctx["options"]["city_sites"] = fair_sites(ctx["options"]["city_sites"], known)
                ctx["options"] = hide_unmet(ctx["options"], unmet)
                for k in ("can_research", "can_study"):
                    if isinstance(o.get(k), dict):
                        self.names.update({str(t): str(n) for t, n in o[k].items()})
                self.current = {"research": o.get("researching"), "civic": o.get("studying")}
                self.sites = {s.get("tile"): s for s in (o.get("city_sites") or []) if isinstance(s, dict)}
            except Exception:   # the game busy: at least the research and civics, from a lighter read
                light = getattr(game, "research_options", None)
                try:
                    o = light(me) if light else None
                except Exception:
                    o = None
                if o:
                    ctx["options"] = {k: v for k, v in o.items() if v not in (None, [], {})}
                    self.current = {"research": o.get("researching"), "civic": o.get("studying")}
                    missing.append("city sites, trade options, envoys and government")
                else:
                    missing.append("what you can research and study, city sites, trade options")
        self.building = {}
        prod = getattr(game, "production", None)
        if prod:   # what your cities build now, and your settlers, builders...
            try:
                p = prod(me)
                ctx["your_production"] = p
                self.building = {city: str(what).split(" (")[0] for city, what in p["cities_are_building"].items()}
            except Exception:
                missing.append("what your cities are building")
        can_build = getattr(game, "city_options", None)
        if can_build:   # what each city could start now, as Civ's production panel lists it
            try:
                ctx["what_your_cities_can_build_now"] = can_build(me)
            except Exception:
                missing.append("what your cities can build")
        # The choices Civ puts in front of you, as its own screens list them
        for key, read in (("policy_cards", "policies"), ("pantheon", "pantheon_options"),
                          ("government", "government_options")):   # (yours: the leaders' version had codes and their rules)
            fn = getattr(game, read, None)
            if fn:
                try:
                    ctx.setdefault("options", {})[key] = fn(me)
                except Exception:   # the game busy: that choice is left out this time
                    ctx.get("options", {}).pop(key, None)
                    missing.append(key.replace("_", " "))
        opts = ctx.get("options") or {}
        gov = opts.get("government") if isinstance(opts.get("government"), dict) else {}
        self.govs = {g["type"]: g["name"] for g in gov.get("governments", []) if isinstance(g, dict) and g.get("type")}
        self.gov_now = (gov.get("current_type"), gov.get("current"))
        self.gov_can = str(gov.get("can_change_now", "")).startswith("yes")
        self.cards_free = str((opts.get("policy_cards") or {}).get("changing_cards_now", "")).startswith("yes")
        ctx["offers_waiting_for_you"] = [
            {"id": p.id, "from": _name(game, p.sender), "offer": proposal_label(p)}
            for p in game.pending_proposals(me)]
        pacts = []
        for p in council.pacts.pacts.values():
            if me in (p.a, p.b) and p.status in ("active", "offered"):
                pacts.append(f"{p.key} with {_name(game, p.other(me))} ({p.status}): {p.title}. {p.terms}")
        for p in council.pacts.group_pacts.values():
            if me in p.parties and p.status in ("active", "offered"):
                pacts.append(f"{p.key} in group {p.group} ({p.status}): {p.title}. {p.terms}")
        if pacts:
            ctx["your_pacts"] = pacts
        ctx["your_conversations"] = self._talk(council)
        if missing:
            ctx["could_not_read_this_time"] = missing
        return ctx

    @staticmethod
    def _talk(council) -> dict:
        """What the leaders said to you, in your groups and in public (never Spy, never secret entries)."""
        me, out = council.human_id, {}
        def line(e):
            who = "you" if e.get("sender") == me else e.get("sender_name") or "news"
            return f"T{e.get('turn')} {who}: {str(e.get('text', ''))[:300]}"
        chats: dict = {}
        for e in council.entries:
            if e.get("secret") or e.get("kind") not in ("message", "proposal", "treaty", "pact", "error", "membership"):
                continue
            ch = e.get("channel")
            if isinstance(ch, int) and ch != me:
                key = f"private with {_name(council.game, ch)}"
            elif isinstance(ch, str) and ch in council.groups and me in council.groups[ch]["members"]:
                key = f"group chat '{council.groups[ch]['name']}'"
            elif ch == "world" and e.get("kind") == "message":
                key = "said in public"
            else:
                continue
            chats.setdefault(key, []).append(line(e))
        for key, lines in chats.items():
            out[key] = lines[-12:]
        return out

    def _history(self, council) -> list[str]:
        out = []
        for e in council.entries:
            if e.get("channel") == ADVISOR and e.get("kind") == "message":
                who = "player" if e.get("sender") == council.human_id else "you (advisor)"
                out.append(f"{who}: {str(e.get('text', ''))[:600]}")
        return out[-MAX_TALK:]

    # ---- asking ---------------------------------------------------------------------
    @property
    def card_client(self):
        """For the turn card, a short JSON every turn: the advisor's model without extended thinking (where the
        client can turn it off). Made again when Settings switch the advisor's model."""
        if self._card[0] is not self.client:
            quick = getattr(self.client, "quick", None)
            self._card = (self.client, quick() if callable(quick) else self.client)
        return self._card[1]

    def _call(self, prompt: str, purpose: str, turn: int, client=None) -> str:
        client = client or self.client
        started = time.time()
        try:
            return client.complete(SYSTEM, [{"role": "user", "content": prompt}])
        finally:
            if self.usage_log is not None:
                u = dict(getattr(client, "last_usage", None) or {})
                u.setdefault("seconds", round(time.time() - started, 1))
                self.usage_log.append({"turn": turn, "leader": ADVISOR_NAME, "model": client.name.split(":")[-1],
                                       "purpose": purpose, **u})
                if hasattr(client, "last_usage"):
                    client.last_usage = None

    def _prompt(self, council, task: str, extra: dict | None = None) -> str:
        ctx = self.context(council)
        if extra:
            ctx.update(extra)
        lang = council.lang() if hasattr(council, "lang") else "en"
        if lang != "en":   # the player's game is in another language: so is everything the advisor says
            task += f"\n\nWrite every word meant for the player in {LANGUAGES.get(lang, lang)}."
        task += ("\nIn what the player reads, call techs, civics, units and buildings by their names in the game "
                 "(the values in options), never by codes such as TECH_POTTERY, never mention the names of the "
                 "fields you were given (such as envoys_to_send), and never write tile numbers: say where a place is "
                 "in words (direction and distance from a city, what's there). Codes go only in \"pick\" fields "
                 "and tile numbers only in \"tile\".")
        task += ("\nBefore you advise building or buying a unit to guard a city, look at where the player's units "
                 "stand (you.your_units_and_where_they_stand): one may already be in that city or next to it.")
        task += ("\nFacts only from what you know. What the player can research or study is options.can_research and "
                 "options.can_study; what each city can start building is what_your_cities_can_build_now (with turns); "
                 "what it builds now is your_production. Never say something is or isn't available, unlocked or "
                 "required unless those lists show it, and don't state Civ rules you aren't sure of. If what you need "
                 "is missing or listed in could_not_read_this_time, say you can't see it right now. When the player "
                 "corrects you, check these lists first: agree only if they show it.")
        return f"<<WHAT YOU KNOW>>\n{json.dumps(ctx, separators=(',', ':'), ensure_ascii=False)}\n<<END>>\n\n{task}"

    def plain(self, text: str) -> str:
        """Codes the model let slip into prose (TECH_POTTERY) as the game names them; tile numbers of city sites
        ("(2784)") left out: the site is pinned on the map instead."""
        if not text:
            return text
        if self.names:
            text = re.sub(r"\b(?:TECH|CIVIC)_[A-Z0-9_]+\b", lambda m: self.names.get(m.group(0), m.group(0)), text)
        for tile in self.sites:
            text = re.sub(rf"\s*\(\s*{int(tile)}\s*\)|\s*\b{int(tile)}\b", "", text)
        return text

    def answer(self, council) -> str:
        """Reply to the player's latest message in the Advisor channel."""
        if self.client.name == "fake":
            return "I'd keep building up and watch your neighbors. (Offline mode: start with a real model for advice.)"
        extra = {"our_conversation": self._history(council)}
        if self.last_picks:
            extra["your_last_picks"] = self.last_picks
        text = self._call(self._prompt(council, ASK_TASK, extra), "advisor", council.game.turn)
        return self.plain(re.sub(r"^```\w*\s*|\s*```$", "", (text or "").strip())[:2000]) or "(no answer)"

    def picks(self, council) -> dict | None:
        """This turn's recommendations, or None if the model's answer wasn't usable."""
        if self.client.name == "fake":
            return None
        raw = self._call(self._prompt(council, PICKS_TASK, {"our_conversation": self._history(council)[-6:]}),
                         "advisor picks", council.game.turn, client=self.card_client)
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip())
        try:
            data = json.loads(text[text.find("{"):text.rfind("}") + 1])
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        plain = self.plain
        clean = {"turn": council.game.turn, "headline": plain(str(data.get("headline", ""))[:240])}
        by_name = {n: t for t, n in self.names.items()}
        for k in ("research", "civic"):
            v = data.get(k)
            if isinstance(v, dict) and v.get("pick"):
                pick = str(v["pick"])[:60]
                pick = by_name.get(pick, pick)   # named instead of coded: the code back
                clean[k] = {"pick": pick, "why": plain(str(v.get("why", ""))[:200]),
                            **({"name": self.names[pick]} if pick in self.names else {}),   # as the game calls it
                            **({"current": True} if pick == self.current.get(k) else {})}   # you're on it already
        clean["cities"] = [{"city": str(c.get("city", ""))[:40], "build": plain(str(c.get("build", ""))[:60]),
                            "why": plain(str(c.get("why", ""))[:200])}
                           for c in (data.get("cities") or []) if isinstance(c, dict) and c.get("build")][:5]
        for c in clean["cities"]:   # the city builds it already: not news
            if self.building.get(c["city"], "").strip().lower() == c["build"].strip().lower():
                c["current"] = True
        for k in ("diplomacy", "watch_out"):
            clean[k] = [plain(str(x)[:240]) for x in (data.get(k) or []) if isinstance(x, str) and x.strip()][:3]
        gov = data.get("government")
        if isinstance(gov, dict) and gov.get("pick") and self.gov_can:   # only on a turn it can change
            pick = str(gov["pick"]).strip()
            pick = {n.lower(): t for t, n in self.govs.items()}.get(pick.lower(), pick.upper())   # named: the type
            why = plain(str(gov.get("why", ""))[:200])
            if pick in ("KEEP", self.gov_now[0]):
                clean["government"] = {"keep": True, "name": self.gov_now[1] or "", "why": why}
            elif pick in self.govs:
                clean["government"] = {"pick": pick, "name": self.govs[pick], "why": why}
        if self.cards_free:   # the cards to put in, the turn it's free
            clean["policies"] = [plain(str(x)[:120]) for x in (data.get("policies") or [])
                                 if isinstance(x, str) and x.strip()][:6]
        settle = data.get("settle")
        if isinstance(settle, dict):   # a city site, pinned on your map: only one the game offered
            try:
                tile = int(settle.get("tile"))
            except (TypeError, ValueError):
                tile = None
            if tile in self.sites:
                clean["settle"] = {"tile": tile, "where": plain(str(settle.get("where") or "")[:160]),
                                   "why": plain(str(settle.get("why") or "")[:200])}
        self.last_picks = clean
        return clean


PICK_WORDS = {"en": {"research": "Research", "civic": "Civic", "settle": "New city", "pinned": "marked on your map",
                     "government": "Government"},
              "ru": {"research": "Исследование", "civic": "Социальный институт", "settle": "Новый город",
                     "pinned": "место отмечено на карте", "government": "Правительство"}}


def picks_text(p: dict, lang: str = "en") -> str:
    """The picks as one line for Civ's notification stack and the chat log, in the game's language where it's
    known: "Research: Pottery · Civic: Code of Laws · Kyoto: Settler". What you're already on is left out."""
    words = PICK_WORDS.get(lang, PICK_WORDS["en"])
    bits = []
    for k in ("research", "civic"):
        if p.get(k) and not p[k].get("current"):
            bits.append(f"{words[k]}: {p[k].get('name') or p[k]['pick']}")
    if p.get("government") and not p["government"].get("keep"):   # a switch is worth the notification
        bits.append(f"{words['government']}: {p['government'].get('name')}")
    bits += [f"{c['city']}: {c['build']}" for c in p.get("cities", [])[:3] if not c.get("current")]
    if p.get("settle"):
        bits.append(f"{words['settle']}: {words['pinned']}")
    return " · ".join(bits)
