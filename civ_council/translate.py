"""Civ Council's own English lines (World News, events, offers) in the game's language, for the in-game window.

The leaders and the advisor write in the game's language themselves. These lines come from Civ Council's own
code, in English, and the leaders read them that way. Only what the window shows is translated: by a cheap model,
in small batches, on a thread of its own, each line once (kept for the rest of the run). The lines are numbered
and whatever comes back is kept; a line missing from the answer is asked again on its own, and only a line that
fails twice stays as it was.
"""
from __future__ import annotations

import json
import queue
import re
import threading
import time
from typing import Callable

SYSTEM = "You translate the text of a Civilization VI game. You reply with JSON only."
PROMPT = """Translate each numbered line below from English into {language}. These are lines of a game log: news,
events, offers between civilizations. Keep the names of leaders, civilizations, cities, city-states, wonders,
religions and units exactly as written, and keep the numbers. Short and natural, as a game would say it.
Reply with ONE JSON object that maps each line's number to its translation, every line, e.g. {{"1": "...", "2": "..."}}.

{lines}"""
TRIES = 2


class Translator:
    def __init__(self, client, language: str, batch: int = 12, usage_log: list | None = None,
                 turn: Callable[[], int] | None = None, log: Callable[[str], None] | None = print):
        from .advisor import LANGUAGES
        self.client, self.batch, self.log = client, batch, log
        self.language = LANGUAGES.get(language, language)
        self.usage_log, self.turn = usage_log, turn
        self.done: dict[str, str] = {}
        self._tries: dict[str, int] = {}
        self._asked: set[str] = set()
        self._queue: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        threading.Thread(target=self._work, daemon=True, name="civ-council-translate").start()

    def get(self, text: str) -> str | None:
        """The translation, or None while it's still coming."""
        return self.done.get(text)

    def want(self, texts: list[str]) -> None:
        with self._lock:
            for t in texts:
                if t not in self.done and t not in self._asked:
                    self._asked.add(t)
                    self._queue.put(t)

    def _work(self) -> None:
        while True:
            lines = [self._queue.get()]
            time.sleep(0.3)   # let the rest of a burst queue up: one call for it
            while len(lines) < self.batch:
                try:
                    lines.append(self._queue.get_nowait())
                except queue.Empty:
                    break
            try:
                out = self.translate(lines)
            except Exception as e:   # the model failed: every line counts as missing
                out = [None] * len(lines)
                self._say(f"translation failed: {e}")
            missing = 0
            with self._lock:
                for src, dst in zip(lines, out):
                    if dst:
                        self.done[src] = dst
                        self._asked.discard(src)
                        continue
                    self._tries[src] = self._tries.get(src, 0) + 1
                    if self._tries[src] >= TRIES:   # given up on: it stays as it was
                        self.done[src] = src
                        self._asked.discard(src)
                    else:
                        missing += 1
                        self._queue.put(src)
            self._say(f"translated {sum(1 for d in out if d)} of {len(lines)} lines"
                      + (f"; asking again for {missing}" if missing else ""))

    def _say(self, text: str) -> None:
        if self.log:
            self.log(f"[translate] {text}")

    def translate(self, lines: list[str]) -> list[str | None]:
        """One call for a batch of lines: each line's translation, or None where the answer has none."""
        started = time.time()
        numbered = "\n".join(f"{i}. {json.dumps(line, ensure_ascii=False)}" for i, line in enumerate(lines, 1))
        try:
            raw = self.client.complete(SYSTEM, [{"role": "user", "content": PROMPT.format(
                language=self.language, lines=numbered)}], max_tokens=4000)
        finally:
            if self.usage_log is not None:
                u = dict(getattr(self.client, "last_usage", None) or {})
                u.setdefault("seconds", round(time.time() - started, 1))
                self.usage_log.append({"turn": self.turn() if self.turn else 0, "leader": "Translator",
                                       "model": str(getattr(self.client, "name", "")).split(":")[-1],
                                       "purpose": "translation", **u})
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip())
        try:
            data = json.loads(text[text.find("{"):text.rfind("}") + 1])
        except ValueError:
            return [None] * len(lines)
        if not isinstance(data, dict):
            return [None] * len(lines)
        out = []
        for i in range(1, len(lines) + 1):
            t = data.get(str(i), data.get(i))
            out.append(str(t).strip() if isinstance(t, (str, int, float)) and str(t).strip() else None)
        return out
