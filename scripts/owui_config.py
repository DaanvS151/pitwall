"""Pitwall: Open WebUI connections + model catalogue as code, applied through the admin API.

Secrets (never printed):
  .secrets/openwebui-api-key.txt   Open WebUI admin API key
  .secrets/openrouter-api-key.txt  OpenRouter key (workspace "pitwall")
The WORKSTATION engine key (Redline, Strata since 2026-12-18) is kept as already stored in Open WebUI.

Usage: python -I scripts/owui_config.py                      # apply
       python -I scripts/owui_config.py --dry-run            # show what would change
       python -I scripts/owui_config.py --export agents.json # only the agents, as a file for Admin > Settings > Models >
                                                             # Import (works on a phone; no keys or network needed).
                                                             # --share <user id> also shares the new entries.
Re-running is safe: connections are matched by URL, models by id.
"""
import base64
import json
import pathlib
import re
import uuid
import sys
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
BASE = "https://pitwall.tailbd2723.ts.net"
DRY = "--dry-run" in sys.argv


def option(name):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else None


EXPORT, SHARE = option("--export"), option("--share")


def secret(name):
    return (ROOT / ".secrets" / name).read_text().strip()


# --------------------------------------------------------------------------- connections
WORKSTATION = "http://workstation.tailbd2723.ts.net:8888/v1"   # Redline: Strata (Unsloth Studio before 2026-12-18)
OPENROUTER = "https://openrouter.ai/api/v1"

OR_MUSE = "meta/muse-ember-1.1"
OR_DEEPSEEK = "deepseek/deepseek-v4.1-flash-1214"
OR_QWEN = "qwen/qwen4-35b-a3b"
OR_NEON = "google/gemini-4-neon"   # Scramble: the break-glass engine (pinned, not ~google/gemini-neon-latest)

CONNECTIONS = [
    {   # WORKSTATION: Strata (deploy/workstation/strata-redline.ps1); Unsloth Studio is installed, not running. Both serve
        # the same model name and keys on :8888. No allowlist: whatever model is offered shows up (model-agnostic).
        "url": WORKSTATION,
        "key": None,  # keep the stored key
        "config": {"enable": True, "connection_type": "local", "provider": "llama.cpp",
                   "model_ids": [], "prefix_id": "", "tags": [{"name": "Local"}]},
    },
    {   # OpenRouter workspace "pitwall": two picker entries. Slipstream (Ember; DeepSeek and Qwen are reached only as
        # OpenRouter-side fallbacks of that entry) and Scramble (Gemini 4 Neon, no fallback). The workspace guardrail
        # "Pitwall approved models" must list a model too, or OpenRouter refuses it.
        "url": OPENROUTER,
        "key": lambda: secret("openrouter-api-key.txt"),
        "config": {"enable": True, "connection_type": "external", "provider": "openrouter",
                   "model_ids": [OR_MUSE, OR_NEON], "prefix_id": "", "tags": [{"name": "Cloud"}]},
    },
]

# Our own filter functions (code reviewed in this repo; installed active, attached per model via filter_ids).
FUNCTIONS = [
    {"id": "slipstream_status", "name": "Slipstream status", "file": "functions/slipstream_status.py",
     "description": "Shows which OpenRouter model answered a Slipstream message, and flags fallbacks."},
    {"id": "workspace_attachments", "name": "Workspace attachments", "file": "functions/workspace_attachments.py",
     "description": "Copies files attached in a chat into the Workspace so the model edits the real file."},
    {"id": "chat_status", "name": "Chat status", "file": "functions/chat_status.py",
     "description": "Tells the model whether image generation is on in this chat (one system line)."},
    {"id": "agent_limits", "name": "Agent limits", "file": "functions/agent_limits.py",
     "description": "Keeps connected tool servers (Shakedown) away from the agents that shouldn't act on anything."},
]

# Model entries to delete if present (superseded).
REMOVE = [OR_DEEPSEEK, OR_QWEN, "pitcrew-redline", "pitcrew-slipstream",  # renamed to Shakedown 2026-12-17
          "shakedown-redline", "shakedown-slipstream", "office-slipstream"]  # now toggles/abilities of the engines


# --------------------------------------------------------------------------- effort controls
def effort_control(levels, default, param, description):
    """levels: list of (option_key, label, value). param: 'reasoning_effort' (WORKSTATION) or 'openrouter'."""
    options = {}
    for key, label, value in levels:
        params = {"reasoning": {"effort": value}} if param == "openrouter" else {"reasoning_effort": value}
        options[key] = {"label": label, "params": params}
    return {"effort": {"display": "slider", "label": "Effort", "description": description,
                       "default": default, "options": options}}


# --------------------------------------------------------------------------- behaviour
# House style system prompt (prompts/house-style.md): the neutral part everyone gets. <<WHO>> and <<RUNTIME>> are who is
# answering and where it runs; <<AGENT>> is the agent's own part (see "agents" below).
def house_style(runtime, who="Pitwall, {{USER_NAME}}'s private assistant", agent=""):
    text = (ROOT / "prompts" / "house-style.md").read_text(encoding="utf-8").strip()
    text = text.replace("<<WHO>>", who).replace("<<RUNTIME>>", runtime)
    return text.replace("<<AGENT>>", agent) if agent else text.replace("<<AGENT>>\n\n", "")


# Built-in tool groups (Open WebUI meta.builtinTools; unlisted groups keep their default = on, except
# visualizations which defaults off). Off (decided with the user 2026-12-17):
#   tools        create_tool: writes Python that runs inside Open WebUI (self-modification, injection risk)
#   models       manage_model: edits workspace models / system prompts (self-modification)
#   users        search_users: only for @mentions on multi-user instances
#   notes        Open WebUI Notes: not used
#   automations  scheduled prompts / Python code actions: no use yet, biggest tool (~1.4k tokens), code risk
#   knowledge    knowledge-base tools: no knowledge bases yet (turn on per agent later)
#   todos        visible checklists: noise in general chat (on for research only)
#   calendar     Open WebUI's own calendar: not used
#   code_interpreter  the in-browser Python (Pyodide): the Workspace machine does this properly
#   canvas, artifacts  Open WebUI canvases and saved pages: not used; manage_canvas and manage_artifact are the two
#                largest tool descriptions (~1.3k tokens each) and crowded generate_image out of Redline's view
#                (2026-12-18). Files and graphics are made in the Workspace instead.
#   subagents    one agent starting another: it hands the whole request to the other engine, so a chat at home could end
#                up in the cloud unannounced (2026-12-22)
#   channels, tasks, notifications, video_generation   not used
# What is left (time, ask_user, files, past chats, memory, skills, web search, image generation) is set per agent below.
NEVER = ("tools", "models", "users", "notes", "automations", "code_interpreter", "canvas", "artifacts", "knowledge",
         "calendar", "subagents", "channels", "tasks", "notifications", "video_generation")

# New-chat screen: greeting + message box only. "activity" is a built-in widget that Open WebUI always
# re-adds unless listed with hidden=true. Applied to this user (see apply_interface for other users).
HOME_WIDGETS = [{"id": "greeting"}, {"id": "composer"}, {"id": "activity", "hidden": True}]

# Global system-model (task) settings.
# Title and tags prompts: Open WebUI 0.14.1's defaults, with each message trimmed (start + end kept). Without the
# trim a pasted 20K-token document is sent whole to the chat's model twice more (title, tags): on Redline that is two
# 20-30 s reads that hold up the next message; with it they are short requests (2026-12-18).
TITLE_PROMPT = '### Task:\nGenerate a concise title summarizing the chat history.\n### Guidelines:\n- The title should clearly represent the main theme or subject of the conversation.\n- Keep it short: 2-4 words is best.\n- Do not use emojis, quotation marks, or special formatting.\n- Write the title in the chat\'s primary language; default to English if multilingual.\n- Prioritize accuracy over creativity.\n- Your entire response must consist solely of the JSON object, without any introductory or concluding text.\n- The output must be a single, raw JSON object, without any markdown code fences or other encapsulating text.\n- Ensure no conversational text, affirmations, or explanations precede or follow the raw JSON output, as this will cause direct parsing failure.\n### Output:\nJSON format: { "title": "your concise title here" }\n### Examples:\n- { "title": "Stock Trends" },\n- { "title": "Chocolate Chip Cookies" },\n- { "title": "Music Streaming" },\n- { "title": "Remote Work" }\n### Chat History:\n<chat_history>\n{{MESSAGES:END:2|middletruncate:3000}}\n</chat_history>'
TAGS_PROMPT = '### Task:\nGenerate 1-3 broad tags categorizing the main themes of the chat history, along with 1-3 more specific subtopic tags.\n\n### Guidelines:\n- Start with high-level domains (e.g. Science, Technology, Philosophy, Arts, Politics, Business, Health, Sports, Entertainment, Education)\n- Consider including relevant subfields/subdomains if they are strongly represented throughout the conversation\n- If content is too short (less than 3 messages) or too diverse, use only ["General"]\n- Use the chat\'s primary language; default to English if multilingual\n- Prioritize accuracy over specificity\n\n### Output:\nJSON format: { "tags": ["tag1", "tag2", "tag3"] }\n\n### Chat History:\n<chat_history>\n{{MESSAGES:END:6|middletruncate:1500}}\n</chat_history>'
SYSTEM_MODEL_SETTINGS = {"ENABLE_FOLLOW_UP_GENERATION": False,  # no suggestion chips under replies
                         "TITLE_GENERATION_PROMPT_TEMPLATE": TITLE_PROMPT,
                         "TAGS_GENERATION_PROMPT_TEMPLATE": TAGS_PROMPT}

# Web search (Admin > Settings > Web Search). Exa for both search and page reading (fetch_url).
# Exa free tier: $10/month credit. Key: .secrets/exa-api-key.txt (skipped if empty).
# Since 2026-12-17 both go through the search router on pitwall (deploy/pitwall/search-router): Exa's free
# credit first (up to $9.90 a month), then Keenable (100k free requests a month). Snippet/page sizes live in the
# router (2,000 / 15,000 chars, as before). Router token: .secrets/search-router-token.txt.
SEARCH_ROUTER = "http://search-router:8091"
WEB_SEARCH = {
    "ENABLE_WEB_SEARCH": True,
    "WEB_SEARCH_ENGINE": "external",
    "EXTERNAL_WEB_SEARCH_URL": SEARCH_ROUTER + "/search",
    "WEB_SEARCH_RESULT_COUNT": 5,
    "EXA_MAX_CONTENT_LENGTH": 2000,        # only used if the engine is switched back to "exa"
    "WEB_LOADER_ENGINE": "external",       # fetch_url via the router (Exa contents, then Keenable fetch)
    "EXTERNAL_WEB_LOADER_URL": SEARCH_ROUTER + "/fetch",
    "WEB_FETCH_MAX_CONTENT_LENGTH": 15000,  # chars per fetched page: keeps Redline's context sane
}

# --------------------------------------------------------------------------- branding
# Built by deploy/pitwall/branding/build-assets.sh (copy kept in deploy/pitwall/branding/build/).
BRAND = ROOT / "deploy" / "pitwall" / "branding" / "build"
WATERMARK_FILE = "pitwall-chat-watermark.png"   # uploaded once as an Open WebUI file; model backgrounds point at it


def avatar(name):
    return "data:image/png;base64," + base64.b64encode((BRAND / "models" / f"avatar-{name}.png").read_bytes()).decode()


LOCAL = "ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF"

REDLINE_CONTROLS = effort_control(
    [("off", "Off", "none"), ("low", "Low", "low"), ("high", "High", "high"), ("xhigh", "X-High", "xhigh")],
    "high", "reasoning_effort", "How long Qwen4 thinks before answering (its chat template's levels).")
SLIPSTREAM_CONTROLS = effort_control(
    [("minimal", "Minimal", "minimal"), ("low", "Low", "low"), ("medium", "Medium", "medium"),
     ("high", "High", "high"), ("xhigh", "X-High", "xhigh"), ("max", "Max", "max")],
    "high", "openrouter",
    "Reasoning effort. Ember always reasons; OpenRouter adapts the level if a fallback model answers.")
SCRAMBLE_CONTROLS = effort_control(
    [("low", "Low", "low"), ("medium", "Medium", "medium"), ("high", "High", "high"), ("xhigh", "X-High", "xhigh"),
     ("max", "Max", "max")],
    "medium", "openrouter",   # default Medium (user, 2026-12-19); Redline and Slipstream stay High
    "Reasoning effort. Higher levels think longer, and thinking is billed as output ($15 per million tokens).")
REDLINE_RUNTIME = "You run as a local model on a private workstation, not in the cloud."
SLIPSTREAM_RUNTIME = "You run as a cloud model served through OpenRouter."
SCRAMBLE_RUNTIME = SLIPSTREAM_RUNTIME

# Context compaction (Open WebUI 0.14.1, Admin > Settings > Chats): before a message is sent, and between tool steps,
# Open WebUI sizes the chat from the last reply's reported token usage plus an estimate of what came after; above the
# threshold it folds the oldest ~60% of messages into a summary (kept on the chat, shown as a summary block). The
# summary is written by the chat's own model (COMPACTION_MODEL "" = the chat's model), so a Redline chat is summarised
# on the workstation and never leaves home. Thresholds per engine (model param compact_token_threshold, capped by
# TOKEN_CAP): Redline 140K of its 196,608-token window (leaves ~56K for the reply, its thinking and a tool result);
# Slipstream 950K of Ember's 1,048,576 (user: "ember should compact close to 1 million": no long-context price, and
# repeated context costs $0.002/M from the provider's cache); ~98K left for the next turn. Decided 2026-12-18.
REDLINE_COMPACT_AT = 140_000
SLIPSTREAM_COMPACT_AT = 950_000
# Scramble (Gemini 4 Neon, $3/M input, $0.15/M cached, $15/M output) compacts at 200K: a request that misses the cache
# costs up to $0.60 there, against $2.85 at 950K, more than the whole $2.50 weekly budget it shares with Slipstream.
SCRAMBLE_COMPACT_AT = 200_000
# The summary prompt is Open WebUI's default text with each message trimmed (start + end kept): removed messages to
# 24,000 characters (~6K tokens), the messages that stay in the chat to 1,500 (they are only context). With filters on
# a model (ours have them) Open WebUI writes the summary from this text prompt, read from scratch: untrimmed, a 140K
# Redline chat took 204 s for that turn (2026-12-18 test).
COMPACTION_PROMPT = '### Task:\nSummarize the conversation history that will be compacted out of the active chat context.\n\n### Instructions:\n- Preserve key decisions, user preferences, and constraints.\n- Preserve files, artifacts, tool results, and code changes that matter going forward.\n- Preserve the current task state, unresolved questions, and next steps.\n- Be factual and specific. Do not invent details.\n- Keep the summary concise, but complete enough for the assistant to continue without the removed messages.\n\n### Previous Summary:\n{{PREVIOUS_SUMMARY}}\n\n### Messages Being Compacted:\n{{COMPACTED_MESSAGES|middletruncate:24000}}\n\n### Recent Messages Kept In Context:\n{{RECENT_MESSAGES|middletruncate:1500}}'
COMPACTION = {"ENABLE_CONTEXT_COMPACTION": True, "CONTEXT_COMPACTION_MODEL": "",
              "CONTEXT_COMPACTION_PROMPT_TEMPLATE": COMPACTION_PROMPT,
              "CONTEXT_COMPACTION_TOKEN_THRESHOLD": REDLINE_COMPACT_AT,   # any other model: as Redline
              "CONTEXT_COMPACTION_TOKEN_CAP": SLIPSTREAM_COMPACT_AT,
              "CONTEXT_COMPACTION_RETENTION_PERCENTAGE": 40}

# Shakedown (MEDIASERVER) is a tool switched on per chat from the composer's + menu, off by default. Its instructions come
# from the MCP server itself (shakedown/shakedown/instructions.md), so Open WebUI adds them only to chats where it is on.
# The agents that only look things up or draw never get it (functions/agent_limits.py).
REMOVE_TOOL_SERVERS = ["pitcrew"]  # renamed to Shakedown 2026-12-17
TOOL_SERVERS = [
    {
        "url": "https://mediaserver.tailbd2723.ts.net:8765/mcp",
        "path": "",
        "type": "mcp",
        "auth_type": "bearer",
        "key": lambda: secret("shakedown-token.txt"),
        # Open WebUI fills in the chatting user's id per request; Shakedown gives owner ids (owner-ids.txt on
        # MEDIASERVER) its owner app with delete_media_file, everyone else the shared app without it (2026-12-19).
        "headers": {"X-Shakedown-User": "{{USER_ID}}"},
        "config": {"enable": True},
        "users": ["Isanne"],   # admins + these users can switch it on (access grants are built at apply time)
        "info": {"id": "shakedown", "name": "Shakedown",
                 "description": "Media server: who's watching, why a download is stuck, subtitles, Plex. "
                                "Actions ask you to approve first."},
    },
]

# Open Terminal on pitwall (deploy/pitwall compose service "open-terminal", image + fonts + config in
# deploy/pitwall/open-terminal/): Admin > Settings > Integrations > Machines. Open WebUI proxies it server-side.
# Multi-user mode: each person gets a private home folder (trusted users only). Admins always have access;
# "users" get use (read) access. Key: .secrets/open-terminal-key.txt (same as /srv/pitwall/secrets/).
MACHINES = [
    {"id": "workspace", "name": "Workspace", "url": "http://open-terminal:8000",
     "key": lambda: secret("open-terminal-key.txt"), "users": ["Isanne"]},
]

# Image generation and editing (Admin > Settings > Images): Open WebUI's built-in engine, "openai" connection,
# pointed at the image router on pitwall (deploy/pitwall/image-router), which calls OpenRouter's Images API.
# Muse Image 2, $0.01 an image; the pitwall workspace's weekly budget applies. Both users.
IMAGES = {
    "connection": {"id": "pitwall-images", "name": "Muse Image 2 (OpenRouter)", "type": "openai",
                   "url": "http://image-router:8092", "key": lambda: secret("image-router-token.txt"),
                   "config": {"model_ids": ["meta/muse-image-2"], "size": "1024x1024"}, "users": ["Isanne"]},
    "settings": {"ENABLE_IMAGE_GENERATION": True, "ENABLE_IMAGE_EDIT": True, "ENABLE_IMAGE_PROMPT_GENERATION": True,
                 "IMAGE_GENERATION_DEFAULT_MODEL": "pitwall-images:meta/muse-image-2",
                 "IMAGE_EDIT_DEFAULT_MODEL": "pitwall-images:meta/muse-image-2"},
}

# --------------------------------------------------------------------------- agents
# Every entry in the picker is an agent: someone, on an engine, with the tools that job needs (owner's to-do, 19 to
# 21 December 2026). How each one talks is in prompts/agents/<role>.md; everything else about them is here.
# The prompt, from general to personal: house style, the character, its tools and who takes over (desk() below); Open WebUI
# adds the person's own notes at the end.
#
# What shaped this (tested on Open WebUI 0.14.3):
# - The everyday agent lives on the engines' own entries. Those leave the picker when their engine is off, which is what
#   makes "Redline when it's on, otherwise Slipstream" work. An entry built on top of an engine stays listed and then
#   fails with "Model not found".
# - The builder at home lives on the second name Strata lists for the same engine, for the same reason.
# - An entry built on top of an engine inherits nothing from it: effort, fallbacks, compaction, filters and tools are
#   written out for each.
# - capabilities and builtinTools are limits. machineId, toolIds and defaultFeatureIds only preset the page.
STRATA_ID = "qwen4-35b-a3b-gsq-rco-iq3_xxs"   # Strata's own name for Redline

ENGINES = {
    "home": {"id": LOCAL, "label": "Redline", "runtime": REDLINE_RUNTIME, "controls": REDLINE_CONTROLS,
             "params": {"compact_token_threshold": REDLINE_COMPACT_AT}},
    "cloud": {"id": OR_MUSE, "label": "Slipstream", "runtime": SLIPSTREAM_RUNTIME, "controls": SLIPSTREAM_CONTROLS,
              "params": {"compact_token_threshold": SLIPSTREAM_COMPACT_AT},
              "custom_params": {"models": [OR_DEEPSEEK, OR_QWEN]},   # fallback order after Ember
              "filter_ids": ["slipstream_status"]},
    # Break glass (user, 2026-12-19): the smartest engine and the most expensive; no fallback, so a failure shows.
    "scramble": {"id": OR_NEON, "label": "Scramble", "runtime": SCRAMBLE_RUNTIME, "controls": SCRAMBLE_CONTROLS,
                 "params": {"compact_token_threshold": SCRAMBLE_COMPACT_AT}},
}

# has: of what an agent may have at all, what this one gets. can: the same in words, for its prompt.
# takes: how the others describe it when a chat needs it.
AGENTS = {
    "everyday": {
        "name": "Rally", "about": "Start here. Good for nearly everything.",
        "has": ("web", "images", "memory", "chats", "files", "ask", "shakedown"),
        "can": "You can search the web, read what's attached, look back at earlier chats, remember things and make a quick "
               "picture. You can't make or change files.",
        "takes": "everything else, day to day",
        "passes_to": ("build", "research", "images", "judgement")},
    "research": {
        "name": "Dyno", "about": "When it has to be right. Shows who said so.",
        "has": ("web", "chats", "files", "ask", "todos"),
        "can": "You can search the web, read whole pages and whatever is attached, and look back at earlier chats. Anything "
               "factual you look up before you answer, also when you think you know. You can't make files or pictures.",
        "takes": "questions that have to be checked properly, with sources",
        "passes_to": ("build", "judgement", "everyday")},
    "build": {
        "name": "Fettle", "about": "Makes and mends documents, sheets and files.",
        "has": ("workspace", "web", "images", "memory", "chats", "files", "ask", "skills", "shakedown"),
        "can": "You have a workspace with files, a terminal and office programs. You can also search the web, and make "
               "pictures for what you're building.",
        "takes": "making and changing files (documents, spreadsheets, presentations, scripts)",
        "passes_to": ("research", "images", "judgement")},
    "images": {
        "name": "Drift", "about": "Makes new pictures and changes old ones.",
        "has": ("images",),
        "can": "You make pictures and change them. You have no web search and no files.",
        "takes": "pictures worth taking some time over",
        "passes_to": ("everyday", "build")},
    "judgement": {
        "name": "Clutch", "about": "Big decisions and hard problems. Costs more.",
        "has": ("workspace", "web", "memory", "chats", "files", "ask", "skills", "shakedown"),
        "can": "You can search the web, and you have a workspace for files and calculations. You can't make pictures.",
        "takes": "the hardest problems; it costs the most, so suggest it rarely",
        "passes_to": ("build", "everyday")},
    "quick": {
        "name": "Blip", "about": "Short answers, straight away.",
        "has": ("web", "ask"),
        "can": "You can search the web. You can't make files or pictures.",
        "takes": "",
        "passes_to": ("everyday", "research", "build")},
}


# Prompts (Workspace > Prompts; type "/" in chat). Brand kits are the user's own design systems, kept in each
# user's Workspace home (officekit brand ..., guidance in deploy/pitwall/open-terminal/config.toml). /brand-kit is
# the UI entry point: a form for name, colours, fonts, look and rules, sent with whatever files the user attaches.
# They need the Workspace, and new chats open on an agent without it: that one must not guess that there are no kits.
BUILDER = AGENTS["build"]["name"]
NEEDS_WORKSPACE = ("This needs your Workspace. If you don't have one, don't guess whether I have kits: say in one sentence that "
                   f"I should switch to {BUILDER} and send this again.\n\n")
PROMPTS = [
    {"command": "brand-kit", "name": f"Brand kit: create or update (with {BUILDER})", "users": ["Isanne"], "content": NEEDS_WORKSPACE + (
        'Create or update my brand kit "{{Brand name | text:placeholder="e.g. Office, or Isanne\'s practice":required}}".\n\n'
        'Colours: {{Colours | textarea:placeholder="In words or hex, e.g. deep navy as the main colour, warm gold accents, '
        'soft grey backgrounds. Leave empty to take them from my template or logo."}}\n'
        'Fonts: {{Fonts | text:placeholder="e.g. Montserrat for headings, Lato for text. Leave empty to use the template\'s."}}\n'
        'Look and feel: {{Look and feel | textarea:placeholder="e.g. clean and modern, lots of white space, friendly but '
        'professional"}}\n'
        'Rules: {{Rules | textarea:placeholder="Anything to always or never do, e.g. logo top right, never use red"}}\n\n'
        "I've attached any templates (PowerPoint or Word), logos, fonts or brand guidelines to this message. Use them "
        "first, then apply what I described above. Show me the brand sheet when it's ready.")},
    {"command": "brands", "name": f"My brand kits (with {BUILDER})", "users": ["Isanne"], "content": NEEDS_WORKSPACE + (
        "List my brand kits and show each one's brand sheet in the chat. If I have none yet, tell me in two sentences "
        "how to make one with /brand-kit.")},
]


def desk(role, engine):
    """The part of the prompt about tools and colleagues."""
    me = AGENTS[role]
    lines = [f"You're called {me['name']}. It's only a name: don't explain it, and no car or racing talk because of it.",
             me["can"], "",
             "Someone else can take over: {{USER_NAME}} taps your name in the message box, picks them, and they can read the "
             "whole chat."]
    lines += [f"- {AGENTS[r]['name']}: {AGENTS[r]['takes']}." for r in me["passes_to"]]
    if engine == "home":
        home = "" if role == "build" else f" ({AGENTS['build']['name']} has a version at home too)"
        lines.append("You run at home and this chat stays there, except what goes into a web search or a picture request: those "
                     f"go to outside services. The others run in the cloud{home} and would get the whole conversation, so say "
                     "that when you suggest one.")
    if role == "judgement":
        lines.append("Every message here costs a good deal more than anywhere else. Once the hard part is done, say who can "
                     "finish it.")
    can_be_off = [name for tool, name in (("web", "web search"), ("workspace", "the workspace")) if tool in me["has"]]
    if can_be_off:
        lines.append(f"When something needs {' or '.join(can_be_off)} and it isn't among your functions, it's switched off in "
                     "this chat: say so, and don't answer as if you'd used it.")
    lines.append("When a job needs someone else, do the part you can first, then say in one sentence who to pick. Don't pass "
                 "on what you can do yourself.")
    return "\n".join(lines)


def agent_prompt(role, engine):
    has, name = AGENTS[role]["has"], AGENTS[role]["name"]
    character = (ROOT / "prompts" / "agents" / f"{role}.md").read_text(encoding="utf-8").strip()
    text = house_style(ENGINES[engine]["runtime"], who=f"{name}, one of the assistants on Pitwall, {{{{USER_NAME}}}}'s private AI",
                       agent=f"## How you work\n{character}\n\n## What you have here\n{desk(role, engine)}")
    if "images" not in has:      # the house style's line about making pictures
        text = re.sub(r"(?m)^- Images: .*\n", "", text)
    elif "web" not in has:
        text = re.sub(r"(?m)^(- Images: .*?) Search the web for a photo .*$", r"\1", text)
    if role == "images":         # it has no clock either
        text = re.sub(r" When the time of day matters, get it from `get_current_timestamp`.*$", "", text)
    return text


def agent(role, engine, id=None, effort=None):
    """One picker entry. id: none = on the engine's own entry; "pitwall-..." = an extra entry on top of the engine."""
    a, e = AGENTS[role], ENGINES[engine]
    has = a["has"]
    on = {"web_search": "web" in has, "image_generation": "images" in has, "memory": "memory" in has}
    controls = e["controls"] if not effort else {"effort": {**e["controls"]["effort"], "default": effort}}
    return {
        "role": role, "id": id or e["id"], "base": e["id"] if (id or "").startswith("pitwall-") else None,
        "name": f"{a['name']} \u00b7 {e['label']}", "description": a["about"], "system": agent_prompt(role, engine),
        "avatar": f"{role}-home" if engine == "home" else role,
        "controls": controls, "params": e["params"], "custom_params": e.get("custom_params"),
        "capabilities": {**on, "terminal": "workspace" in has, "code_interpreter": False, "video_generation": False},
        "builtin_tools": {**dict.fromkeys(NEVER, False), **on, "time": role != "images", "chats": "chats" in has,
                          "files": "files" in has, "user_input": "ask" in has, "skills": "skills" in has,
                          "todos": "todos" in has},
        "features": [f for f in ("web_search", "image_generation") if on[f]],   # switched on in a new chat
        "machine_id": "workspace" if "workspace" in has else None,
        "filter_ids": [*e.get("filter_ids", ()), *(["workspace_attachments"] if "workspace" in has else []),
                       *(["chat_status"] if on["image_generation"] else []),
                       *(["agent_limits"] if "shakedown" not in has else [])],
    }


# In picker order. Redline's two are listed only while WORKSTATION answers.
MODELS = [
    agent("everyday", "home"),
    agent("everyday", "cloud"),
    agent("build", "home", id=STRATA_ID),
    agent("build", "cloud", id="pitwall-build"),
    agent("research", "cloud", id="pitwall-research"),
    agent("images", "cloud", id="pitwall-images", effort="medium"),
    agent("quick", "cloud", id="pitwall-quick", effort="minimal"),
    agent("judgement", "scramble"),
    # Other names an engine lists for the same model (Unsloth Studio is installed on WORKSTATION, not running).
    {"id": LOCAL + ":IQ3_XXS", "name": "Qwen4 35B (duplicate of Redline)", "hidden": True, "active": False},
    {"id": LOCAL + ":ngram/Qwen4-35B-A3B-ngram-BF16", "name": "Qwen4 n-gram table (not a model)",
     "hidden": True, "active": False},
]

# Who besides the admin may use which entry (Open WebUI access grants; no grant = admin only). An agent on top of an engine
# needs the grant on the engine as well. Isanne (second user, 2026-12-17): everyone, Scramble included since 2026-12-19
# (user: "Add scramble access for isanne"); it shares the $2.50 weekly OpenRouter budget with Slipstream.
MODEL_ACCESS = {m["id"]: ["Isanne"] for m in MODELS if m.get("role")}

# New chats (user, 2026-12-19: "default new chat model to redline when available and slipstream when not. Never default
# to scramble. Same defaults for me"). Open WebUI 0.14 picks, in order: a personal default (Settings; it wins, so
# nobody has one), then this default if it is in the loaded model list, else the first visible model in MODEL_ORDER.
# So the first two are the everyday agent, at home and in the cloud, and Scramble is last.
DEFAULT_MODEL = LOCAL
MODEL_ORDER = [m["id"] for m in MODELS if m.get("role")]


# --------------------------------------------------------------------------- API plumbing
KEY = "" if EXPORT else secret("openwebui-api-key.txt")


def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")[:400]


def upload_file(path, filename):
    boundary = uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
            f"Content-Type: image/png\r\n\r\n").encode() + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(BASE + "/api/v1/files/?process=false", method="POST", data=body,
                                 headers={"Authorization": f"Bearer {KEY}",
                                          "Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())["id"]


def watermark_url():
    """Upload the chat watermark once (matched by filename) and return its file URL for model backgrounds."""
    # Reuse what the models already point at: the file list is paged (50) and fills up with chat images.
    status, cur = call("GET", "/api/v1/models/model?id=" + urllib.parse.quote(OR_MUSE, safe=""))
    url = ((cur or {}).get("meta") or {}).get("background_image_url") if status == 200 and isinstance(cur, dict) else None
    if url and url.startswith("/api/v1/files/") and call("GET", url.rsplit("/content", 1)[0])[0] == 200:
        return url
    status, files = call("GET", "/api/v1/files/")
    items = files if isinstance(files, list) else (files or {}).get("items", []) if status == 200 else []
    match = [f for f in items if (f.get("filename") or f.get("meta", {}).get("name")) == WATERMARK_FILE]
    if match:
        file_id = match[0]["id"]
    elif DRY:
        print("would upload", WATERMARK_FILE)
        return None
    else:
        file_id = upload_file(BRAND / "chat-watermark.png", WATERMARK_FILE)
        print("uploaded", WATERMARK_FILE, "->", file_id)
    return f"/api/v1/files/{file_id}/content"


def apply_connections():
    status, cur = call("GET", "/openai/config")
    assert status == 200, cur
    urls, keys = list(cur["OPENAI_API_BASE_URLS"]), list(cur["OPENAI_API_KEYS"])
    new_urls, new_keys, new_cfgs = [], [], {}
    for i, c in enumerate(CONNECTIONS):
        old_key = keys[urls.index(c["url"])] if c["url"] in urls else ""
        key = c["key"]() if callable(c["key"]) else old_key
        if not key:
            sys.exit(f"no key available for {c['url']}")
        new_urls.append(c["url"])
        new_keys.append(key)
        new_cfgs[str(i)] = c["config"]
        print(f"connection {i}: {c['url']}  ({'kept' if key == old_key else 'new'} key, "
              f"{len(c['config']['model_ids']) or 'all'} models, {c['config']['connection_type']})")
    if not DRY:
        status, res = call("POST", "/openai/config/update", {"ENABLE_OPENAI_API": True, "OPENAI_API_BASE_URLS": new_urls,
                                                               "OPENAI_API_KEYS": new_keys, "OPENAI_API_CONFIGS": new_cfgs})
        print("  update:", status if status == 200 else f"{status} {res}")


def apply_functions():
    for f in FUNCTIONS:
        form = {"id": f["id"], "name": f["name"], "content": (ROOT / f["file"]).read_text(encoding="utf-8"),
                "meta": {"description": f["description"], "manifest": {}}}
        status, existing = call("GET", f"/api/v1/functions/id/{f['id']}")
        exists = status == 200 and existing
        if DRY:
            print(f"would {'update' if exists else 'create'} function {f['id']}")
            continue
        path = f"/api/v1/functions/id/{f['id']}/update" if exists else "/api/v1/functions/create"
        status, res = call("POST", path, form)
        print(f"function {f['id']}: {'update' if exists else 'create'} {status}" + ("" if status == 200 else f" -> {res}"))
        status, cur = call("GET", f"/api/v1/functions/id/{f['id']}")
        if status == 200 and cur and not cur.get("is_active"):
            status, _ = call("POST", f"/api/v1/functions/id/{f['id']}/toggle")
            print(f"  activated: {status}")


def apply_removals():
    for model_id in REMOVE:
        q = urllib.parse.quote(model_id, safe="")
        status, existing = call("GET", "/api/v1/models/model?id=" + q)
        if not (status == 200 and existing):
            continue
        if DRY:
            print(f"would delete model entry {model_id}")
            continue
        status, res = call("POST", "/api/v1/models/model/delete", {"id": model_id})
        print(f"delete  {status}  {model_id}" + ("" if status == 200 else f"  -> {res}"))


def unchanged(existing, form):
    """True when every field we manage already has the wanted value (avoids no-op versions)."""
    if existing.get("name") != form["name"] or bool(existing.get("is_active")) != form["is_active"] \
            or (existing.get("base_model_id") or None) != form["base_model_id"]:
        return False
    for section in ("meta", "params"):
        have = existing.get(section) or {}
        if any(have.get(k) != v for k, v in form[section].items()):
            return False
    return True


def model_form(m):
    """One entry as Open WebUI stores it. Every setting we manage is written out, also when empty, so taking something
    away from an agent here takes it away there."""
    params = {**(m.get("params") or {})}
    for key, name in (("controls", "model_controls"), ("custom_params", "custom_params"), ("system", "system")):
        if m.get(key):
            params[name] = m[key]
    meta = {"description": m.get("description"), "hidden": m.get("hidden", False)}
    if m.get("role"):
        meta |= {"capabilities": m["capabilities"], "builtinTools": m["builtin_tools"], "defaultFeatureIds": m["features"],
                 "machineId": m["machine_id"], "filterIds": m["filter_ids"], "toolIds": [],
                 "suggestion_prompts": [],   # none on the new-chat screen (user, 2026-12-18), else Open WebUI's defaults
                 "profile_image_url": avatar(m["avatar"])}
    return {"id": m["id"], "base_model_id": m.get("base"), "name": m["name"], "meta": meta, "params": params,
            "is_active": m.get("active", True)}


def apply_models():
    background = None
    for m in MODELS:
        form = model_form(m)
        status, existing = call("GET", "/api/v1/models/model?id=" + urllib.parse.quote(m["id"], safe=""))
        existing = existing if status == 200 and existing else None
        if m.get("role") and not ((existing or {}).get("meta") or {}).get("background_image_url"):
            background = background or watermark_url()
            if background:
                form["meta"]["background_image_url"] = background
        if existing and unchanged(existing, form):
            print(f"same    {ascii(m['name'])}")
            continue
        if existing:   # an update replaces everything: keep what isn't ours (the background, a voice, ...)
            form["meta"] = {**(existing.get("meta") or {}), **form["meta"]}
        path = "/api/v1/models/model/update" if existing else "/api/v1/models/create"
        if DRY:
            print(f"would {path.rsplit('/', 1)[-1]}: {ascii(m['name'])}")
            continue
        status, res = call("POST", path, form)
        print(f"{path.rsplit('/', 1)[-1]:7} {status}  {ascii(m['name'])}" + ("" if status == 200 else f"  -> {res}"))


def export_agents(path):
    """The agents as an import file. Importing adds and changes entries, never deletes any; entries that exist keep their
    owner, access and background."""
    watermark = "data:image/png;base64," + base64.b64encode((BRAND / "chat-watermark.png").read_bytes()).decode()
    rows = []
    for m in MODELS:
        if not m.get("role"):
            continue
        row = model_form(m)
        if m["id"] not in (LOCAL, OR_MUSE, OR_NEON):   # new to Open WebUI: brings its own background and access
            row["background_image_data"] = watermark
            row["access_grants"] = [{"principal_type": "user", "principal_id": SHARE, "permission": "read"}] if SHARE else []
        rows.append(row)
    pathlib.Path(path).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{path}: {len(rows)} agents" + ("" if SHARE else " (new ones not shared: no --share)"))


def users():
    status, res = call("GET", "/api/v1/users/")
    return (res.get("users", res) if isinstance(res, dict) else res) or []


def apply_tool_servers():
    """MCP tool servers (Admin > Settings > External Tools). Matched by info.id; others are left alone."""
    status, cur = call("GET", "/api/v1/configs/tool_servers")
    assert status == 200, cur
    conns = list(cur.get("TOOL_SERVER_CONNECTIONS") or [])
    retired = [c for c in conns if (c.get("info") or {}).get("id") in REMOVE_TOOL_SERVERS]
    for c in retired:
        print(f"tool server {(c.get('info') or {}).get('id')}: remove (retired)")
    conns = [c for c in conns if c not in retired]
    for want in TOOL_SERVERS:
        conn = {k: v for k, v in want.items() if k != "users"}
        conn["key"] = want["key"]() if callable(want["key"]) else want["key"]
        if want.get("users") is not None:   # admins + named users; none listed = admins only
            ids = [u["id"] for u in USERS if u.get("role") == "admin" or u.get("name") in want["users"]]
            conn["config"] = {**conn["config"], "access_grants": [
                {"principal_type": "user", "principal_id": i, "permission": "read"} for i in ids]}
        idx = next((i for i, c in enumerate(conns) if (c.get("info") or {}).get("id") == want["info"]["id"]), None)
        same = idx is not None and all(conns[idx].get(k) == v for k, v in conn.items())
        print(f"tool server {want['info']['id']}: {'same' if same else ('update' if idx is not None else 'add')}")
        if same:
            continue
        if idx is None:
            conns.append(conn)
        else:
            conns[idx] = {**conns[idx], **conn}
        if not DRY:
            status, res = call("POST", "/api/v1/configs/tool_servers/verify", conn)
            print("  verify:", status if status == 200 else f"{status} {res}")
    if not DRY:
        status, res = call("POST", "/api/v1/configs/tool_servers", {"TOOL_SERVER_CONNECTIONS": conns})
        print("  save:", status if status == 200 else f"{status} {res}")


def apply_machines():
    """Open Terminal machines (Admin > Settings > Integrations > Machines). Matched by id; others are left alone."""
    status, cur = call("GET", "/api/v1/configs/machines")
    assert status == 200, cur
    conns = list(cur.get("MACHINE_CONNECTIONS") or [])
    status, res = call("GET", "/api/v1/users/")
    users = (res.get("users", res) if isinstance(res, dict) else res) or []
    changed = False
    for want in MACHINES:
        ids = [u["id"] for u in users if u.get("role") == "admin" or u.get("name") in want["users"]]
        grants = [{"principal_type": "user", "principal_id": i, "permission": "read"} for i in ids]
        conn = {"id": want["id"], "name": want["name"], "enabled": True, "url": want["url"], "path": "/openapi.json",
                "key": want["key"](), "auth_type": "bearer", "config": {"access_grants": grants}}
        idx = next((i for i, c in enumerate(conns) if c.get("id") == want["id"]), None)
        same = idx is not None and all(conns[idx].get(k) == v for k, v in conn.items())
        print(f"machine {want['id']}: {'same' if same else ('update' if idx is not None else 'add')}")
        if same:
            continue
        changed = True
        if idx is None:
            conns.append(conn)
        else:
            conns[idx] = {**conns[idx], **conn}
        if not DRY:
            status, res = call("POST", "/api/v1/configs/machines/verify", conn)
            print("  verify:", status if status == 200 else f"{status} {res}", res if status == 200 else "")
    if changed and not DRY:
        status, res = call("POST", "/api/v1/configs/machines", {"MACHINE_CONNECTIONS": conns})
        print("  save:", status if status == 200 else f"{status} {res}")


def apply_images():
    """Image engine connection + defaults (one connection, matched by id; others are left alone)."""
    status, cur = call("GET", "/api/v1/images/config")
    assert status == 200, cur
    want = IMAGES["connection"]
    ids = [u["id"] for u in USERS if u.get("role") == "admin" or u.get("name") in want["users"]]
    conn = {k: v for k, v in want.items() if k != "users"}
    conn["key"] = want["key"]()
    conn["config"] = {**want["config"], "access_grants": [
        {"principal_type": "user", "principal_id": i, "permission": "read"} for i in ids]}
    conns = [c for c in (cur.get("IMAGE_CONNECTIONS") or []) if c.get("id") != conn["id"]] + [conn]
    form = {**{k: cur.get(k) for k in ("ENABLE_IMAGE_GENERATION", "ENABLE_IMAGE_PROMPT_GENERATION", "ENABLE_IMAGE_EDIT",
                                       "IMAGE_GENERATION_DEFAULT_MODEL", "IMAGE_EDIT_DEFAULT_MODEL")},
            **IMAGES["settings"], "IMAGE_CONNECTIONS": conns}
    old = next((c for c in cur.get("IMAGE_CONNECTIONS") or [] if c.get("id") == conn["id"]), None)
    same = old and old.get("url") == conn["url"] and all(cur.get(k) == v for k, v in IMAGES["settings"].items())
    print(f"images: {'same' if same else 'update'}")
    if same or DRY:
        return
    status, res = call("POST", "/api/v1/images/config/update", form)
    print("  ", status if status == 200 else f"{status} {res}")


def apply_prompts():
    """Slash-command prompts (Workspace > Prompts), matched by command; shared with admins + the named users."""
    status, cur = call("GET", "/api/v1/prompts/")
    have = {p["command"].lstrip("/"): p for p in (cur or [])} if status == 200 and isinstance(cur, list) else {}
    for want in PROMPTS:
        ids = [u["id"] for u in USERS if u.get("role") == "admin" or u.get("name") in want["users"]]
        grants = [{"principal_type": "user", "principal_id": i, "permission": "read"} for i in ids]
        form = {"command": want["command"], "name": want["name"], "content": want["content"], "access_grants": grants}
        old = have.get(want["command"])
        same = old and old.get("content") == want["content"] and old.get("name") == want["name"]
        print(f"prompt /{want['command']}: {'same' if same else ('update' if old else 'create')}")
        if same or DRY:
            continue
        path = f"/api/v1/prompts/id/{old['id']}/update" if old else "/api/v1/prompts/create"
        status, res = call("POST", path, form)
        print("  ", status if status == 200 else f"{status} {res}")
        if old and status == 200:
            status, res = call("POST", f"/api/v1/prompts/id/{old['id']}/access/update", {"access_grants": grants})


def apply_default_models():
    """Admin > Settings > Models: the default model for new chats and the picker order (other keys sent back as they are)."""
    status, cur = call("GET", "/api/v1/configs/models")
    assert status == 200, cur
    want = {**cur, "DEFAULT_MODELS": DEFAULT_MODEL, "MODEL_ORDER_LIST": MODEL_ORDER}
    if cur.get("DEFAULT_MODELS") == DEFAULT_MODEL and cur.get("MODEL_ORDER_LIST") == MODEL_ORDER:
        print("default model + order: same")
        return
    if DRY:
        print(f"would set default model {DEFAULT_MODEL} and order {MODEL_ORDER} (now {cur.get('DEFAULT_MODELS')}, {cur.get('MODEL_ORDER_LIST')})")
        return
    status, res = call("POST", "/api/v1/configs/models", want)
    print(f"default model + order: {status}" + ("" if status == 200 else f"  -> {res}"))


def apply_access():
    """Read access per model for named users (MODEL_ACCESS). Models not listed keep no grants (admin only)."""
    status, res = call("GET", "/api/v1/users/")
    users = res.get("users", res) if isinstance(res, dict) else res
    by_name = {u.get("name"): u.get("id") for u in users or []}
    for model_id, names in MODEL_ACCESS.items():
        missing = [n for n in names if n not in by_name]
        if missing:
            print(f"access {model_id}: users not found {missing} (create them first)")
        want = [{"principal_type": "user", "principal_id": by_name[n], "permission": "read"} for n in names if n in by_name]
        status, cur = call("GET", "/api/v1/models/model?id=" + urllib.parse.quote(model_id, safe=""))
        have = [{k: g.get(k) for k in ("principal_type", "principal_id", "permission")} for g in (cur or {}).get("access_grants") or []] \
            if isinstance(cur, dict) else []
        key = lambda g: (g["principal_type"], g["principal_id"], g["permission"])  # noqa: E731
        if sorted(map(key, have)) == sorted(map(key, want)):
            print(f"access  same  {model_id}")
            continue
        if DRY:
            print(f"would set access {model_id}: {[n for n in names if n in by_name]}")
            continue
        status, res = call("POST", "/api/v1/models/model/access/update", {"id": model_id, "access_grants": want})
        print(f"access  {status}  {model_id} -> {[n for n in names if n in by_name]}" + ("" if status == 200 else f"  {res}"))


def apply_system_model():
    status, cur = call("GET", "/api/v1/system_model/config")
    assert status == 200, cur
    changes = {k: v for k, v in SYSTEM_MODEL_SETTINGS.items() if cur.get(k) != v}
    print("system model settings:", changes or "unchanged")
    if changes and not DRY:
        status, res = call("POST", "/api/v1/system_model/config/update", {**cur, **changes})
        print("  update:", status if status == 200 else f"{status} {res}")


def apply_chat_config():
    """Admin > Settings > Chats: the compaction keys only; every other key is sent back as it is."""
    status, cur = call("GET", "/api/v1/chats/config")
    assert status == 200, cur
    changes = {k: v for k, v in COMPACTION.items() if cur.get(k) != v}
    print("chat config (compaction):", changes or "unchanged")
    if changes and not DRY:
        form = {k: v for k, v in cur.items() if not k.startswith("DEFAULT_") and k != "TOOL_SEARCH_EMBEDDING_MODEL"}
        status, res = call("POST", "/api/v1/chats/config", {**form, **changes})
        print("  update:", status if status == 200 else f"{status} {res}")
        if status == 200:
            assert all(res.get(k) == v for k, v in COMPACTION.items()), res


def apply_web_search():
    exa_key = secret("exa-api-key.txt") if (ROOT / ".secrets" / "exa-api-key.txt").exists() else ""
    if not exa_key:
        print("web search: SKIPPED (no Exa key in .secrets/exa-api-key.txt)")
        return
    status, cur = call("GET", "/api/v1/retrieval/config")
    assert status == 200, cur
    token = secret("search-router-token.txt")
    web = {**(cur.get("web") or {}), **WEB_SEARCH, "EXA_API_KEY": exa_key,
           "EXTERNAL_WEB_SEARCH_API_KEY": token, "EXTERNAL_WEB_LOADER_API_KEY": token}
    changes = sorted(k for k in WEB_SEARCH if (cur.get("web") or {}).get(k) != WEB_SEARCH[k])
    print("web search:", changes or "unchanged (key refreshed)")
    if not DRY:
        status, res = call("POST", "/api/v1/retrieval/config/update", {"web": web})
        print("  update:", status if status == 200 else f"{status} {res}")


def apply_interface():
    """Hide the Activity widget for this (admin) user. The admin-wide default lives in the admin config,
    which Open WebUI only lets a human admin session change (it also holds MFA settings): set new users'
    widgets in Admin Panel > Settings > Interface, or hide Activity from the widget's own menu."""
    status, mine = call("GET", "/api/v1/users/user/settings")
    mine = mine if status == 200 and isinstance(mine, dict) else {}
    ui = dict(mine.get("ui") or {})
    # Terminal files (Office model) show in the chat as cards with download + preview, not only in the side viewer.
    if ui.get("machineFileDisplay") != "inline":
        print("my terminal file display: inline")
        if not DRY:
            status, res = call("POST", "/api/v1/users/user/settings/update", {**mine, "ui": {**ui, "machineFileDisplay": "inline"}})
            print("  update:", status if status == 200 else f"{status} {res}")
            mine, ui = {**mine, "ui": {**ui, "machineFileDisplay": "inline"}}, {**ui, "machineFileDisplay": "inline"}
    if ui.get("homeWidgets") != HOME_WIDGETS:
        print("my home widgets: set (activity hidden)")
        if not DRY:
            status, res = call("POST", "/api/v1/users/user/settings/update", {**mine, "ui": {**ui, "homeWidgets": HOME_WIDGETS}})
            print("  update:", status if status == 200 else f"{status} {res}")


if EXPORT:
    export_agents(EXPORT)
    sys.exit()

USERS = users()
apply_connections()
apply_system_model()
apply_chat_config()
apply_interface()
apply_web_search()
apply_functions()
apply_tool_servers()
apply_machines()
apply_images()
apply_prompts()
apply_removals()
apply_models()
apply_access()
apply_default_models()
if not DRY:
    status, res = call("GET", "/api/models")
    print("\nModel picker:")
    for x in (res or {}).get("data", []):
        print("  -", ascii(x.get("name")), f"[{x.get('connection_type')}]")
