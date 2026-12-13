"""Civ Council's own lines (turn events, news, offers, answers, refusals) in the language Civ is played in.

Civ Council writes them in English: that's what its leaders read. For you, each line is matched to the
template it was written from (LINES) and written again from that template's translation. Civ's own names in
it (leaders, civs, cities, resources, wonders) already come from the game in its language. A line no template
knows returns None: the window shows it as written and logs it, for a template to be added. Nothing is
translated by a model: the leaders and the advisor write in the game's language themselves.

A template names its values: {a:civ} is a civ as Civ Council labels it ("Gandhi of India"), {n:int} a number,
{x} anything else; the kinds are in VALUE_RX and _value. The translation may decline a number's noun,
{n|город|города|городов} (Russian: one, few, many), and say an offer in a case, {what@acc}.
"""
from __future__ import annotations

import re

from .words_ru import (AGES_RU, CIVAI_RU, LINES_RU, NEWS_TITLES_RU, OFFERS_RU, ORDER_LABELS_RU, ORDERS_RU,
                       STANCES_RU, WORDS_RU, YIELDS_RU)

LATIN = re.compile(r"[A-Za-z]{2,}")
PLACEHOLDER = re.compile(r"\{(\w+)(?::(\w+))?\}")
VALUE_RX = {"int": r"-?\d+", "id": r"#?\d+",
            # an offer is one of the known ones, so a name before it ("Pedro II friendship") splits right
            "offer": r"(?:peace on terms|peace|friendship|an alliance|a deal|a delegation|a resident embassy"
                     r"|a deal: .+?|peace, if .+?)",
            "age": r"(?:golden|dark|normal|heroic)", "key": r"pact-\d+",
            "yield": r"(?:food|production|gold|science|culture|faith)"}
TURN_PREFIX = re.compile(r"^T(\d+): ")
EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿⬀-⯿️‍⃣]")


def plain(text: str) -> str:
    """Without the emoji Civ's fonts can't draw (they show as boxes in the game)."""
    return re.sub(r"[ \t]{2,}", " ", EMOJI.sub("", str(text))).strip()


def plural_ru(n: int, one: str, few: str, many: str) -> str:
    n = abs(int(n)) % 100
    if 11 <= n <= 14:
        return many
    n %= 10
    return one if n == 1 else few if 2 <= n <= 4 else many


# ---- the templates, compiled once: the most specific first ------------------------------------------------
class _Line:
    __slots__ = ("rx", "kinds", "to")

    def __init__(self, english: str, translated: str):
        parts, kinds, pos = [], {}, 0
        for m in PLACEHOLDER.finditer(english):
            parts.append(re.escape(english[pos:m.start()]))
            name, kind = m.group(1), m.group(2) or "text"
            kinds[name] = kind
            parts.append(f"(?P<{name}>{VALUE_RX.get(kind, '.+?')})")
            pos = m.end()
        parts.append(re.escape(english[pos:]))
        self.rx = re.compile("".join(parts), re.S)
        self.kinds = kinds
        self.to = translated


def _compile(lines: list[tuple[str, str]]) -> list[_Line]:
    literal = lambda en: len(PLACEHOLDER.sub("", en))  # noqa: E731
    return [_Line(en, ru) for en, ru in sorted(lines, key=lambda pair: -literal(pair[0]))]


_RU = _compile(LINES_RU)
_TARGET = re.compile(r"\{(\w+)(?:@(\w+))?((?:\|[^|{}]*){3})?\}")   # {name}, {name@case}, {n|one|few|many}


# ---- values, said again in Russian ---------------------------------------------------------------------
def civ_ru(label: str) -> str:
    """"Gandhi of India" (Civ.label) -> "Ганди (Индия)": names are the game's own already."""
    leader, sep, civ = str(label).rpartition(" of ")
    return f"{leader} ({civ})" if sep and leader and civ else str(label)


def who_ru(name: str) -> str:
    """A leader's name, or you ("you", "You" in group notes)."""
    return {"you": "вы", "You": "Вы", "I": "я"}.get(name, name)


def whoacc_ru(name: str) -> str:
    """The same, as whom something is done to: "remove you" -> "исключить вас"."""
    return {"you": "вас", "You": "Вас"}.get(name, name)


ITEM_RX = [(re.compile(r"(\d+) gold per turn"), lambda m: f"{m[1]} золота за ход"),
           (re.compile(r"(\d+) gold"), lambda m: f"{m[1]} золота"),
           (re.compile(r"(\d+) diplomatic favor"), lambda m: f"{m[1]} дипломатической благосклонности"),
           (re.compile(r"open borders"), lambda m: "открытые границы"),
           (re.compile(r"the city of (.+)"), lambda m: f"город {m[1]}"),
           (re.compile(r"(.+) x(\d+)"), lambda m: f"{m[1]} ×{m[2]}")]


def items_ru(text: str) -> str:
    """side_text(): "50 gold, Пряности x2, the city of Дели" -> "50 золота, Пряности ×2, город Дели"."""
    out = []
    for item in str(text).split(", "):
        for rx, said in ITEM_RX:
            m = rx.fullmatch(item)
            if m:
                out.append(said(m))
                break
        else:
            out.append(item)   # a resource: the game's own name
    return ", ".join(out)


GIVES = re.compile(r"(?P<who>.+?) (?:gives|give) (?P<items>.+)")


def deal_ru(text: str) -> str:
    """deal_summary(): "Ганди gives 50 gold; Ходзе gives Пряности" -> "Ганди отдаёт 50 золота; Ходзе отдаёт Пряности"."""
    out = []
    for part in str(text).split("; "):
        m = GIVES.fullmatch(part)
        if not m:
            out.append(part)
            continue
        who = m["who"]
        verb = {"You": "Вы отдаёте", "you": "вы отдаёте", "I": "я отдаю"}.get(who, f"{who} отдаёт")
        out.append(f"{verb}: {items_ru(m['items'])}")   # a colon: the game's names stay as they are
    return "; ".join(out)


def deal_block_ru(text: str) -> str:
    """The same as deal_ru, a line per side for a chat: "• Вы отдаёте: Слоновая кость\n• Ганди отдаёт: Пряности"."""
    out = []
    for part in str(text).split("; "):
        m = GIVES.fullmatch(part)
        if not m:
            out.append(f"• {part}")
            continue
        who = m["who"]
        verb = {"You": "Вы отдаёте", "you": "Вы отдаёте", "I": "Я отдаю"}.get(who, f"{who} отдаёт")
        out.append(f"• {verb}: {items_ru(m['items'])}")
    return "\n".join(out)


def mydeal_block_ru(text: str) -> str:
    """Your own offer, a line per side: "• Я отдаю: X\n• Ты отдаёшь: Y"."""
    out = []
    for part in str(text).split("; "):
        if part.startswith("I give "):
            out.append("• Я отдаю: " + items_ru(part[len("I give "):]))
        elif part.startswith("you give "):
            out.append("• Ты отдаёшь: " + items_ru(part[len("you give "):]))
        else:
            out.append("• " + part)
    return "\n".join(out)


def mydeal_ru(text: str) -> str:
    """Your own offer, in your words to the leader: "I give X; you give Y" -> "я отдаю X; ты отдаёшь Y"."""
    out = []
    for part in str(text).split("; "):
        if part.startswith("I give "):
            out.append("я отдаю: " + items_ru(part[len("I give "):]))
        elif part.startswith("you give "):
            out.append("ты отдаёшь: " + items_ru(part[len("you give "):]))
        else:
            out.append(part)
    return "; ".join(out)


OFFER_DEAL = re.compile(r"(?P<head>a deal: |peace, if )(?P<rest>.+)")


def offer_ru(text: str, case: str | None) -> str:
    """proposal_label(): an offer's name in a case: "friendship" -> "дружбу" (acc), "дружбы" (gen). A case with
    "block" ("accblock") puts a deal's sides on lines of their own, for a chat."""
    case = case or "acc"
    block = case.endswith("block")
    case = case.removesuffix("block") or "acc"
    known = OFFERS_RU.get(str(text))
    if known:
        return known[case]
    m = OFFER_DEAL.fullmatch(str(text))
    if not m:
        return str(text)
    parts = []
    for part in m["rest"].split(" and you give "):
        if part.startswith("you get "):
            parts.append(("Вы получаете: " if block else "вы получаете: ") + items_ru(part[len("you get "):]))
        else:
            parts.append(("Вы отдаёте: " if block else "вы отдаёте: ") + items_ru(part.removeprefix("you give ")))
    head = OFFERS_RU["a deal" if m["head"] == "a deal: " else "peace on terms"][case]
    if block:
        return head + "\n" + "\n".join("• " + x for x in parts)
    return f"{head}: " + "; ".join(parts)


LENGTH = re.compile(r"for (\d+) turns?")


def length_ru(text: str) -> str:
    m = LENGTH.fullmatch(str(text))
    if m:
        n = int(m[1])
        return f"на {n} {plural_ru(n, 'ход', 'хода', 'ходов')}"
    return WORDS_RU.get(str(text), str(text))


PAYMENT = re.compile(r"with it, (?P<rest>.+)")


def payment_ru(text: str) -> str:
    """Pact.payment(): "with it, I give 50 gold and you give Iron" -> "при этом я отдаю 50 золота и ты отдаёшь Iron"."""
    m = PAYMENT.fullmatch(str(text))
    if not m:
        return str(text)
    out = []
    for part in m["rest"].split(" and "):
        g = GIVES.fullmatch(part)
        if not g:
            out.append(part)
            continue
        who = g["who"]
        who = {"the proposer": "предлагающий", "the other side": "другая сторона"}.get(who, who)
        verb = {"I": "я отдаю", "you": "ты отдаёшь", "You": "Вы отдаёте"}.get(who, f"{who} отдаёт")
        out.append(f"{verb}: {items_ru(g['items'])}")
    return "при этом " + ", а ".join(out)


def _value(kind: str, raw: str, case: str | None) -> str:
    if kind == "civ":
        return civ_ru(raw)
    if kind == "who":
        return who_ru(raw)
    if kind == "whoacc":
        return whoacc_ru(raw)
    if kind == "key":   # pact-3 -> №3
        return "№" + raw.removeprefix("pact-")
    if kind == "civai":
        return ", ".join(CIVAI_RU.get(x, x) for x in raw.split(", "))
    if kind == "deal":
        return deal_ru(raw)
    if kind == "dealblock":
        return deal_block_ru(raw)
    if kind == "mydeal":
        return mydeal_ru(raw)
    if kind == "mydealblock":
        return mydeal_block_ru(raw)
    if kind == "items":
        return items_ru(raw)
    if kind == "offer":
        return offer_ru(raw, case)
    if kind == "length":
        return length_ru(raw)
    if kind == "payment":
        return payment_ru(raw)
    if kind == "age":
        return AGES_RU.get(raw, raw)
    if kind == "yield":
        return YIELDS_RU.get(raw, raw)
    if kind == "stance":
        return STANCES_RU.get(raw, raw)
    if kind == "line":
        return localize(raw, "ru") or raw
    if kind == "civs":   # "you, Gandhi of India and Peter" style lists
        return ", ".join(who_ru(civ_ru(x)) for x in re.split(r", | and ", raw))
    return raw


def _render(line: _Line, values: dict) -> str:
    def one(m: re.Match) -> str:
        name, case, forms = m.group(1), m.group(2), m.group(3)
        raw = values.get(name) or ""
        if forms:
            one_, few, many = forms[1:].split("|")
            return plural_ru(int(raw) if raw.lstrip("-").isdigit() else 0, one_, few, many)
        return _value(line.kinds.get(name, "text"), raw, case)
    return _TARGET.sub(one, line.to)


def localize(text: str, lang: str) -> str | None:
    """`text` (one line Civ Council wrote) in `lang`, or None when no template knows it (or there's nothing
    to do: an English game). Emoji are dropped; a turn event's "T48: " goes, the window shows turns itself."""
    if lang != "ru" or not text:
        return None
    t = plain(text)
    t = TURN_PREFIX.sub("", t, count=1)
    if t in NEWS_TITLES_RU:
        return NEWS_TITLES_RU[t]
    for line in _RU:
        m = line.rx.fullmatch(t)
        if m:
            said = _render(line, m.groupdict())
            if "\n" in said and said.endswith(".") and not said.endswith(".."):
                said = said[:-1]   # a heading and lines of a list: no full stop after the last one
            return said
    return None


# ---- the leaders' orders (the Minds chat) ------------------------------------------------------------------------
ORDERS_HEAD = re.compile(r"(?P<who>.+?)'s orders: (?P<rest>.+)", re.S)
ORDER_LABEL = re.compile("(?P<label>" + "|".join(re.escape(k) for k in sorted(ORDER_LABELS_RU, key=len, reverse=True))
                         + r"): (?P<said>.*)", re.S)
SINCE = re.compile(r"(?P<part>.+?) \((?:sent on|since) turn (?P<n>\d+)\)")
CODE = re.compile(r"\b(?:TECH|CIVIC|UNIT|GOVERNMENT|DISTRICT)_[A-Z0-9_]+\b")
_ORDERS = _compile(ORDERS_RU)


def _order_part(part: str, unknown: list[str]) -> str:
    m = SINCE.fullmatch(part)
    if m:   # "(sent on turn 150)": when the order went out
        return f"{_order_part(m['part'], unknown)} (с {m['n']}-го хода)"
    for line in _ORDERS:
        hit = line.rx.fullmatch(part)
        if hit:
            return _render(line, hit.groupdict())
    said = localize(part, "ru")   # a line of the story (an overrule is logged as one)
    if said is not None:
        return said
    unknown.append(part)
    return part


def localize_orders(text: str, lang: str, names: dict[str, str] | None = None) -> tuple[str | None, list[str]]:
    """A leader's orders line ("Перикл's orders: research: researching TECH_X; settle: site saved; ...") in
    `lang`: a heading and one line per order, its label and what came of it; the game's codes as the game names
    them (`names`). Also the parts no template knows, said as written (for the log). (None, []) when there's
    nothing to do: an English game, or not an orders line."""
    if lang != "ru" or not text:
        return None, []
    m = ORDERS_HEAD.fullmatch(plain(text))
    if not m:
        return None, []
    rest = CODE.sub(lambda c: (names or {}).get(c.group(0), c.group(0)), m["rest"])
    orders: list[list[str]] = []   # [label, part, part...]: a part without a label of its own goes on the last order
    for part in rest.split("; "):
        hit = ORDER_LABEL.fullmatch(part)
        if hit or not orders:
            orders.append([hit["label"], hit["said"]] if hit else ["", part])
        else:
            orders[-1].append(part)
    unknown: list[str] = []
    lines = ["Приказы:"]
    for label, *parts in orders:
        said = "; ".join(_order_part(p, unknown) for p in parts if p)
        lines.append(f"• {ORDER_LABELS_RU[label]}: {said}" if label else f"• {said}")
    return "\n".join(lines), unknown
