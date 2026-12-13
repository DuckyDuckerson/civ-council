"""Your advisor answers while the leaders take their turn: it has a worker of its own."""
import threading
import time

from civ_council.cli import build, make_parser
from civ_council.web import Server


def wait_for(cond, timeout: float = 5.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def demo():
    return Server(build(make_parser().parse_args([])))


def test_the_advisor_answers_while_the_leaders_are_still_thinking():
    srv = demo()
    c = srv.c
    release = threading.Event()

    def long_turn():   # the leaders' turn, held open until the test lets it go
        c.status = "7 leaders are thinking…"
        release.wait(10)
        c.status = ""

    srv.submit(long_turn)
    assert wait_for(lambda: c.status.startswith("7 leaders"))
    assert srv.handle("/api/advisor", {"text": "что строить?"})["ok"]
    assert wait_for(lambda: any(e["channel"] == "advisor" and e.get("advisor") for e in c.entries)), \
        "the advisor waited for the leaders"
    assert c.status == "7 leaders are thinking…"   # the leaders' status is theirs alone
    assert srv.pending == 1                         # and their turn is still going
    release.set()
    assert wait_for(lambda: srv.pending == 0 and srv.advisor_pending == 0)


def test_the_page_sees_the_advisor_status_on_its_own():
    srv = demo()
    srv.c.advisor_status = "Your advisor is thinking…"
    st = srv.state(0)
    assert st["advisor_status"] == "Your advisor is thinking…"
    assert st["status"] == "Your advisor is thinking…"   # nothing else going on: shown as before
    srv.c.status = "Gandhi is thinking…"
    assert srv.state(0)["status"] == "Gandhi is thinking…"


def test_a_read_caught_mid_change_is_tried_again(monkeypatch):
    srv = demo()
    c = srv.c
    calls = []

    def answer(council):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("dictionary changed size during iteration")
        return "Стройте разведчика."

    monkeypatch.setattr(c.advisor, "answer", answer)
    c.advisor_reply()
    assert len(calls) == 2
    assert c.entries[-1]["text"] == "Стройте разведчика." and c.advisor_status == ""
