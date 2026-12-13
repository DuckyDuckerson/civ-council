-- ===========================================================================
-- Civ Council: Next Turn waits for the council.
--
-- Civ's own Action Panel (the Next Turn button), of the ruleset in play, with one check added: while
-- the Civ Council leaders or your advisor still think about this turn, the button says so and the turn
-- doesn't end (the button, Enter, the End Turn hotkey, auto end turn). Civ's own reasons to wait (a
-- research to pick, units needing orders) come first, as always. The check is the in-game window's
-- (CivCouncil.lua, through ExposedMembers): it knows what Civ Council is doing, and when Civ Council
-- isn't running (no word from it for a few seconds) the button is Civ's own again.
-- Shift+Enter still ends the turn at once: Civ's own forced end turn, left as it is.
-- ===========================================================================

-- The panel this game would have without the mod (a replacement takes the place of the expansion's own).
-- Which expansion is in play, asked the way Civ6Common.lua asks it.
local function IsActive( modId )
	local ok, active = pcall(function() return Modding.IsModActive(modId); end);
	return ok and active == true;
end
if IsActive("4873eb62-8ccc-4574-b784-dda455e74e68") then       -- Gathering Storm
	include("ActionPanel_Expansion2.lua");
elseif IsActive("1B28771A-C749-434B-9053-D1380C553DE9") then   -- Rise and Fall
	include("ActionPanel_Expansion1.lua");
else
	include("ActionPanel.lua");
end

local CC_DoEndTurn        = DoEndTurn;
local CC_OnRefresh        = OnRefresh;
local CC_AllowAutoEndTurn = AllowAutoEndTurn_Expansion;
local CC_LateInitialize   = LateInitialize;

-- What Civ Council says about the turn: the button's words and tooltip while it thinks, else nil.
local function CouncilHolds()
	local cc = (ExposedMembers ~= nil) and ExposedMembers.CivCouncil or nil;
	if cc == nil or type(cc.Gate) ~= "function" then return nil; end
	local ok, text, tip = pcall(cc.Gate);
	if ok and text ~= nil then return text, tip; end
	return nil;
end

-- Would Next Turn end the turn now? Not while Civ itself has something for you first.
local function WouldEndTurn()
	local me = Game.GetLocalPlayer();
	local pPlayer = Players[me];
	if pPlayer == nil or not pPlayer:IsTurnActive() then return false; end
	if NotificationManager.GetFirstEndTurnBlocking(me) ~= EndTurnBlockingTypes.NO_ENDTURN_BLOCKING then return false; end
	if CheckUnitsHaveMovesState() or CheckCityRangeAttackState() then return false; end
	return true;
end

-- ===========================================================================
function DoEndTurn( optionalNewBlocker )
	if optionalNewBlocker == nil and WouldEndTurn() and CouncilHolds() ~= nil then
		ContextPtr:RequestRefresh();   -- the button says why
		return;
	end
	CC_DoEndTurn( optionalNewBlocker );
end

-- ===========================================================================
function OnRefresh()
	CC_OnRefresh();
	local pPlayer = Players[Game.GetLocalPlayer()];
	if pPlayer == nil or not pPlayer:IsAlive() then return; end
	if not pPlayer:IsTurnActiveComplete() or UI.IsProcessingMessages() then return; end   -- Civ's own "please wait"
	if not WouldEndTurn() then return; end
	local text, tip = CouncilHolds();
	if text == nil then return; end
	Controls.EndTurnText:SetText( text );
	Controls.EndTurnButton:SetToolTipString( (tip ~= nil and tip ~= "") and tip or text );
	Controls.EndTurnButton:SetDisabled( true );
	Controls.EndTurnButtonLabel:SetDisabled( true );
	SetEndTurnFlashing( 0 );   -- steady: nothing to press yet
end

-- ===========================================================================
function AllowAutoEndTurn_Expansion()
	if CouncilHolds() ~= nil then return false; end
	return CC_AllowAutoEndTurn();
end

-- ===========================================================================
--	LUA Event: the in-game window says the council started or stopped thinking (or what about)
-- ===========================================================================
function OnCivCouncilGate( isHolding )
	ContextPtr:RequestRefresh();
	if not isHolding then   -- done: auto end turn may go on
		pcall(function() CheckAutoEndTurn( NotificationManager.GetFirstEndTurnBlocking(Game.GetLocalPlayer()) ); end);
	end
end

-- ===========================================================================
function LateInitialize()
	CC_LateInitialize();
	ContextPtr:SetRefreshHandler( OnRefresh );   -- the base game set its own before this file ran
	LuaEvents.CivCouncil_Gate.Add( OnCivCouncilGate );
end
