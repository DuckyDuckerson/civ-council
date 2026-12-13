"""The mod's rule that Civ's own AI starts no wars (mod/CivCouncil/Data/CivCouncil_WarByLeaders.sql).

Checked against Civ's own gameplay database as the game last built it (its Cache/DebugGameplay.sqlite, written
with CopyDatabasesToDisk), on a copy. Skipped on a machine without the game.
"""
from __future__ import annotations

import shutil
import sqlite3
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

MOD = Path(__file__).resolve().parents[1] / "mod" / "CivCouncil"
SQL = MOD / "Data" / "CivCouncil_WarByLeaders.sql"
GAME_DB = (Path.home() / "Library" / "Application Support" / "Sid Meier's Civilization VI" / "Firaxis Games"
           / "Sid Meier's Civilization VI" / "Cache" / "DebugGameplay.sqlite")
WARS = ("DIPLOACTION_DECLARE_SURPRISE_WAR", "DIPLOACTION_DECLARE_FORMAL_WAR", "DIPLOACTION_DECLARE_HOLY_WAR",
        "DIPLOACTION_DECLARE_LIBERATION_WAR", "DIPLOACTION_DECLARE_RECONQUEST_WAR",
        "DIPLOACTION_DECLARE_PROTECTORATE_WAR", "DIPLOACTION_DECLARE_COLONIAL_WAR",
        "DIPLOACTION_DECLARE_TERRITORIAL_WAR", "DIPLOACTION_DECLARE_WAR_MINOR_CIV")


@pytest.fixture()
def db(tmp_path):
    if not GAME_DB.exists():
        pytest.skip("Civ 6's gameplay database isn't on this machine")
    copy = tmp_path / "gameplay.sqlite"
    shutil.copy(GAME_DB, copy)
    con = sqlite3.connect(copy)
    con.execute("PRAGMA foreign_keys = ON")
    before = {r for r in con.execute("SELECT StateType, DiplomaticActionType, AiAllowed FROM DiplomaticStateActions")}
    con.executescript(SQL.read_text(encoding="utf-8"))
    yield con, before
    con.close()


def rows(con, where: str = "1") -> set[tuple]:
    return set(con.execute(f"SELECT StateType, DiplomaticActionType, AiAllowed FROM DiplomaticStateActions WHERE {where}"))


def test_civs_own_ai_may_declare_no_war_of_any_kind(db):
    con, before = db
    wars = rows(con, "DiplomaticActionType IN (" + ",".join(f"'{w}'" for w in WARS) + ")")
    assert wars and all(allowed == 0 for _, _, allowed in wars)
    assert {a for _, a, _ in wars} == {a for _, a, _ in before if a in WARS}   # every kind the game has


def test_its_opinion_no_longer_turns_into_war_nor_do_its_deals(db):
    con, _ = db
    assert not list(con.execute("SELECT 1 FROM DiplomaticStateTransitions WHERE TransitionState = 'DIPLO_STATE_WAR'"))
    assert not rows(con, "DiplomaticActionType = 'DIPLOACTION_JOINT_WAR'")       # turn 100: a joint-war deal
    assert all(allowed == 0 for _, _, allowed in rows(con, "DiplomaticActionType = 'DIPLOACTION_DEFENSIVE_PACT'"))


def test_everything_else_is_as_civ_had_it(db):
    con, before = db
    touched = set(WARS) | {"DIPLOACTION_JOINT_WAR", "DIPLOACTION_DEFENSIVE_PACT"}
    assert {r for r in before if r[1] not in touched} == {r for r in rows(con) if r[1] not in touched}
    peace = rows(con, "DiplomaticActionType IN ('DIPLOACTION_MAKE_PEACE', 'DIPLOACTION_PROPOSE_PEACE_DEAL')")
    assert peace == {r for r in before if r[1] in ("DIPLOACTION_MAKE_PEACE", "DIPLOACTION_PROPOSE_PEACE_DEAL")}


def test_the_mod_applies_it_when_a_game_loads_without_tying_saves_to_it():
    mod = ET.parse(MOD / "CivCouncil.modinfo").getroot()
    assert mod.findtext("Properties/AffectsSavedGames") == "0"   # a save made with it loads without it
    update = mod.find("InGameActions/UpdateDatabase")
    assert update is not None and update.findtext("File") == "Data/CivCouncil_WarByLeaders.sql"
    assert "Data/CivCouncil_WarByLeaders.sql" in [f.text for f in mod.findall("Files/File")]
    assert SQL.exists()


def test_no_attack_operation_asks_for_war(db):
    """Turn 108: with the rows above in place, Greece's Attack Enemy City operation still declared a surprise war.
    Its Operation Diplomacy node, "Desires War", doesn't look at AiAllowed."""
    con, _ = db
    wishes = list(con.execute(
        "SELECT t.TreeName, t.DefaultData FROM TreeData t JOIN BehaviorTreeNodes n "
        "ON n.TreeName = t.TreeName AND n.NodeId = t.NodeId "
        "JOIN NodeDataDefinitions d ON d.NodeType = n.NodeType AND d.DefnId = t.DefnId "
        "WHERE n.NodeType = 'Operation Diplomacy' AND d.DataName = 'Desires War'"))
    assert {tree for tree, _ in wishes} >= {"Early City Assault", "Siege City Assault"}
    assert all(value == "0" for _, value in wishes)
    denounce = list(con.execute(
        "SELECT t.DefaultData FROM TreeData t JOIN BehaviorTreeNodes n ON n.TreeName = t.TreeName AND n.NodeId = t.NodeId "
        "WHERE n.NodeType = 'Operation Diplomacy' AND t.DefnId = 0 AND t.DefaultData = '1'"))
    assert denounce                                                    # the rest of the node as Civ had it


def test_civs_ai_settles_only_where_and_when_a_leader_says(db):
    """"Council Settle": Civ's own settle plan (it has the settler built, escorts it, founds the city) aimed at the
    leader's site with an ordinary target; Civ's own "Settle New City" is neither triggered nor allowed."""
    con, _ = db
    assert list(con.execute("SELECT TargetType, BehaviorTree, SelfStart, AllowTargetUpdate, TargetLuaScript "
                            "FROM AiOperationDefs WHERE OperationName = 'Council Settle'")) == \
        [("TARGET_SETTLE_LOCATION", "Settle City Op", 0, 0, None)]
    assert list(con.execute("SELECT TeamName FROM AiOperationTeams WHERE OperationName = 'Council Settle'")) == \
        [("Settle City Team",)]                                       # a settler, and an escort
    assert [r[0] for r in con.execute("SELECT OperationDef FROM AllowedOperations "
                                      "WHERE OperationDef LIKE '%Settle%'")] == ["Council Settle"]
    assert not list(con.execute("SELECT 1 FROM AiFavoredItems WHERE Item = 'TRIGGER_SETTLE_SPOT'"))
    # a target supplied by a script froze the game (probe 19)
    assert not list(con.execute("SELECT 1 FROM AiOperationDefs WHERE TargetType = 'TARGET_SCRIPT_SUPPLIED'"))
    assert not list(con.execute("PRAGMA foreign_key_check"))
