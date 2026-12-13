-- ===========================================================================
-- Civ Council: the chat window inside Civ 6.
--
-- Civ's Lua has no network or files, so Civ Council (the Python program, play.command) does the
-- talking, through the tuner port and the InGame Lua state:
--   Civ Council -> window: ExposedMembers.CivCouncil.Deliver({...}) with whatever changed
--   window -> Civ Council: ExposedMembers.CivCouncil.Poll() prints what you did here, as
--                          "CCQ|seq|part|parts|hex" lines (hex keeps Cyrillic intact on the way)
-- The window keeps no state of its own that matters: after a reload Civ Council sends it all again.
--
-- Game quirks (as found by LLM Leaders, MIT, see ../LICENSE-LLM-Leaders.txt):
-- - Lua patterns stay explicit ("[ \t]", not "%s"): the classes follow the OS locale and catch
--   bytes of UTF-8 (Cyrillic).
-- - Captions are set from Lua: Cyrillic in an XML String attribute doesn't show.
-- - Labels draw "\n" as a box: line breaks are [NEWLINE].
-- - A context added with AddUserInterfaces starts hidden.
-- ===========================================================================

include("InstanceManager");

local m_ChanIM = InstanceManager:new("ChannelInstance", "Button", Controls.ChannelStack);
local m_ItemIM = InstanceManager:new("ItemInstance", "Root", Controls.MessageStack);
local m_ActIM  = InstanceManager:new("ActionInstance", "Button", Controls.ActionStack);
local m_TalkIM = InstanceManager:new("ActionInstance", "Button", Controls.TalkStack);
local m_RowIM  = InstanceManager:new("RowInstance", "Root", Controls.PanelStack);

local MAX_ITEMS  = 200;   -- kept per chat
local SHOW_ITEMS = 120;   -- drawn per chat
local LINK_QUIET = 6.0;   -- seconds without hearing from Civ Council = it isn't running
local ARM_TIME   = 3.5;   -- seconds a dangerous button waits for its second click
local CHUNK      = 1500;  -- hex characters per printed line
local COMMIT_WAIT = 0.15; -- seconds: a box that commits as it loses focus (a click elsewhere) shows it by then
local ENTER_WAIT  = 0.3;  -- seconds Enter waits for the box's own commit before the box is read instead
local MAX_DEAL    = 2000; -- the most gold (or favor) one side of a deal can hold, as Civ Council takes it

local g_Session  = string.gsub(tostring({}), "[^0-9A-Za-z]", "");   -- new each time the window loads
local g_Boot     = "";    -- which run of Civ Council the data came from
local g_Rev      = 0;
local g_Channels = {};    -- from Civ Council, in display order: {key=, kind=, section=, title=, sub=, ...}
local g_Feeds    = {};    -- [channel key] = { item, ... }
local g_Unread   = {};    -- [channel key] = count
local g_Props    = {};    -- [proposal id] = {expires=n}: offers still open
local g_Pacts    = {};    -- [pact id] = {open=bool, status=, waiting=}
local g_Status   = {};    -- {kind=, who=, n=, text=}: who is thinking
local g_AdvStatus = {};   -- the same for your advisor, who answers while the leaders think
local g_Thinking = false; -- Civ Council still at work on this turn (its leaders, your advisor): Next Turn waits
local g_SeenTurn = nil;   -- the last turn Civ Council saw begin
local g_GateKey  = "";    -- what Next Turn was last told (ActionPanel_CivCouncil.lua)
local g_Turn     = 0;
local g_Selected = "world";
local g_Outbox   = {};
local g_Seq      = 0;
local g_Time     = 0;
local g_LastLink = -100;
local g_Armed    = nil;   -- "<action>|<leader>" waiting for its second click
local g_ArmedAt  = 0;
local g_Flash    = nil;   -- a short note under the chat ("Sent")
local g_FlashAt  = 0;
local g_ShownKey = nil;   -- the chat drawn last, to keep your place in it
local g_ShownLast = 0;
local g_Commit   = nil;   -- {text=, at=}: what the box committed, until it's clear that was Enter
local g_EnterAt  = nil;   -- when Enter was seen while you typed
local g_LostAt   = -100;  -- when the box last lost focus
local g_Met      = {};    -- the leaders you've met, {id=, name=}: whom a new group chat can have
local g_MyOffers = {};    -- [proposal id] = true: your offers still awaiting an answer
local g_Panel    = nil;   -- the form over the chat: {kind=, ch=, to=, rows={...}, ...}
local g_Fields   = {};    -- the form's edit boxes (Civ's hotkeys stay quiet while you type in them)

-- ---------------------------------------------------------------------------
-- Words
-- ---------------------------------------------------------------------------
local L10N = {
	en = {
		title = "Civ Council", open_tip = "Talk to the leaders (Civ Council)", close_tip = "Close (Esc)",
		send = "Send", accept = "Accept", decline = "Decline", you = "You",
		sec_channels = "Channels", sec_groups = "Group chats", sec_secret = "Secret group chats", sec_leaders = "Leaders",
		world = "World", world_sub = "Everyone hears this",
		news = "World News", news_sub = "What happened each turn",
		advisor = "Advisor", advisor_sub = "Your own counsel", advisor_picks = "Advisor: this turn's picks",
		spy = "Spy", spy_sub = "Their private messages",
		minds = "Minds", minds_sub = "What each leader is thinking",
		group_closed = "Closed", group_left = "You left", dead = "Eliminated",
		war = "At war", allied = "Allied", declared_friends = "Friends", peace = "At peace", denounced = "Denounced you",
		make_peace = "Offer peace", propose_friendship = "Offer friendship", propose_alliance = "Offer alliance",
		break_alliance = "Break alliance", end_friendship = "End friendship", denounce = "Denounce",
		declare_war = "Declare war", confirm = "Sure? Click again",
		link_on = "[COLOR_GREEN]Civ Council is connected[ENDCOLOR]  ·  Turn {1}",
		link_off = "[COLOR_RED]Civ Council isn't running[ENDCOLOR]: start play.command",
		turn = "Turn {1}", answered = "Answered or expired", in_force = "In force", waiting = "Waiting for {1}",
		expires_now = "Expires at the end of this turn", expires_in = "Expires in {1} turns",
		thinking = "{1} is composing a reply…", advisor_thinking = "Your advisor is thinking…",
		advisor_review = "Your advisor is looking over your empire…", intro = "Getting to know the leaders…",
		strategy = "Leaders planning a grand strategy: {1}", many = "Leaders thinking: {1}",
		gate = "The council is thinking…", gate_new_turn = "Civ Council is reading the new turn…",
		sent = "Sent", rumor = "rumor about {1}",
		pick_research = "Research", pick_civic = "Civic", pick_cities = "Cities", pick_diplomacy = "Diplomacy",
		pick_watch = "Watch out", pick_current = "you're on it already", pick_building = "it's building that already",
		pick_settle = "New city", pick_pinned = "marked on your map (Advisor's pin)",
		empty_world_none = "You haven't met any leaders yet. Explore; leaders appear here once you meet them.",
		empty_world = "The world is quiet. Say something to every leader at once, or end your turn.",
		empty_news = "No news yet. A digest appears here after each turn.",
		empty_spy = "Nothing overheard yet.", empty_minds = "No thoughts yet. They show up here as each leader thinks.",
		empty_advisor = "Ask your advisor anything: what to research, whether an offer is fair, who to trust. Its picks for each turn show up here too.",
		empty_chat = "No words exchanged yet. They're waiting to hear from you.",
		pick_government = "Government", pick_keep = "Keep {1}", pick_policies = "Policy cards",
		ties = "Agreements", ties_title = "Agreements with {1}", close = "Close",
		ties_relation = "Relations", ties_access = "Diplomatic access", ties_deals = "Deals in force", ties_pacts = "Pacts",
		ties_no_deals = "No deals in force", ties_no_pacts = "No pacts", ties_left = "{1} left", ties_forever = "open-ended",
		ties_waiting = "awaiting an answer", ties_offered_you = "offered to you", yes = "yes", no = "no",
		my_delegation = "Your delegation with them", my_embassy = "Your embassy with them",
		their_delegation = "Their delegation with you", their_embassy = "Their embassy with you",
		you_give_item = "You give: {1}", they_give_item = "{1} gives: {2}", gold_per_turn_item = "{1} gold per turn",
		turn_1 = "turn", turn_few = "turns", turn_many = "turns",
		reflecting = "{1} is reflecting on the past…",
		waiting_answer = "Awaiting answer…",
		deal = "Deal", pact = "Pact", send_delegation = "Delegation 25[ICON_Gold]", open_embassy = "Embassy 50[ICON_Gold]",
		invite = "Invite", leave = "Leave the group", new_group = "+ New group chat", counter = "Counter-offer",
		offer = "Offer", cancel = "Cancel", create = "Create",
		deal_title = "A deal with {1}", counter_title = "A counter-offer to {1}", pact_title = "A pact with {1}",
		loading = "Finding out what you could trade…", trade_error = "Can't trade right now: {1}",
		deal_hint = "Tick what you give and what you want; type amounts. Empty fields count for nothing.",
		at_war_hint = "You're at war: this is a peace offer, and its terms are carried out with the peace.",
		you_give = "You give", they_give = "{1} gives", nothing_to_trade = "Nothing to trade",
		deal_gold = "Gold (you can give up to {1})", deal_gold_per_turn = "Gold per turn, 30 turns (up to {1})",
		deal_favor = "Diplomatic favor (up to {1})", deal_strategic = "{1} (up to {2})",
		deal_open_borders = "Open borders", deal_city = "The city of {1}", note = "Message",
		deal_empty = "Put something in the deal first.",
		pact_hint = "An agreement in words: Civ doesn't enforce it; the leaders keep their word or break it.",
		pact_name = "Name", pact_terms = "Terms", pact_turns = "How many turns (empty: until someone ends it)",
		pact_need = "A pact needs a name and terms.",
		group_title = "A new group chat", group_hint = "Only its members see it. You can invite others later.",
		group_name = "Name", group_members = "Who's in it:", group_need = "Pick at least one leader.",
		group_default = "Group chat", invite_title = "Invite to {1}", invite_need = "Pick whom to invite.",
		invite_none = "Everyone you've met is in it already.",
	},
	ru = {
		title = "Совет цивилизаций", open_tip = "Говорить с лидерами (Civ Council)", close_tip = "Закрыть (Esc)",
		send = "Отправить", accept = "Принять", decline = "Отклонить", you = "Вы",
		sec_channels = "Каналы", sec_groups = "Групповые чаты", sec_secret = "Тайные группы", sec_leaders = "Лидеры",
		world = "Мир", world_sub = "Слышат все лидеры",
		news = "Новости мира", news_sub = "Что случилось за ход",
		advisor = "Советник", advisor_sub = "Ваш собственный советник", advisor_picks = "Советник: советы на ход",
		spy = "Шпион", spy_sub = "Их личная переписка",
		minds = "Мысли", minds_sub = "О чём думает каждый лидер",
		group_closed = "Закрыт", group_left = "Вы вышли", dead = "Выбыл",
		war = "Война", allied = "Союзники", declared_friends = "Друзья", peace = "Мирные отношения", denounced = "Осудил вас",
		make_peace = "Предложить мир", propose_friendship = "Предложить дружбу", propose_alliance = "Предложить союз",
		break_alliance = "Разорвать союз", end_friendship = "Прекратить дружбу", denounce = "Осудить",
		declare_war = "Объявить войну", confirm = "Точно? Ещё раз",
		link_on = "[COLOR_GREEN]Civ Council подключён[ENDCOLOR]  ·  Ход {1}",
		link_off = "[COLOR_RED]Civ Council не запущен[ENDCOLOR]: запустите play.command",
		turn = "Ход {1}", answered = "Ответ дан или срок истёк", in_force = "Действует", waiting = "Ждём: {1}",
		expires_now = "Истекает в конце этого хода", expires_in = "Истекает через {1} х.",
		thinking = "{1} пишет ответ…", advisor_thinking = "Советник думает…",
		advisor_review = "Советник изучает вашу империю…", intro = "Лидеры знакомятся с миром…",
		strategy = "Лидеры обдумывают большую стратегию: {1}", many = "Лидеры думают: {1}",
		gate = "Совет думает…", gate_new_turn = "Совет читает новый ход…",
		sent = "Отправлено", rumor = "слух о {1}",
		pick_research = "Исследование", pick_civic = "Социальный институт", pick_cities = "Города",
		pick_diplomacy = "Дипломатия", pick_watch = "Осторожно", pick_current = "уже изучаете", pick_building = "уже строится",
		pick_settle = "Новый город", pick_pinned = "отмечено на карте меткой «Советник»",
		empty_world_none = "Вы ещё не встретили ни одного лидера. Исследуйте мир: лидеры появятся здесь после встречи.",
		empty_world = "В мире тихо. Обратитесь сразу ко всем лидерам или завершите ход.",
		empty_news = "Новостей пока нет. Сводка появляется здесь после каждого хода.",
		empty_spy = "Пока ничего не подслушано.", empty_minds = "Мыслей пока нет. Они появляются здесь, когда лидеры думают.",
		empty_advisor = "Спросите советника о чём угодно: что исследовать, честное ли предложение, кому верить. Здесь же его советы на каждый ход.",
		empty_chat = "Вы ещё не говорили. Лидер ждёт вашего слова.",
		pick_government = "Правительство", pick_keep = "Оставить: {1}", pick_policies = "Карточки политик",
		ties = "Договорённости", ties_title = "Договорённости: {1}", close = "Закрыть",
		ties_relation = "Отношения", ties_access = "Дипломатический доступ", ties_deals = "Действующие сделки", ties_pacts = "Договоры",
		ties_no_deals = "Действующих сделок нет", ties_no_pacts = "Договоров нет", ties_left = "ещё {1}", ties_forever = "бессрочно",
		ties_waiting = "ждёт ответа", ties_offered_you = "предложен вам", yes = "есть", no = "нет",
		my_delegation = "Ваша делегация у них", my_embassy = "Ваше посольство у них",
		their_delegation = "Их делегация у вас", their_embassy = "Их посольство у вас",
		you_give_item = "Вы отдаёте: {1}", they_give_item = "{1} отдаёт: {2}", gold_per_turn_item = "{1} золота за ход",
		turn_1 = "ход", turn_few = "хода", turn_many = "ходов",
		reflecting = "{1} вспоминает прошлое…",
		waiting_answer = "Ждём ответа…",
		deal = "Сделка", pact = "Договор", send_delegation = "Делегация 25[ICON_Gold]", open_embassy = "Посольство 50[ICON_Gold]",
		invite = "Пригласить", leave = "Выйти из группы", new_group = "+ Новая группа", counter = "Встречное",
		offer = "Предложить", cancel = "Отмена", create = "Создать",
		deal_title = "Сделка: {1}", counter_title = "Встречное предложение: {1}", pact_title = "Договор: {1}",
		loading = "Узнаю, что можно предложить…", trade_error = "Сейчас торговать нельзя: {1}",
		deal_hint = "Отметьте, что отдаёте и что хотите получить, впишите суммы. Пустые поля не считаются.",
		at_war_hint = "Вы воюете: это предложение мира, его условия выполняются вместе с миром.",
		you_give = "Вы отдаёте", they_give = "{1} отдаёт", nothing_to_trade = "Предложить нечего",
		deal_gold = "Золото (можно до {1})", deal_gold_per_turn = "Золото за ход, 30 ходов (до {1})",
		deal_favor = "Дипломатическая благосклонность (до {1})", deal_strategic = "{1} (до {2})",
		deal_open_borders = "Открытые границы", deal_city = "Город {1}", note = "Сообщение",
		deal_empty = "Сначала положите что-нибудь в сделку.",
		pact_hint = "Договор на словах: Civ его не проверяет, лидеры сами держат слово или нарушают его.",
		pact_name = "Название", pact_terms = "Условия", pact_turns = "Срок в ходах (пусто: пока кто-то не расторгнет)",
		pact_need = "У договора должны быть название и условия.",
		group_title = "Новая групповая беседа", group_hint = "Её видят только участники. Позвать других можно потом.",
		group_name = "Название", group_members = "Кто в ней:", group_need = "Выберите хотя бы одного лидера.",
		group_default = "Беседа", invite_title = "Пригласить в «{1}»", invite_need = "Выберите, кого пригласить.",
		invite_none = "Все, кого вы встретили, уже здесь.",
	},
};

local function Safe(fn, default)
	local ok, r = pcall(fn);
	if ok and r ~= nil then return r; end
	return default;
end

-- The game's text language: Locale.GetCurrentLanguage().Type is "ru_RU" and the like (as in Options.lua)
local function DetectLang()
	local id = Safe(function() return Locale.GetCurrentLanguage().Type; end, nil)
		or Safe(function() return Locale.GetCurrentLanguageIdentifier(); end, "");
	if string.sub(tostring(id), 1, 2) == "ru" then return "ru"; end
	return "en";
end

local g_Lang = DetectLang();

local function T(key)
	local d = L10N[g_Lang] or L10N.en;
	return d[key] or L10N.en[key] or key;
end

-- T(key) with {1}, {2}... filled in
local function F(key, ...)
	local s = T(key);
	local args = { ... };
	for i = 1, #args do
		local v = string.gsub(tostring(args[i]), "%%", "%%%%");
		s = string.gsub(s, "{" .. i .. "}", v);
	end
	return s;
end

-- Labels draw "\n" as a box: [NEWLINE] instead
local function UIText(s)
	s = tostring(s or "");
	s = string.gsub(s, "\r", "");
	s = string.gsub(s, "\n", "[NEWLINE]");
	return s;
end

local function Turns(n)
	n = tonumber(n) or 0;
	local m, form = math.abs(n) % 100, "turn_many";
	if m < 11 or m > 14 then
		if m % 10 == 1 then form = "turn_1"; elseif m % 10 >= 2 and m % 10 <= 4 then form = "turn_few"; end
	end
	return tostring(n) .. " " .. T(form);
end

local function Trim(s)
	s = string.gsub(s, "^[ \t\r\n]+", "");
	s = string.gsub(s, "[ \t\r\n]+$", "");
	return s;
end

local function Hex(s)
	return (string.gsub(tostring(s or ""), ".", function(c) return string.format("%02X", string.byte(c)); end));
end

local function Color(inst, control, r, g, b, a)
	pcall(function() inst[control]:SetColor(UI.GetColorValue(r, g, b, a)); end);
end

-- ---------------------------------------------------------------------------
-- Channels
-- ---------------------------------------------------------------------------
local FIXED = { world = true, news = true, advisor = true, spy = true, minds = true };

local function FindChannel(key)
	for _, c in ipairs(g_Channels) do
		if c.key == key then return c; end
	end
	return nil;
end

local function ChannelTitle(c)
	if FIXED[c.kind] then return T(c.kind); end
	return c.title or c.key;
end

local function ChannelSub(c)
	if FIXED[c.kind] then return T(c.kind .. "_sub"); end
	if c.kind == "leader" then
		local stance = c.denounced and T("denounced") or T(c.stance or "peace");
		if type(c.ties) == "table" and c.ties.ends_in ~= nil then
			stance = stance .. " (" .. F("ties_left", Turns(c.ties.ends_in)) .. ")";
		end
		return stance .. "  ·  " .. (c.sub or "");
	end
	if c.kind == "dead" then return T("dead") .. "  ·  " .. (c.sub or ""); end
	if c.kind == "group" then
		if c.state == "closed" then return T("group_closed"); end
		if c.state == "left" then return T("group_left"); end
	end
	return c.sub or "";
end

local function CanWrite(c)
	if c == nil then return false; end
	if c.kind == "world" or c.kind == "advisor" or c.kind == "leader" then return true; end
	if c.kind == "group" then return c.can_write == true; end
	return false;
end

local function ActionLabel(kind, stance)
	if kind == "break_alliance" and stance ~= "allied" then return T("end_friendship"); end
	return T(kind);
end

local function IsOpen()
	return not Controls.Window:IsHidden();
end

-- ---------------------------------------------------------------------------
-- What you do here, for Civ Council to pick up
-- ---------------------------------------------------------------------------
local function Enqueue(kind, a, b)
	table.insert(g_Outbox, { kind, tostring(a or ""), tostring(b or "") });
end

local function Flash(text)
	g_Flash = text;
	g_FlashAt = g_Time;
end

-- The box commits whenever it loses focus, and you didn't press Enter: that text stays in the box, unsent
local function LeaveBox()
	g_LostAt = g_Time;
	g_Commit, g_EnterAt = nil, nil;
end

-- A table as JSON, for what's too rich for an event's two strings (a deal, a pact, a group's members).
-- Strings go as they are (UTF-8): only quotes, backslashes and control bytes are escaped.
local function Json(v)
	local t = type(v);
	if t == "boolean" then return v and "true" or "false"; end
	if t == "number" then return string.format("%d", math.floor(v)); end
	if t == "string" then
		return '"' .. (string.gsub(v, '[%z\1-\31"\\]', function(c) return string.format("\\u%04x", string.byte(c)); end)) .. '"';
	end
	if t ~= "table" then return "null"; end
	local out = {};
	if #v > 0 then
		for i = 1, #v do out[i] = Json(v[i]); end
		return "[" .. table.concat(out, ",") .. "]";
	end
	for k, x in pairs(v) do table.insert(out, Json(tostring(k)) .. ":" .. Json(x)); end
	return "{" .. table.concat(out, ",") .. "}";
end

-- ---------------------------------------------------------------------------
-- Drawing
-- ---------------------------------------------------------------------------
local RefreshAll;   -- defined below
local OpenDeal;     -- the deal form, also opened from a leader's offer (a counter-offer)

local function UpdateOpenButton()
	local total = 0;
	for _, n in pairs(g_Unread) do total = total + n; end
	if total > 0 then
		Controls.OpenButton:SetText(T("title") .. "  (" .. total .. ")");
	else
		Controls.OpenButton:SetText(T("title"));
	end
end

local function UpdateConnection()
	if (g_Time - g_LastLink) > LINK_QUIET then
		Controls.Connection:SetText(T("link_off"));
	else
		Controls.Connection:SetText(F("link_on", g_Turn));
	end
end

-- A status in words: who is thinking, or about what
local function StatusOf(s)
	s = s or {};
	if s.kind == "thinking" or s.kind == "reflecting" then return F(s.kind, s.who or ""); end
	if s.kind == "advisor_thinking" or s.kind == "advisor_review" or s.kind == "intro" then return T(s.kind); end
	if s.kind == "strategy" or s.kind == "many" then return F(s.kind, s.n or ""); end
	return s.text or "";
end

local function StatusText()
	if g_Flash ~= nil then return g_Flash; end
	local s = g_Status or {};
	if g_Selected == "advisor" and g_AdvStatus ~= nil and (g_AdvStatus.kind ~= nil or g_AdvStatus.text ~= nil) then
		s = g_AdvStatus;
	end
	return StatusOf(s);
end

-- Next Turn waits for Civ Council (ActionPanel_CivCouncil.lua asks here): while its leaders or your advisor are
-- still at work, and until it has seen your turn begin. Only while Civ Council runs: quiet for LINK_QUIET
-- seconds, it's taken as stopped and the turn is yours to end. The button's words and tooltip, or nil.
local function Gate()
	if (g_Time - g_LastLink) > LINK_QUIET then return nil; end
	local now = Safe(function() return Game.GetCurrentGameTurn(); end, nil);
	local behind = g_SeenTurn ~= nil and now ~= nil and g_SeenTurn < now;
	if not g_Thinking and not behind then return nil; end
	local lines = {};
	if behind then table.insert(lines, T("gate_new_turn")); end
	for _, s in ipairs({ g_Status, g_AdvStatus }) do
		local text = StatusOf(s);
		if text ~= "" and text ~= lines[#lines] then table.insert(lines, text); end
	end
	if #lines == 0 then return T("gate"); end
	return T("gate"), table.concat(lines, "[NEWLINE]");
end

-- Next Turn hears when what it should say changes
local function CheckGate()
	local text, tip = Gate();
	local key = tostring(text) .. "|" .. tostring(tip);
	if key ~= g_GateKey then
		g_GateKey = key;
		pcall(function() LuaEvents.CivCouncil_Gate(text ~= nil); end);
	end
end

local function ShowRow(inst, height)
	inst.Button:SetSizeY(height);
	pcall(function() inst.Bg:SetSizeY(height); inst.Sel:SetSizeY(height); end);
end

local function AddHeading(text)
	local inst = m_ChanIM:GetInstance();
	ShowRow(inst, 26);
	inst.Button:SetDisabled(true);
	inst.Button:RegisterCallback(Mouse.eLClick, function() end);
	inst.Sel:SetHide(true);
	inst.Rule:SetHide(true);
	Color(inst, "Bg", 0, 0, 0, 0);
	inst.Name:SetOffsetY(0);
	inst.Name:SetText("[COLOR_Grey]" .. text .. "[ENDCOLOR]");
	inst.Info:SetHide(true);
	inst.Unread:SetText("");
end

local function AddChannelRow(c)
	local inst = m_ChanIM:GetInstance();
	ShowRow(inst, 44);
	inst.Button:SetDisabled(false);
	inst.Rule:SetHide(false);
	inst.Name:SetOffsetY(-8);
	inst.Info:SetHide(false);
	if c.kind == "leader" or c.kind == "dead" then
		Color(inst, "Bg", 0.08, 0.18, 0.29, 0.9);
	elseif c.kind == "group" then
		Color(inst, "Bg", 0.12, 0.20, 0.16, 0.9);
	else
		Color(inst, "Bg", 0.20, 0.13, 0.30, 0.9);
	end
	local name = ChannelTitle(c);
	if c.kind == "dead" then name = "[COLOR_Grey]" .. name .. "[ENDCOLOR]"; end
	inst.Name:SetText(name);
	inst.Info:SetText(ChannelSub(c));
	local n = g_Unread[c.key] or 0;
	inst.Unread:SetText(n > 0 and tostring(n) or "");
	inst.Sel:SetHide(c.key ~= g_Selected);
	local key = c.key;
	inst.Button:RegisterCallback(Mouse.eLClick, function() SelectChannel(key); end);
end

local SECTIONS = { channels = "sec_channels", groups = "sec_groups", secret = "sec_secret", leaders = "sec_leaders" };

local function RefreshChannels()
	m_ChanIM:ResetInstances();
	local section = nil;
	for _, c in ipairs(g_Channels) do
		if c.section ~= section then
			section = c.section;
			if SECTIONS[section] then AddHeading(T(SECTIONS[section])); end
		end
		AddChannelRow(c);
	end
	Controls.NewGroupButton:SetHide(#g_Met == 0);
	Controls.ChannelStack:CalculateSize();
	Controls.ChannelScroll:CalculateInternalSize();
end

-- An offer they answer: its button waits for the answer (Civ Council says so with each delivery; until then
-- the click itself marks it, so a second click doesn't send it twice)
local ANSWERED = { make_peace = true, propose_friendship = true, propose_alliance = true, send_delegation = true,
	open_embassy = true };

local function ActionButton(inst, a, label)
	if a.pending then
		inst.Button:SetText(T("waiting_answer"));
		pcall(function() inst.Button:SetToolTipString(label); end);
	else
		pcall(function() inst.Button:SetToolTipString(""); end);
	end
	inst.Button:SetDisabled(a.pending == true);
end

local function RefreshActions(c)
	m_ActIM:ResetInstances();
	local acts = (c ~= nil and c.kind == "leader" and c.actions) or {};
	Controls.ActionStack:SetHide(#acts == 0);
	for _, a in ipairs(acts) do
		local inst = m_ActIM:GetInstance();
		local tag = a.type .. "|" .. c.key;
		local armed = (g_Armed == tag);
		inst.Button:SetText(armed and T("confirm") or ActionLabel(a.type, c.stance));
		ActionButton(inst, a, ActionLabel(a.type, c.stance));
		local kind, target, danger = a.type, c.key, a.danger;
		inst.Button:RegisterCallback(Mouse.eLClick, function()
			if a.pending then return; end
			if danger and g_Armed ~= tag then
				g_Armed = tag;
				g_ArmedAt = g_Time;
				RefreshAll();
				return;
			end
			g_Armed = nil;
			Enqueue("act", kind, target);
			if ANSWERED[kind] then a.pending = true; end
			Flash(T("sent"));
			RefreshAll();
		end);
	end
	Controls.ActionStack:CalculateSize();
end

-- ---------------------------------------------------------------------------
-- Forms over the chat: a deal, a pact, a new group chat, an invitation
-- ---------------------------------------------------------------------------
local function InForm()
	for _, box in ipairs(g_Fields) do
		if Safe(function() return box:HasFocus(); end, false) then return true; end
	end
	return false;
end

local function ClosePanel()
	if g_Panel == nil then return; end
	for _, box in ipairs(g_Fields) do pcall(function() box:DropFocus(); end); end
	g_Panel = nil;
	g_Fields = {};
	m_RowIM:ResetInstances();
	Controls.Panel:SetHide(true);
end

local function OpenPanel(kind, ch, title, hint, ok)
	ClosePanel();
	LeaveBox();   -- the chat box gives up the focus: what's in it stays there, unsent
	pcall(function() Controls.InputBox:DropFocus(); end);
	g_Panel = { kind = kind, ch = ch, rows = {} };
	g_Fields = {};
	m_RowIM:ResetInstances();
	Controls.PanelTitle:SetText(UIText(title));
	Controls.PanelHint:SetText(UIText(hint or ""));
	Controls.PanelStatus:SetText("");
	Controls.PanelOK:SetText(ok);
	Controls.PanelOK:SetDisabled(false);
	Controls.PanelCancel:SetText(T("cancel"));
	Controls.PanelCancel:SetHide(false);
	return g_Panel;
end

local function FinishPanel()
	Controls.PanelStack:CalculateSize();
	Controls.PanelScroll:CalculateInternalSize();
	pcall(function() Controls.PanelScroll:SetScrollValue(0); end);
	RefreshAll();
end

-- row = {kind="heading"|"toggle"|"amount"|"field", text=, key=, ...}: drawn, and kept to be read on OK
local function AddRow(row)
	local inst = m_RowIM:GetInstance();
	row.inst = inst;
	inst.Caption:SetHide(true);
	inst.Toggle:SetHide(true);
	inst.AmountBox:SetHide(true);
	inst.FieldBox:SetHide(true);
	if row.kind == "heading" then
		inst.Caption:SetHide(false);
		inst.Caption:SetText(row.dim and ("[COLOR_Grey]" .. UIText(row.text) .. "[ENDCOLOR]")
			or ("[COLOR_LIGHTBLUE]" .. UIText(row.text) .. "[ENDCOLOR]"));
	elseif row.kind == "toggle" then
		inst.Toggle:SetHide(false);
		local function draw()
			inst.Toggle:SetText((row.on and "[ICON_CheckSuccess] " or "") .. UIText(row.text));
			pcall(function() inst.Toggle:SetSelected(row.on == true); end);
		end
		draw();
		inst.Toggle:RegisterCallback(Mouse.eLClick, function() row.on = not row.on; draw(); end);
	elseif row.kind == "amount" then
		inst.Caption:SetHide(false);
		inst.Caption:SetText(UIText(row.text));
		inst.AmountBox:SetHide(false);
		inst.Amount:SetText(row.value ~= nil and tostring(row.value) or "");
		table.insert(g_Fields, inst.Amount);
	elseif row.kind == "field" then
		inst.Caption:SetHide(false);
		inst.Caption:SetText(UIText(row.text));
		inst.FieldBox:SetHide(false);
		inst.Field:SetText(row.value or "");
		table.insert(g_Fields, inst.Field);
	end
	table.insert(g_Panel.rows, row);
	return row;
end

local function RowNumber(row)
	local n = tonumber(Trim(row.inst.Amount:GetText() or ""));
	if n == nil then return 0; end
	n = math.floor(n);
	if row.max ~= nil then n = math.min(n, row.max); end
	return math.max(0, n);
end

-- The value of the form's field (or amount) with that key
local function Field(key)
	for _, r in ipairs(g_Panel.rows) do
		if r.key == key then
			if r.kind == "amount" then return RowNumber(r); end
			if r.kind == "field" then return Trim(r.inst.Field:GetText() or ""); end
		end
	end
	return nil;
end

-- A resource by its type, as the game names it, and whether it's a luxury (those go one at a time)
local function ResourceInfo(key)
	return Safe(function()
		local row = GameInfo.Resources[key];
		if row == nil then return nil; end
		return { name = Locale.Lookup(row.Name), luxury = row.ResourceClassType == "RESOURCECLASS_LUXURY" };
	end, nil) or { name = tostring(key), luxury = false };
end

-- One side of the deal: what can go in it (Civ's trade screen), started from `preset` (their offer, countered)
local function DealSide(side, title, have, preset)
	AddRow({ kind = "heading", text = title });
	local before = #g_Panel.rows;
	for _, key in ipairs({ "gold", "gold_per_turn", "favor" }) do
		local n = tonumber(have[key] or 0) or 0;
		if n > 0 then
			AddRow({ kind = "amount", side = side, key = key, max = math.min(n, MAX_DEAL), text = F("deal_" .. key, n),
				value = preset[key] });
		end
	end
	local res = {};
	for key, n in pairs(have.resources or {}) do
		local info = ResourceInfo(key);
		table.insert(res, { key = key, n = tonumber(n) or 0, name = info.name, luxury = info.luxury });
	end
	table.sort(res, function(a, b) return a.name < b.name; end);
	local want = preset.resources or {};
	for _, r in ipairs(res) do
		if r.luxury then
			AddRow({ kind = "toggle", side = side, key = "resource", res = r.key, text = r.name, on = want[r.key] ~= nil });
		else
			AddRow({ kind = "amount", side = side, key = "resource", res = r.key, max = math.min(r.n, 100),
				text = F("deal_strategic", r.name, r.n), value = want[r.key] });
		end
	end
	if have.open_borders then
		AddRow({ kind = "toggle", side = side, key = "open_borders", text = T("deal_open_borders"),
			on = preset.open_borders == true });
	end
	local wanted = {};
	for _, name in ipairs(preset.cities or {}) do wanted[name] = true; end
	for _, name in ipairs(have.cities or {}) do
		AddRow({ kind = "toggle", side = side, key = "city", city = name, text = F("deal_city", name), on = wanted[name] == true });
	end
	if #g_Panel.rows == before then AddRow({ kind = "heading", text = T("nothing_to_trade"), dim = true }); end
end

-- What can go in the deal has come (Civ Council asked the game): the form fills in
local function BuildDeal(t)
	local panel = g_Panel;
	panel.loading = false;
	panel.rows = {};
	g_Fields = {};
	m_RowIM:ResetInstances();
	if not t.ok then
		Controls.PanelHint:SetText(UIText(F("trade_error", t.error or "")));
		Controls.PanelOK:SetDisabled(true);
		FinishPanel();
		return;
	end
	Controls.PanelHint:SetText(t.at_war and T("at_war_hint") or T("deal_hint"));
	local counter = (type(t.counter) == "table") and t.counter or {};
	local c = FindChannel(panel.ch);
	DealSide("give", T("you_give"), t.you_can_give or {}, counter.you_give or {});
	DealSide("ask", F("they_give", c and ChannelTitle(c) or ""), t.they_can_give or {}, counter.you_get or {});
	AddRow({ kind = "field", key = "note", text = T("note") });
	Controls.PanelOK:SetDisabled(false);
	FinishPanel();
end

OpenDeal = function(ch, counter)
	local c = FindChannel(ch);
	if c == nil then return; end
	local panel = OpenPanel("deal", ch, F(counter ~= nil and "counter_title" or "deal_title", ChannelTitle(c)), T("loading"), T("offer"));
	panel.to = ch;
	panel.counter = counter;
	panel.loading = true;
	Controls.PanelOK:SetDisabled(true);
	Enqueue("trade", ch, counter or "");
	FinishPanel();
end

local function OpenPact(ch)
	local c = FindChannel(ch);
	if c == nil then return; end
	local panel = OpenPanel("pact", ch, F("pact_title", ChannelTitle(c)), T("pact_hint"), T("offer"));
	panel.to = ch;
	AddRow({ kind = "field", key = "title", text = T("pact_name") });
	AddRow({ kind = "field", key = "terms", text = T("pact_terms") });
	AddRow({ kind = "amount", key = "turns", max = 1000, text = T("pact_turns") });
	AddRow({ kind = "field", key = "note", text = T("note") });
	FinishPanel();
	pcall(function() panel.rows[1].inst.Field:TakeFocus(); end);
end

local function OpenGroup()
	OpenPanel("group", g_Selected, T("group_title"), T("group_hint"), T("create"));
	AddRow({ kind = "field", key = "name", text = T("group_name") });
	AddRow({ kind = "heading", text = T("group_members") });
	for _, m in ipairs(g_Met) do
		AddRow({ kind = "toggle", key = "member", id = m.id, text = m.name, on = false });
	end
	FinishPanel();
end

local function OpenInvite(c)
	OpenPanel("invite", c.key, F("invite_title", ChannelTitle(c)), "", T("invite"));
	for _, m in ipairs(c.invite or {}) do
		AddRow({ kind = "toggle", key = "member", id = m.id, text = m.name, on = false });
	end
	if #g_Panel.rows == 0 then
		AddRow({ kind = "heading", text = T("invite_none"), dim = true });
		Controls.PanelOK:SetDisabled(true);
	end
	FinishPanel();
end

-- What's in force with a leader (read only): relations and how long they still run, access both ways, the deals,
-- your pacts. Civ Council sends it with the chat list (c.ties).
local function DealItemText(d)
	if d.kind == "gold_per_turn" then return F("gold_per_turn_item", d.amount or 0); end
	if d.kind == "open_borders" then return T("deal_open_borders"); end
	local name = d.name or "?";
	if (tonumber(d.amount) or 0) > 1 and d.kind == "resource" then name = name .. " ×" .. tostring(d.amount); end
	return name;
end

local function OpenTies(c)
	local t = (type(c.ties) == "table") and c.ties or {};
	OpenPanel("ties", c.key, F("ties_title", ChannelTitle(c)), "", T("close"));
	Controls.PanelCancel:SetHide(true);
	AddRow({ kind = "heading", text = T("ties_relation") });
	local stance = c.denounced and T("denounced") or T(c.stance or "peace");
	if t.ends_in ~= nil then stance = stance .. " (" .. F("ties_left", Turns(t.ends_in)) .. ")"; end
	AddRow({ kind = "heading", text = stance, dim = true });
	if t.my_delegation ~= nil then
		AddRow({ kind = "heading", text = T("ties_access") });
		for _, key in ipairs({ "my_delegation", "my_embassy", "their_delegation", "their_embassy" }) do
			AddRow({ kind = "heading", dim = true, text = T(key) .. ": " .. (t[key] and T("yes") or T("no")) });
		end
	end
	AddRow({ kind = "heading", text = T("ties_deals") });
	local deals = t.deals or {};
	for _, d in ipairs(deals) do
		local line = d.from_me and F("you_give_item", DealItemText(d)) or F("they_give_item", ChannelTitle(c), DealItemText(d));
		if d.ends_in ~= nil then line = line .. " (" .. F("ties_left", Turns(d.ends_in)) .. ")"; end
		AddRow({ kind = "heading", dim = true, text = line });
	end
	if #deals == 0 then AddRow({ kind = "heading", dim = true, text = T("ties_no_deals") }); end
	AddRow({ kind = "heading", text = T("ties_pacts") });
	local pacts = t.pacts or {};
	for _, pact in ipairs(pacts) do
		local tail;
		if pact.status == "offered" then
			tail = pact.mine and T("ties_waiting") or T("ties_offered_you");
		else
			tail = pact.left ~= nil and F("ties_left", Turns(pact.left)) or T("ties_forever");
		end
		AddRow({ kind = "heading", dim = true, text = "«" .. tostring(pact.title or "") .. "»: " .. tostring(pact.terms or "") .. " (" .. tail .. ")" });
	end
	if #pacts == 0 then AddRow({ kind = "heading", dim = true, text = T("ties_no_pacts") }); end
	FinishPanel();
end

local function CollectDeal()
	local give, ask = {}, {};
	for _, r in ipairs(g_Panel.rows) do
		local side = (r.side == "give" and give) or (r.side == "ask" and ask) or nil;
		if side ~= nil then
			if r.kind == "amount" then
				local n = RowNumber(r);
				if n > 0 and r.key == "resource" then
					side.resources = side.resources or {};
					side.resources[r.res] = n;
				elseif n > 0 then
					side[r.key] = n;
				end
			elseif r.kind == "toggle" and r.on then
				if r.key == "resource" then
					side.resources = side.resources or {};
					side.resources[r.res] = 1;
				elseif r.key == "open_borders" then
					side.open_borders = true;
				elseif r.key == "city" then
					side.cities = side.cities or {};
					table.insert(side.cities, r.city);
				end
			end
		end
	end
	return give, ask;
end

local function Picked()
	local out = {};
	for _, r in ipairs(g_Panel.rows) do
		if r.key == "member" and r.on then table.insert(out, r.id); end
	end
	return out;
end

local function OnPanelOK()
	local p = g_Panel;
	if p == nil or p.loading then return; end
	if p.kind == "ties" then   -- read only: OK just closes it
		ClosePanel();
		RefreshAll();
		return;
	end
	if p.kind == "deal" then
		local give, ask = CollectDeal();
		if next(give) == nil and next(ask) == nil then Controls.PanelStatus:SetText(T("deal_empty")); return; end
		Enqueue("deal", p.to, Json({ give = give, ask = ask, note = Field("note"), counter_to = p.counter }));
	elseif p.kind == "pact" then
		local title, terms, turns = Field("title") or "", Field("terms") or "", Field("turns") or 0;
		if title == "" or terms == "" then Controls.PanelStatus:SetText(T("pact_need")); return; end
		Enqueue("pact_offer", p.to, Json({ title = title, terms = terms, turns = (turns > 0) and turns or nil,
			note = Field("note") }));
	elseif p.kind == "group" then
		local ids = {};
		for _, id in ipairs(Picked()) do table.insert(ids, tonumber(id) or id); end
		if #ids == 0 then Controls.PanelStatus:SetText(T("group_need")); return; end
		local name = Field("name") or "";
		Enqueue("group_new", (name ~= "") and name or T("group_default"), Json(ids));
	elseif p.kind == "invite" then
		local ids = Picked();
		if #ids == 0 then Controls.PanelStatus:SetText(T("invite_need")); return; end
		for _, id in ipairs(ids) do Enqueue("group_invite", p.ch, id); end
	end
	ClosePanel();
	Flash(T("sent"));
	RefreshAll();
end

-- A button of the second row: a form, or an offer that goes at once
local function Talk(kind, c)
	if kind == "ties" then
		OpenTies(c);
	elseif kind == "deal" then
		OpenDeal(c.key, nil);
	elseif kind == "pact" then
		OpenPact(c.key);
	elseif kind == "invite" then
		OpenInvite(c);
	else
		if kind == "leave" then Enqueue("group_leave", c.key, ""); else Enqueue("act", kind, c.key); end
		Flash(T("sent"));
		RefreshAll();
	end
end

local function RefreshTalks(c)
	m_TalkIM:ResetInstances();
	local acts = (c ~= nil and c.talks) or {};
	Controls.TalkStack:SetHide(#acts == 0);
	for _, a in ipairs(acts) do
		local inst = m_TalkIM:GetInstance();
		local tag = a.type .. "|" .. c.key;
		inst.Button:SetText((g_Armed == tag) and T("confirm") or T(a.type));
		ActionButton(inst, a, T(a.type));
		local kind, danger = a.type, a.danger;
		inst.Button:RegisterCallback(Mouse.eLClick, function()
			if a.pending then return; end
			if ANSWERED[kind] then a.pending = true; end
			if danger and g_Armed ~= tag then
				g_Armed = tag;
				g_ArmedAt = g_Time;
				RefreshAll();
				return;
			end
			g_Armed = nil;
			Talk(kind, c);
		end);
	end
	Controls.TalkStack:CalculateSize();
end

local function ResetItem(inst)
	inst.Author:SetHide(true);
	inst.Quote:SetHide(true);
	inst.Text:SetHide(false);
	inst.Buttons:SetHide(true);
	inst.Other:SetHide(true);
	inst.Note:SetHide(true);
end

local function Line(inst, text)
	inst.Text:SetText(text);
end

local function AnswerButtons(inst, onYes, onNo)
	inst.Buttons:SetHide(false);
	inst.Yes:SetText(T("accept"));
	inst.No:SetText(T("decline"));
	inst.Yes:RegisterCallback(Mouse.eLClick, onYes);
	inst.No:RegisterCallback(Mouse.eLClick, onNo);
end

-- A tech or civic as the game names it, in its language: the name Civ Council sent, else the game's own
local function TypeName(kind, name)
	if name ~= nil and name ~= "" then return name; end
	return Safe(function()
		local row = GameInfo.Technologies[kind] or GameInfo.Civics[kind];
		return row and Locale.Lookup(row.Name) or nil;
	end, nil) or tostring(kind or "");
end

-- The advisor's picks for the turn, worded here so they follow the game's language. A card to read at a glance:
-- each part under its own heading, what to do on a line of its own, and why in grey under it.
local function PicksText(p)
	local out = {};
	local function head(key, color)
		if #out > 0 then table.insert(out, ""); end   -- a blank line between parts
		table.insert(out, (color or "[COLOR_LIGHTBLUE]") .. T(key) .. "[ENDCOLOR]");
	end
	local function why(w, indent)
		if w ~= nil and w ~= "" then table.insert(out, (indent or "") .. "[COLOR_Grey]" .. w .. "[ENDCOLOR]"); end
	end
	if p.headline ~= nil and p.headline ~= "" then table.insert(out, p.headline); end
	for _, k in ipairs({ "research", "civic" }) do
		local v = p[k];
		if type(v) == "table" and v.pick ~= nil then
			head("pick_" .. k);
			table.insert(out, TypeName(v.pick, v.name) .. (v.current and ("  ·  " .. T("pick_current")) or ""));
			if not v.current then why(v.why); end
		end
	end
	if type(p.government) == "table" then   -- only on a turn it can change
		head("pick_government");
		table.insert(out, p.government.keep and F("pick_keep", p.government.name or "") or tostring(p.government.name or p.government.pick));
		why(p.government.why);
	end
	if type(p.policies) == "table" and #p.policies > 0 then   -- the turn it's free to change them
		head("pick_policies");
		for _, x in ipairs(p.policies) do table.insert(out, "• " .. tostring(x)); end
	end
	if type(p.settle) == "table" then
		head("pick_settle");
		local where = (p.settle.where ~= nil and p.settle.where ~= "") and (p.settle.where .. "  ·  ") or "";
		table.insert(out, where .. T("pick_pinned"));
		why(p.settle.why);
	end
	if type(p.cities) == "table" and #p.cities > 0 then
		head("pick_cities");
		for _, c in ipairs(p.cities) do
			table.insert(out, "• " .. tostring(c.city) .. ": " .. tostring(c.build)
				.. (c.current and ("  ·  " .. T("pick_building")) or ""));
			if not c.current then why(c.why, "    "); end
		end
	end
	for _, part in ipairs({ { "pick_diplomacy", p.diplomacy }, { "pick_watch", p.watch_out, "[COLOR_RED]" } }) do
		local items = part[2];
		if type(items) == "table" and #items > 0 then
			head(part[1], part[3]);
			for _, x in ipairs(items) do table.insert(out, "• " .. tostring(x)); end
		end
	end
	return table.concat(out, "\n");
end

local function Note(inst, text)
	if text == nil or text == "" then return; end
	inst.Note:SetHide(false);
	inst.Note:SetText(text);
end

local function ShowItem(it, c)
	local inst = m_ItemIM:GetInstance();
	ResetItem(inst);
	local kind = it.kind;
	local text = UIText(it.text);
	if kind == "turn" or kind == "divider" then
		if kind == "turn" and it.turn ~= nil then text = F("turn", it.turn); end
		Line(inst, "[COLOR_Grey]—  " .. text .. "  —[ENDCOLOR]");
	elseif kind == "message" then
		-- Every message is signed, yours "You"; in a one-to-one chat the other side is the chat's own name
		local who = it.who;
		if c.kind == "advisor" then who = T("advisor"); end
		if (who == nil or who == "") and c.kind == "leader" then who = ChannelTitle(c); end
		if it.mine then
			inst.Author:SetHide(false);
			inst.Author:SetText("[COLOR_LIGHTBLUE]" .. T("you") .. "[ENDCOLOR]");
		elseif who ~= nil and who ~= "" then
			inst.Author:SetHide(false);
			inst.Author:SetText(UIText(who));
		end
		if it.quote ~= nil and it.quote ~= "" then
			inst.Quote:SetHide(false);
			inst.Quote:SetText("« " .. UIText(it.quote) .. " »");
		end
		if it.rumor ~= nil and it.rumor ~= "" then
			text = "[COLOR_Grey](" .. F("rumor", UIText(it.rumor)) .. ")[ENDCOLOR] " .. text;
		end
		Line(inst, text);
		if it.mine and it.offer ~= nil and g_MyOffers[it.offer] then Note(inst, T("waiting_answer")); end
	elseif kind == "proposal" then
		Line(inst, "[COLOR_LIGHTBLUE]" .. text .. "[ENDCOLOR]");
		local open = g_Props[it.prop];
		if open ~= nil then
			local id = tostring(it.prop);
			AnswerButtons(inst,
				function() Enqueue("respond", id, "1"); g_Props[it.prop] = nil; Flash(T("sent")); RefreshAll(); end,
				function() Enqueue("respond", id, "0"); g_Props[it.prop] = nil; Flash(T("sent")); RefreshAll(); end);
			if open.expires ~= nil then
				Note(inst, open.expires <= 1 and T("expires_now") or F("expires_in", open.expires));
			end
			if open.deal then   -- their deal: answer it with one of your own
				local ch, pid = it.ch, it.prop;
				inst.Other:SetHide(false);
				inst.Other:SetText(T("counter"));
				inst.Other:RegisterCallback(Mouse.eLClick, function() OpenDeal(ch, pid); end);
			end
		else
			Note(inst, T("answered"));
		end
	elseif kind == "pact" then
		Line(inst, "[COLOR_LIGHTBLUE]" .. text .. "[ENDCOLOR]");
		local p = g_Pacts[it.pact];
		if p ~= nil and p.open then
			local id = tostring(it.pact);
			AnswerButtons(inst,
				function() Enqueue("pact", id, "1"); p.open = false; Flash(T("sent")); RefreshAll(); end,
				function() Enqueue("pact", id, "0"); p.open = false; Flash(T("sent")); RefreshAll(); end);
			if p.expires ~= nil then
				Note(inst, p.expires <= 1 and T("expires_now") or F("expires_in", p.expires));
			end
		elseif p ~= nil and p.status == "active" then
			Note(inst, T("in_force"));
		elseif p ~= nil and p.waiting ~= nil and p.waiting ~= "" then
			Note(inst, F("waiting", UIText(p.waiting)));
		end
	elseif kind == "news" or kind == "picks" or kind == "thought" then
		local who = it.who;
		if kind == "picks" then
			who = T("advisor_picks");
			if type(it.picks) == "table" then text = UIText(PicksText(it.picks)); end
		end
		if who ~= nil and who ~= "" then
			inst.Author:SetHide(false);
			inst.Author:SetText(UIText(who));
		end
		Line(inst, text);
	elseif kind == "error" then
		Line(inst, "[COLOR_RED]" .. text .. "[ENDCOLOR]");
	elseif kind == "treaty" and c.kind ~= "world" then   -- what came of an offer: done
		Line(inst, "[COLOR_GREEN][ICON_CheckSuccess] " .. text .. "[ENDCOLOR]");
	elseif kind == "declined" then                       -- turned down
		Line(inst, "[COLOR_Grey][ICON_CheckFail] " .. text .. "[ENDCOLOR]");
	else
		Line(inst, "[COLOR_Grey]" .. text .. "[ENDCOLOR]");
	end
	inst.Buttons:CalculateSize();
	inst.Root:CalculateSize();
end

local function EmptyText(c)
	if c.kind == "world" then
		local met = false;
		for _, x in ipairs(g_Channels) do
			if x.kind == "leader" then met = true; end
		end
		return met and T("empty_world") or T("empty_world_none");
	end
	if c.kind == "news" or c.kind == "spy" or c.kind == "minds" or c.kind == "advisor" then return T("empty_" .. c.kind); end
	return T("empty_chat");
end

local function LayoutChat()
	pcall(function()
		local H = Controls.ChatArea:GetSizeY();
		local rows = Controls.ActionStack:IsHidden() and 0 or 1;
		Controls.TalkStack:SetOffsetY(42 + rows * 36);
		if not Controls.TalkStack:IsHidden() then rows = rows + 1; end
		local top = 42 + rows * 36;
		local inputH = Controls.InputArea:IsHidden() and 0 or 44;
		local statusH = ((Controls.Status:GetText() or "") ~= "") and 20 or 0;
		local formH = math.max(120, H - top - statusH);   -- the status line stays readable under a form
		Controls.Panel:SetOffsetY(top);
		Controls.Panel:SetSizeY(formH);
		Controls.PanelBg:SetSizeY(formH);
		Controls.PanelScroll:SetSizeY(math.max(60, formH - 112));
		local h = math.max(80, H - top - inputH - statusH);
		Controls.MessagePanel:SetOffsetY(top);
		Controls.MessagePanel:SetSizeY(h);
		Controls.MessageBg:SetSizeY(h);
		Controls.MessageScroll:SetSizeY(h - 8);
		Controls.Status:SetOffsetY(inputH + 2);
	end);
	Controls.MessageStack:CalculateSize();
	Controls.MessageScroll:CalculateInternalSize();
end

local function RefreshMessages()
	local c = FindChannel(g_Selected);
	if c == nil then
		g_Selected = "world";
		c = FindChannel(g_Selected) or { key = "world", kind = "world" };
	end
	local keepPlace = Safe(function() return Controls.MessageScroll:GetScrollValue(); end, 1);
	m_ItemIM:ResetInstances();
	Controls.ChanTitle:SetText(UIText(ChannelTitle(c)));
	Controls.ChanSub:SetText(UIText(ChannelSub(c)));
	RefreshActions(c);
	RefreshTalks(c);
	Controls.Panel:SetHide(g_Panel == nil);
	Controls.MessagePanel:SetHide(g_Panel ~= nil);   -- under a form, no stray click reaches an offer's buttons
	Controls.InputArea:SetHide(not CanWrite(c) or g_Panel ~= nil);
	Controls.Status:SetText(StatusText());

	local feed = g_Feeds[c.key] or {};
	if #feed == 0 then
		ShowItem({ kind = "line", text = EmptyText(c) }, c);
	end
	local first = math.max(1, #feed - SHOW_ITEMS + 1);
	local turn = nil;
	for i = first, #feed do
		local it = feed[i];
		if c.kind ~= "world" and it.turn ~= nil and it.turn ~= turn then
			ShowItem({ kind = "divider", text = F("turn", it.turn) }, c);
		end
		turn = it.turn;
		ShowItem(it, c);
	end
	LayoutChat();

	-- Stay where you were reading, unless the chat changed, you were at the bottom or you just wrote
	local last = feed[#feed];
	local lastId = last and last.id or 0;
	local mine = last ~= nil and last.mine and lastId > g_ShownLast;
	if g_ShownKey ~= c.key or keepPlace > 0.97 or mine then
		Controls.MessageScroll:SetScrollValue(1);
	else
		Controls.MessageScroll:SetScrollValue(keepPlace);
	end
	g_ShownKey = c.key;
	g_ShownLast = lastId;
end

RefreshAll = function()
	UpdateOpenButton();
	if IsOpen() then
		RefreshChannels();
		RefreshMessages();
		UpdateConnection();
	end
end

-- ---------------------------------------------------------------------------
-- You
-- ---------------------------------------------------------------------------
function SelectChannel(key)
	LeaveBox();
	if key ~= g_Selected then ClosePanel(); end
	g_Selected = key;
	g_Unread[key] = 0;
	g_Armed = nil;
	RefreshAll();
	if CanWrite(FindChannel(key)) then
		pcall(function() Controls.InputBox:TakeFocus(); end);
	else
		pcall(function() Controls.InputBox:DropFocus(); end);
	end
end

local function Open()
	Controls.Window:SetHide(false);
	g_Unread[g_Selected] = 0;
	RefreshAll();
	if CanWrite(FindChannel(g_Selected)) then pcall(function() Controls.InputBox:TakeFocus(); end); end
end

local function Close()
	Controls.Window:SetHide(true);
	LeaveBox();
	pcall(function() Controls.InputBox:DropFocus(); end);
	for _, box in ipairs(g_Fields) do pcall(function() box:DropFocus(); end); end   -- the form waits, unfocused
	g_Armed = nil;
	UpdateOpenButton();
end

local function Toggle()
	if IsOpen() then Close(); else Open(); end
end

-- Enter hands the text to the commit callback (as Civ's own ChatPanel.lua reads it); the button reads the box
local function OnSend(committed)
	g_Commit, g_EnterAt = nil, nil;   -- whatever was waiting to go is this
	local c = FindChannel(g_Selected);
	if not CanWrite(c) then return; end
	local text = committed;
	if type(text) ~= "string" or text == "" then text = Controls.InputBox:GetText() or ""; end
	text = Trim(text);
	if text == "" then return; end
	Enqueue("say", c.key, text);
	Controls.InputBox:ClearString();
	Flash(T("sent"));
	RefreshAll();
end

-- Only Enter (and the button) sends. Civ's edit box commits on Enter and also whenever it loses focus: a click
-- on the map, a button or another chat. Enter keeps the focus (KeepFocus), so a commit is sent a moment later
-- if the box still has it and didn't lose it meanwhile; one Enter already vouched for goes at once.
local function OnCommit(text)
	if g_EnterAt ~= nil and (g_Time - g_EnterAt) <= ENTER_WAIT then
		OnSend(text);
		return;
	end
	g_Commit = { text = text, at = g_Time };
end

local function SettleCommit()
	if g_Commit ~= nil and (g_Time - g_Commit.at) >= COMMIT_WAIT then
		local c = g_Commit;
		g_Commit = nil;
		local focused = Safe(function() return Controls.InputBox:HasFocus(); end, false);
		if focused and math.abs(g_LostAt - c.at) > COMMIT_WAIT then OnSend(c.text); end
	end
	if g_EnterAt ~= nil and (g_Time - g_EnterAt) > ENTER_WAIT then
		g_EnterAt = nil;
		OnSend();   -- Enter, and the box didn't commit by itself: read it
	end
end

-- ---------------------------------------------------------------------------
-- Civ Council's side (called through ExposedMembers.CivCouncil from the InGame state)
-- ---------------------------------------------------------------------------
-- Prints "CCW|session|rev|boot" and then each event as "CCQ|seq|part|parts|hex", hex of
-- "kind\0a\0b", cut into lines short enough for the tuner.
function CC_Poll()
	g_LastLink = g_Time;
	print("CCW|" .. g_Session .. "|" .. tostring(g_Rev) .. "|" .. Hex(g_Boot));
	for _, ev in ipairs(g_Outbox) do
		g_Seq = g_Seq + 1;
		local hex = Hex(ev[1] .. "\0" .. ev[2] .. "\0" .. ev[3]);
		local parts = math.max(1, math.ceil(string.len(hex) / CHUNK));
		for i = 1, parts do
			print("CCQ|" .. g_Seq .. "|" .. i .. "|" .. parts .. "|" .. string.sub(hex, (i - 1) * CHUNK + 1, i * CHUNK));
		end
	end
	g_Outbox = {};
end

-- p = {reset=, boot=, rev=, turn=, channels={...}, items={...}, props={[id]={expires=}},
--      pacts={[id]={open=, status=, waiting=, expires=}}, status={kind=, who=, n=, text=},
--      thinking=, seen_turn=, notice={ch=, text=}}; anything left out stays as it was.
function CC_Deliver(p)
	if type(p) ~= "table" then return; end
	g_LastLink = g_Time;
	if p.reset then
		g_Feeds = {};
		g_Unread = {};
	end
	if p.boot ~= nil then g_Boot = p.boot; end
	if p.rev ~= nil then g_Rev = p.rev; end
	if p.turn ~= nil then g_Turn = p.turn; end
	if p.channels ~= nil then g_Channels = p.channels; end
	if p.props ~= nil then g_Props = p.props; end
	if p.pacts ~= nil then g_Pacts = p.pacts; end
	if p.status ~= nil then g_Status = p.status; end
	if p.advisor_status ~= nil then g_AdvStatus = p.advisor_status; end
	if p.thinking ~= nil then g_Thinking = p.thinking; end
	if p.seen_turn ~= nil then g_SeenTurn = p.seen_turn; end
	if p.met ~= nil then g_Met = p.met; end
	if p.my_offers ~= nil then g_MyOffers = p.my_offers; end
	if p.select ~= nil and FindChannel(p.select) ~= nil then   -- a chat you just made: open it
		ClosePanel();
		g_Selected = p.select;
		g_Unread[p.select] = 0;
	end
	if type(p.trade) == "table" and g_Panel ~= nil and g_Panel.kind == "deal"
			and tostring(p.trade.to) == tostring(g_Panel.to) then
		BuildDeal(p.trade);
	end
	local chime = false;
	for _, it in ipairs(p.items or {}) do
		local feed = g_Feeds[it.ch];
		if feed == nil then
			feed = {};
			g_Feeds[it.ch] = feed;
		end
		table.insert(feed, it);
		while #feed > MAX_ITEMS do table.remove(feed, 1); end
		if it.notify and not p.reset and ((not IsOpen()) or g_Selected ~= it.ch) then
			g_Unread[it.ch] = (g_Unread[it.ch] or 0) + 1;
			chime = true;
		end
	end
	if type(p.notice) == "table" and p.notice.text ~= nil then
		local ch = p.notice.ch or g_Selected;
		g_Feeds[ch] = g_Feeds[ch] or {};
		table.insert(g_Feeds[ch], { kind = "error", text = p.notice.text, turn = g_Turn });
	end
	if chime then pcall(function() UI.PlaySound("Play_MP_Chat_Message_Received"); end); end
	RefreshAll();
	CheckGate();
	print("CCD|" .. tostring(g_Rev));
end

-- ---------------------------------------------------------------------------
-- Keys, time
-- ---------------------------------------------------------------------------
local function OnInput(pInputStruct)
	if not IsOpen() then return false; end
	local msg, key = pInputStruct:GetMessageType(), pInputStruct:GetKey();
	if msg == KeyEvents.KeyUp and key == Keys.VK_ESCAPE then
		if g_Panel ~= nil then   -- a form open: Esc closes the form first
			ClosePanel();
			RefreshAll();
		else
			Close();
		end
		return true;
	end
	local typing = Safe(function() return Controls.InputBox:HasFocus(); end, false);
	if typing and msg == KeyEvents.KeyUp then
		if key == Keys.VK_RETURN then
			if g_Commit ~= nil then
				OnSend(g_Commit.text);   -- the box committed on the way down: it was Enter
			else
				g_EnterAt = g_Time;      -- its commit should follow; if it doesn't, the box is read (SettleCommit)
			end
		end
		return true;   -- while you type, Civ's hotkeys stay quiet (as in its ChatPanel.lua)
	end
	if msg == KeyEvents.KeyUp and InForm() then return true; end   -- the same in a form's fields
	return false;
end

local g_LastTick = 0;
local function OnUpdate(dt)
	g_Time = g_Time + (dt or 0);
	SettleCommit();
	if (g_Time - g_LastTick) < 0.5 then return; end
	g_LastTick = g_Time;
	CheckGate();   -- Civ Council gone quiet: Next Turn is yours again
	local redraw = false;
	if g_Armed ~= nil and (g_Time - g_ArmedAt) > ARM_TIME then
		g_Armed = nil;
		redraw = true;
	end
	if g_Flash ~= nil and (g_Time - g_FlashAt) > 3.0 then
		g_Flash = nil;
		redraw = true;
	end
	if IsOpen() then
		UpdateConnection();
		if redraw then RefreshAll(); end
	end
end

-- ---------------------------------------------------------------------------
function ApplyStaticTexts()
	Controls.Title:SetText(T("title"));
	pcall(function() Controls.OpenButton:SetToolTipString(T("open_tip")); end);
	pcall(function() Controls.CloseButton:SetToolTipString(T("close_tip")); end);
	Controls.SendButton:SetText(T("send"));
	Controls.NewGroupButton:SetText(T("new_group"));
	Controls.PanelCancel:SetText(T("cancel"));
	UpdateOpenButton();
end

function Initialize()
	ApplyStaticTexts();
	Controls.OpenButton:RegisterCallback(Mouse.eLClick, Toggle);
	Controls.CloseButton:RegisterCallback(Mouse.eLClick, Close);
	Controls.SendButton:RegisterCallback(Mouse.eLClick, OnSend);
	Controls.NewGroupButton:RegisterCallback(Mouse.eLClick, function() OpenGroup(); end);
	Controls.PanelOK:RegisterCallback(Mouse.eLClick, OnPanelOK);
	Controls.PanelCancel:RegisterCallback(Mouse.eLClick, function() ClosePanel(); RefreshAll(); end);
	Controls.InputBox:RegisterCommitCallback(OnCommit);
	pcall(function() Controls.InputBox:RegisterLostFocusCallback(function() g_LostAt = g_Time; end); end);

	ContextPtr:SetInputHandler(OnInput, true);
	ContextPtr:SetUpdate(OnUpdate);

	-- Contexts from AddUserInterfaces start hidden; the loading screen may hide them again
	ContextPtr:SetHide(false);
	Events.LoadScreenClose.Add(function() ContextPtr:SetHide(false); end);

	ExposedMembers.CivCouncil = { Poll = CC_Poll, Deliver = CC_Deliver, Session = g_Session, Gate = Gate };
	print("CivCouncil: window loaded");
end

Initialize();
