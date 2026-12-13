"""Civ Council by itself while Civ 6 runs: civ_council/autostart.py and autostart.sh.

The supervisor runs on a pretend clock against a pretend game, so hours of play take milliseconds.
"""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from civ_council import autostart as au

ROOT = Path(__file__).resolve().parents[1]


class UILog:
    """UserInterface.log as the helper reads it: (file identity, size, games loaded)."""

    def __init__(self):
        self.ident, self.size, self.count = 1, 5000, 1   # what the last session left behind

    def read(self):
        return self.ident, self.size, self.count

    def game_starts(self):   # Civ starts the file afresh
        self.size, self.count = 300, 0

    def load(self):
        self.size += 4000
        self.count += 1


def test_a_load_is_a_new_summary_in_a_fresh_log():
    log = UILog()
    watch = au.LoadWatch(log.read)
    assert watch.new_load() is False   # the old session's log only sets the baseline
    log.game_starts()
    assert watch.new_load() is False
    log.load()
    assert watch.new_load() is True
    assert watch.new_load() is False
    log.load()
    assert watch.new_load() is True
    log.ident, log.size, log.count = 2, 100, 1   # a new file that already has a game in it
    assert watch.new_load() is True


def test_the_newest_ui_log_is_read(tmp_path):
    old, new = tmp_path / "old.log", tmp_path / "new.log"
    old.write_bytes(b"Contexts containing controls:\n")
    new.write_bytes(b"Contexts containing controls:\n x\nContexts containing controls:\n")
    os.utime(old, (1, 1))
    _ident, size, count = au.read_ui_log([old, new])
    assert (size, count) == (new.stat().st_size, 2)
    assert au.read_ui_log([tmp_path / "missing.log"]) is None


class Proc:
    def __init__(self):
        self.returncode = None

    def poll(self):
        return self.returncode


class World:
    """The game, Civ Council and the clock, as the supervisor sees them."""

    def __init__(self):
        self.t = 0.0
        self.game = False
        self.log = UILog()
        self.started: list[tuple[float, Proc]] = []
        self.stopped: list[tuple[float, Proc]] = []
        self.elsewhere = False
        self.events: dict[float, callable] = {}
        self.fail_starts = False

    def start(self):
        p = Proc()
        if self.fail_starts:
            p.returncode = 1
        self.started.append((self.t, p))
        return p

    def stop(self, proc):
        if proc is not None and proc.returncode is None:
            proc.returncode = -2
            self.stopped.append((self.t, proc))

    def sleep(self, dt):
        self.t += dt
        for at in sorted(self.events):
            if at <= self.t:
                self.events.pop(at)()

    def run(self, **kw) -> au.Supervisor:
        sup = au.Supervisor(lambda: self.game, au.LoadWatch(self.log.read), start=self.start, stop=self.stop,
                            council_elsewhere=lambda ours: self.elsewhere, clock=lambda: self.t, **kw)
        sup.run(poll=2.0, sleep=self.sleep)
        return sup


def game_starts(world):
    def go():
        world.game = True
        world.log.game_starts()
    return go


def test_starts_after_a_load_restarts_for_the_next_and_stops_when_the_game_quits():
    w = World()
    w.events = {4: game_starts(w), 30: w.log.load, 200: w.log.load, 400: lambda: setattr(w, "game", False)}
    w.run()
    (t1, first), (t2, second) = w.started
    assert 45 <= t1 <= 50          # 15 s after the load was seen
    assert first in [p for _, p in w.stopped] and 200 <= w.stopped[0][0] <= 202
    assert 215 <= t2 <= 220
    assert w.stopped[-1][1] is second and 443 <= w.stopped[-1][0] <= 450   # 45 s after the game quit
    assert w.t < 460


def test_the_game_restarting_itself_is_not_quitting():
    w = World()
    w.events = {4: game_starts(w), 30: w.log.load, 100: lambda: setattr(w, "game", False),
                120: game_starts(w), 140: w.log.load, 300: lambda: setattr(w, "game", False)}
    w.run()
    assert len(w.started) == 2   # one per loaded game, none lost to the 20 s gap
    assert w.t > 340


def test_tries_again_when_civ_council_ends_by_itself_but_not_forever():
    w = World()
    w.fail_starts = True
    w.events = {4: game_starts(w), 10: w.log.load, 400: lambda: setattr(w, "game", False)}
    w.run(max_tries=3)
    times = [t for t, _ in w.started]
    assert len(times) == 3 and times[1] - times[0] >= 20


def test_a_clean_stop_is_not_a_failed_try():
    w = World()
    stops = []

    def stopped_cleanly():   # someone restarts Civ Council for new code, again and again
        if w.started and w.started[-1][1].returncode is None:
            w.started[-1][1].returncode = 0
            stops.append(w.t)

    w.events = {4: game_starts(w), 10: w.log.load, **{60 + 30 * i: stopped_cleanly for i in range(8)},
                400: lambda: setattr(w, "game", False)}
    w.run(max_tries=3)
    assert len(stops) == 8 and len(w.started) == 9   # every clean stop got a new start, past max_tries


def test_a_running_civ_council_is_left_alone():
    w = World()
    w.elsewhere = True
    w.events = {4: game_starts(w), 10: w.log.load, 100: lambda: setattr(w, "game", False)}
    w.run()
    assert w.started == []


def test_now_starts_for_the_game_already_loaded():
    w = World()
    w.game = True
    w.events = {100: lambda: setattr(w, "game", False)}
    w.run(start_now=True)
    assert [t for t, _ in w.started] == [0.0] and len(w.stopped) == 1


def test_ends_if_the_game_never_comes():
    w = World()
    w.run(wait_for_game=60)
    assert w.started == [] and 60 < w.t <= 64


def test_a_shell_that_mentions_civ_council_isnt_civ_council():
    marker = f"civ_council.web --game civ6 test-marker-{os.getpid()}"
    shell = subprocess.Popen(["/bin/sh", "-c", f"sleep 5 # {marker}"])
    py = None
    try:
        assert au.running(marker, "python") is False   # a script that only mentions it (as a checker's would)
        py = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)", marker])
        for _ in range(50):
            if au.running(marker, "python"):
                break
            time.sleep(0.05)
        assert au.running(marker, "python") is True
        assert au.running(marker, "python", exclude=py.pid) is False
    finally:
        shell.kill()
        if py:
            py.kill()


def test_only_one_helper(tmp_path):
    pidfile = tmp_path / "autostart.pid"
    pidfile.write_text("999999")   # a helper that's gone
    assert au.claim(pidfile) is True and pidfile.read_text() == str(os.getpid())
    assert au.claim(pidfile) is True   # its own pid doesn't block it


# ---- autostart.sh -------------------------------------------------------------------------------
@pytest.fixture()
def script(tmp_path):
    """A copy of autostart.sh, so its logs land in tmp_path."""
    copy = tmp_path / "autostart.sh"
    shutil.copy(ROOT / "autostart.sh", copy)
    return copy


def run_script(script, *args, **env):
    full = {**os.environ, "CIV_COUNCIL_AUTOSTART": "0", **env}
    return subprocess.run(["/bin/sh", str(script), *args], capture_output=True, text=True, env=full, timeout=30)


def test_the_script_runs_the_game_inside_an_app_bundle(script, tmp_path):
    app = tmp_path / "Game Folder" / "Civ6.app"
    (app / "Contents" / "MacOS").mkdir(parents=True)
    (app / "Contents" / "Info.plist").write_text(
        '<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict>'
        "<key>CFBundleExecutable</key><string>Game</string></dict></plist>")
    exe = app / "Contents" / "MacOS" / "Game"
    exe.write_text('#!/bin/sh\necho "game ran with: $*"\n')
    exe.chmod(0o755)
    out = run_script(script, str(app), "-flag")
    assert out.stdout.strip() == "game ran with: -flag"
    assert "autostart.sh:" in (tmp_path / "logs" / "autostart.log").read_text()


@pytest.mark.skipif(sys.executable.startswith(("/usr/bin/", "/System/")),
                    reason="a protected Python never sees DYLD_* variables")
def test_the_script_gives_the_game_back_steams_overlay(script, tmp_path):
    # The "game" is this Python, reached through a path shaped like Civ's (Steam's %command%)
    game_dir = tmp_path / "Sid Meier's Civilization VI"
    exe = game_dir / "Civ6.app" / "Contents" / "MacOS" / "Civ6_Exe"
    exe.parent.mkdir(parents=True)
    exe.symlink_to(sys.executable)
    probe = "import os; print(os.environ['DYLD_INSERT_LIBRARIES']); print(os.environ['DYLD_FALLBACK_LIBRARY_PATH'])"
    out = run_script(script, str(exe), "-c", probe, STEAM_DYLD_INSERT_LIBRARIES="/usr/lib/libz.1.dylib")
    assert out.stdout.splitlines() == [
        "/usr/lib/libz.1.dylib", f"{game_dir}:{game_dir}/bin:/usr/lib:/usr/local/lib:/lib:/usr/lib"], out.stderr
