"""The browser server answers only its own page: no other site, no domain name pointed at this Mac."""
import http.client
import json
import threading
from http.server import ThreadingHTTPServer

import pytest

from civ_council.cli import build, make_parser
from civ_council.web import Server, allowed_host, make_handler


@pytest.mark.parametrize("host, ok", [
    ("localhost:8765", True), ("LOCALHOST:8765", True), ("localhost", True), ("127.0.0.1:8765", True),
    ("[::1]:8765", True), ("192.168.1.20:8765", True),
    ("evil.example:8765", False), ("localhost.evil.example:8765", False), ("127.0.0.1.nip.io:8765", False),
    ("", False), (None, False),
])
def test_allowed_host(host, ok):
    assert allowed_host(host) is ok


@pytest.fixture()
def served():
    srv = Server(build(make_parser().parse_args([])))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(srv))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield srv, httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def request(port, method, path, body=None, **headers):
    """One request with exactly these headers (Host included), as a browser on another site would send it."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    data = json.dumps(body).encode() if body is not None else None
    conn.request(method, path, data, headers={k.replace("_", "-"): v for k, v in headers.items()})
    resp = conn.getresponse()
    out = resp.status, resp.read()
    conn.close()
    return out


def said(srv, text):
    return any(text in str(e.get("text", "")) for e in srv.c.entries)


def test_the_page_itself_works(served):
    srv, port = served
    host = f"127.0.0.1:{port}"
    assert request(port, "GET", "/", Host=host)[0] == 200
    assert request(port, "GET", "/api/state?since=0", Host=f"localhost:{port}")[0] == 200
    status, _ = request(port, "POST", "/api/say", {"to": "world", "text": "from the page"},
                        Host=host, Origin=f"http://{host}", content_type="application/json")
    assert status == 200 and said(srv, "from the page")


def test_another_site_cannot_post(served):
    srv, port = served
    host = f"127.0.0.1:{port}"
    status, body = request(port, "POST", "/api/say", {"to": "world", "text": "from evil"},
                           Host=host, Origin="https://evil.example", content_type="application/json")
    assert status == 403 and json.loads(body)["ok"] is False
    status, _ = request(port, "POST", "/api/act", {"type": "declare_war", "target": 1},
                        Host=host, Origin="null", content_type="application/json")
    assert status == 403
    # A form or a no-cors fetch can't send JSON without a preflight: plain text is refused too.
    status, _ = request(port, "POST", "/api/say", {"to": "world", "text": "plain text"},
                        Host=host, content_type="text/plain")
    assert status == 403
    assert not said(srv, "from evil") and not said(srv, "plain text")


def test_a_domain_pointed_at_this_mac_is_refused(served):
    srv, port = served
    for method, path, body in (("GET", "/", None), ("GET", "/api/state?since=0", None),
                               ("POST", "/api/say", {"to": "world", "text": "rebound"})):
        status, _ = request(port, method, path, body, Host=f"evil.example:{port}",
                            Origin=f"http://evil.example:{port}", content_type="application/json")
        assert status == 403
    assert not said(srv, "rebound")


def test_a_frozen_game_doesnt_stop_the_council_doing_its_work():
    """December 2026: Civ froze, a job failed, and saying so asked the frozen game for the turn: that killed the
    worker, and nothing more was done until Civ Council restarted."""
    import time
    srv = Server(build(make_parser().parse_args([])))
    record = srv.c._record
    srv.c._record = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("Civ 6 didn't answer in time"))
    srv.submit(lambda: 1 / 0)                          # a job fails, and so does saying so
    done = []
    srv.submit(lambda: done.append(True))              # the next job still runs
    for _ in range(200):
        if done:
            break
        time.sleep(0.01)
    srv.c._record = record
    assert done == [True]
