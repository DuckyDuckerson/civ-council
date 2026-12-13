"""Civ Council by itself while Civ 6 runs, with no windows (started by autostart.sh from Steam).

    python3 -m civ_council.autostart

It waits for a game to be loaded, then starts Civ Council with its output in logs/civ-council.log.
Civ writes the list of its loaded screens to UserInterface.log once per game it loads, and that is
the signal. After you load another save it starts Civ Council again (the game's Lua states are new
then, and another game keeps its own memories). Once the game has quit it stops Civ Council the way
Ctrl+C would, so the leaders' memories are saved, and then ends.

Only one runs at a time. If Civ Council is already running (from play.command), it's left alone.
What happened goes to stdout; autostart.sh appends it to logs/autostart.log.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

REPO = Path(__file__).resolve().parents[1]
LOGS = REPO / "logs"
CIV_USER = Path.home() / "Library/Application Support/Sid Meier's Civilization VI"
UI_LOGS = [CIV_USER / "Firaxis Games/Sid Meier's Civilization VI/Logs/UserInterface.log",   # current Steam builds
           CIV_USER / "Logs/UserInterface.log"]                                              # older Aspyr builds
LOADED = b"Contexts containing controls"   # Civ's summary of the screens a loaded game set up
GAME = "Civ6.app/Contents/MacOS/Civ6_Exe"   # matches Civ6_Exe and Civ6_Exe_Child
COUNCIL_ARGS = ["--game", "civ6", "--provider", "claude-code", "--model", "haiku"]
COUNCIL_MARK = "civ_council.web --game civ6"


def log(message: str) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), message, flush=True)


# ---- the game -------------------------------------------------------------------------------
def read_ui_log(paths: list[Path] = UI_LOGS) -> tuple[int, int, int] | None:
    """(file identity, size, games loaded so far) of the newest UserInterface.log, or None."""
    found = [p for p in paths if p.exists()]
    if not found:
        return None
    path = max(found, key=lambda p: p.stat().st_mtime)
    try:
        st = path.stat()
        return st.st_ino, st.st_size, path.read_bytes().count(LOADED)
    except OSError:
        return None


class LoadWatch:
    """Says when Civ has loaded a game since it last looked, from UserInterface.log.

    Civ starts the file afresh each time it starts; a game loaded adds one summary of its screens.
    """

    def __init__(self, read: Callable[[], tuple[int, int, int] | None] = read_ui_log):
        self.read = read
        self.seen: tuple[int, int, int] | None = None

    def new_load(self) -> bool:
        now = self.read()
        if now is None:
            return False
        before, self.seen = self.seen, now
        if before is None:
            return False   # whatever was loaded before this started up counts as old
        ident, size, count = now
        if ident != before[0] or size < before[1]:   # the game started again and wrote a new log
            return count > 0
        return count > before[2]


def program_of(pid: int) -> str:
    """The name of the program a process runs ("Python", "Civ6_Exe_Child", "zsh"...), "" if it's gone."""
    try:
        return subprocess.run(["/bin/ps", "-o", "ucomm=", "-p", str(pid)], capture_output=True, text=True,
                              timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def running(pattern: str, program: str, exclude: int | None = None) -> bool:
    """Is `program` (part of its name, any case) running with `pattern` in its command line, besides `exclude`
    and this process? The program counts: a shell whose script merely mentions the pattern isn't it."""
    try:
        out = subprocess.run(["/usr/bin/pgrep", "-f", pattern], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    pids = [int(p) for p in out.split() if p.isdigit() and int(p) not in (os.getpid(), exclude)]
    return any(program.lower() in program_of(pid).lower() for pid in pids)


# ---- Civ Council ------------------------------------------------------------------------------
def start_council() -> subprocess.Popen:
    """Civ Council in its own session (it outlives a killed helper), output to logs/civ-council.log."""
    LOGS.mkdir(exist_ok=True)
    path = LOGS / "civ-council.log"
    if path.exists() and path.stat().st_size > 5_000_000:
        path.replace(LOGS / "civ-council.old.log")
    out = open(path, "a", encoding="utf-8")
    out.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} Civ Council starts =====\n")
    out.flush()
    env = {k: v for k, v in os.environ.items() if not k.startswith("DYLD_")}   # no Steam overlay in it
    env["PYTHONUNBUFFERED"] = "1"
    return subprocess.Popen([sys.executable, "-m", "civ_council.web", *COUNCIL_ARGS], cwd=REPO, stdout=out,
                            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env, start_new_session=True)


def stop_council(proc, wait: float = 30.0) -> None:
    """Like Ctrl+C: Civ Council saves the leaders' memories and ends. Forced only if it hangs."""
    if proc is None or proc.poll() is not None:
        return
    proc.send_signal(signal.SIGINT)
    try:
        proc.wait(wait)
    except subprocess.TimeoutExpired:
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()


class Supervisor:
    """Starts, restarts and stops Civ Council as games load and the game quits. Time is injectable."""

    def __init__(self, game_running: Callable[[], bool], loads: LoadWatch, start=start_council,
                 stop=stop_council, council_elsewhere: Callable[[int | None], bool] | None = None,
                 clock: Callable[[], float] = time.monotonic, grace: float = 15.0, gone_after: float = 45.0,
                 wait_for_game: float = 300.0, retry: float = 20.0, max_tries: int = 5, start_now: bool = False):
        self.game_running, self.loads, self.start, self.stop = game_running, loads, start, stop
        self.council_elsewhere = council_elsewhere or (lambda ours: running(COUNCIL_MARK, "python", exclude=ours))
        self.clock, self.grace, self.gone_after = clock, grace, gone_after
        self.wait_for_game, self.retry, self.max_tries = wait_for_game, retry, max_tries
        self.proc = None
        self.start_at: float | None = clock() if start_now else None   # --now: a game is already loaded
        self.tries = 0
        self.began = clock()
        self.last_game: float | None = None

    def tick(self) -> bool:
        """One look around. False once it's time to end (the game quit, or never came)."""
        now = self.clock()
        game = self.game_running()
        if game:
            self.last_game = now
        elif self.last_game is None and now - self.began > self.wait_for_game:
            log("the game never started; ending")
            return False
        elif self.last_game is not None and now - self.last_game > self.gone_after:
            log("the game has quit; stopping Civ Council")
            return False
        if self.loads.new_load():
            log("a game was loaded")
            if self.proc is not None and self.proc.poll() is None:
                log("stopping Civ Council to start it again for this game")
                self.stop(self.proc)
            self.proc, self.tries, self.start_at = None, 0, now + self.grace
        if self.proc is not None and self.proc.poll() is not None:
            code = self.proc.returncode
            log(f"Civ Council ended by itself (exit code {code}); see logs/civ-council.log")
            self.proc = None
            if code == 0:   # stopped cleanly (Ctrl+C, a restart for new code): not a failed try
                self.tries = 0
            if self.tries < self.max_tries:
                self.start_at = now + self.retry
        if self.start_at is not None and now >= self.start_at and game:
            self.start_at = None
            if self.council_elsewhere(None):
                log("Civ Council is already running (play.command?); leaving it be")
            else:
                self.tries += 1
                self.proc = self.start()
                log(f"Civ Council started (try {self.tries})")
        return True

    def run(self, poll: float = 2.0, sleep: Callable[[float], None] = time.sleep) -> None:
        try:
            while self.tick():
                sleep(poll)
        finally:
            self.stop(self.proc)
            self.proc = None


# ---- one at a time ----------------------------------------------------------------------------
def claim(pidfile: Path) -> bool:
    """True if no other helper is running; then this one is written down as the one."""
    try:
        other = int(pidfile.read_text().strip())
        if other != os.getpid() and running("civ_council.autostart", "python") and _alive(other):
            return False
    except (OSError, ValueError):
        pass
    pidfile.parent.mkdir(exist_ok=True)
    pidfile.write_text(str(os.getpid()))
    return True


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def main() -> None:
    try:
        os.setsid()   # its own session: Steam ending the game's process group doesn't take it along
    except OSError:
        pass
    pidfile = LOGS / "autostart.pid"
    if not claim(pidfile):
        log("another autostart is already running; ending")
        return
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))   # stop Civ Council properly on the way out
    now = "--now" in sys.argv[1:]   # a game is loaded already: start Civ Council at once
    log(f"autostart up (pid {os.getpid()}, Python {sys.version.split()[0]}); "
        + ("starting Civ Council for the game that's loaded" if now else "waiting for a game to load"))
    try:
        Supervisor(lambda: running(GAME, "Civ6"), LoadWatch(), start_now=now).run()
    finally:
        try:
            if pidfile.read_text().strip() == str(os.getpid()):
                pidfile.unlink()
        except OSError:
            pass
        log("autostart ended")


if __name__ == "__main__":
    main()
