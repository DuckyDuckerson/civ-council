-- Civ Council: Civ's own AI doesn't start wars. A war starts when a Civ Council leader (Claude) declares it,
-- through the bridge's Lua (Diplomacy:DeclareWarOn), and Civ's AI then fights it.
--
-- How Civ's AI came to war on its own (base rules, DiplomaticActions.xml):
--   * it picks a declaration from DiplomaticStateActions, where AiAllowed says whether the AI may pick it
--     (the game already sets AiAllowed=0 on, for example, DENOUNCE in DIPLO_STATE_FRIENDLY);
--   * its opinion drives the state machine, and DIPLO_STATE_DENOUNCED -> DIPLO_STATE_WAR runs GoToWar;
--   * two AIs agree a deal with Joint War items, and both declare war on the target (turn 100 of the
--     December 2026 game: America and Greece on the player).
--   * an attack operation ("Attack Enemy City", "Attack Walled City" and their wartime versions, trees
--     "Early City Assault" and "Siege City Assault") gets its army ready and its "Operation Diplomacy" node,
--     with "Desires War", has the war declared. That path doesn't look at AiAllowed: on turn 108, with the
--     rows below already in place, Greece's Attack Enemy City operation declared a surprise war on Brazil.
-- You keep every declaration: AiAllowed is for the AI only. Joint war goes for everyone: Civ Council's own
-- joint wars are group pacts, declared through the bridge. Once a leader has declared a war, the same
-- operations fight it (their "Is At War" branches).

UPDATE DiplomaticStateActions SET AiAllowed = 0
WHERE DiplomaticActionType IN (
	'DIPLOACTION_DECLARE_SURPRISE_WAR', 'DIPLOACTION_DECLARE_FORMAL_WAR', 'DIPLOACTION_DECLARE_HOLY_WAR',
	'DIPLOACTION_DECLARE_LIBERATION_WAR', 'DIPLOACTION_DECLARE_RECONQUEST_WAR',
	'DIPLOACTION_DECLARE_PROTECTORATE_WAR', 'DIPLOACTION_DECLARE_COLONIAL_WAR',
	'DIPLOACTION_DECLARE_TERRITORIAL_WAR', 'DIPLOACTION_DECLARE_WAR_MINOR_CIV',
	'DIPLOACTION_DEFENSIVE_PACT');

DELETE FROM DiplomaticStateActions WHERE DiplomaticActionType = 'DIPLOACTION_JOINT_WAR';

DELETE FROM DiplomaticStateTransitions WHERE TransitionState = 'DIPLO_STATE_WAR';

-- No attack operation asks for war: "Desires War" (DefnId 2 of the Operation Diplomacy node) off in every tree.
UPDATE TreeData SET DefaultData = '0'
WHERE DefnId = 2 AND EXISTS (
	SELECT 1 FROM BehaviorTreeNodes AS n
	WHERE n.TreeName = TreeData.TreeName AND n.NodeId = TreeData.NodeId AND n.NodeType = 'Operation Diplomacy');

-- Where cities go is the leaders' call too (this file holds every decision taken from Civ's own AI; its name is
-- from when it held only war: renaming it would change the .modinfo, which Civ reads only when it starts).
-- "Council Settle": Civ's AI's own settle plan (tree "Settle City Op": it recruits a settler or has one built,
-- escorts it, walks it there and founds the city), aimed at the site a leader chose. The bridge starts it with
-- Ai_Military:StartScriptedOperationWithTargetAndRally("Council Settle", -1, site, rally), the way its "attack"
-- order starts "Attack Enemy City" (probe 2). The target is an ordinary settle location: with a target a script
-- supplies (TARGET_SCRIPT_SUPPLIED) Civ's AI called into Lua from a worker thread and the game froze (probe 19).
-- AllowTargetUpdate 0: the site stays the leader's. No OperationType: not held back by the one-settle limit.
INSERT OR REPLACE INTO AiOperationDefs (OperationName, TargetType, EnemyType, BehaviorTree, Priority, MaxTargetDistInRegion,
	MaxTargetDistInArea, MaxTargetDistInWorld, SelfStart, AllowTargetUpdate)
VALUES ('Council Settle', 'TARGET_SETTLE_LOCATION', 'NONE', 'Settle City Op', 4, -1, -1, -1, 0, 0);

INSERT OR REPLACE INTO AiOperationTeams (TeamName, OperationName, MinUnits, MaxUnits, InitialStrengthAdvantage,
	OngoingStrengthAdvantage, SafeRallyPoint)
VALUES ('Settle City Team', 'Council Settle', 1, -1, 0, 1, 1);

INSERT OR REPLACE INTO AllowedOperations (ListType, OperationDef) VALUES ('Default_List', 'Council Settle');

-- And Civ's AI settles nowhere on its own: its "Settle New City" (started when it wants a new city, trigger
-- TRIGGER_SETTLE_SPOT) is neither triggered nor allowed any more. Settlers come from "Council Settle", when a leader
-- orders a city: the plan has one built when there's none. No site from a leader, no new city.
DELETE FROM AiFavoredItems WHERE ListType = 'DefaultTriggeredTrees' AND Item = 'TRIGGER_SETTLE_SPOT';
DELETE FROM AllowedOperations WHERE OperationDef = 'Settle New City';
