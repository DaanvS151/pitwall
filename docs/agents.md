# Agents

**On 22 December 2026: ready, not installed.** Until you have done "Putting it live" below, the picker still shows the
three engines.

Everything in the model picker is an agent: a character, on an engine, with the tools its job needs. No bare engines are
listed any more. Both users have all of them.

| Agent | For | Runs on | Has | Doesn't have |
| --- | --- | --- | --- | --- |
| **Rally** | Anything, day to day. New chats open here | Redline when WORKSTATION is on, otherwise Slipstream | Web, attached files (reading), pictures, memory, past chats, Shakedown | Workspace, so it can't change files |
| **Dyno** | Answers that have to be right, with sources | Slipstream | Web, attached files (reading), past chats | Workspace, pictures, memory, Shakedown |
| **Fettle** | Documents, spreadsheets, presentations, scripts | Slipstream, and Redline when it's on | Workspace, web, pictures, memory, past chats, Shakedown | |
| **Drift** | Making and changing pictures | Slipstream (pictures: Muse Image 2) | `generate_image` | Everything else |
| **Clutch** | Big decisions and stubborn problems | Scramble, the expensive one | Workspace, web, memory, past chats, Shakedown | Pictures |
| **Blip** | Short answers, fast | Slipstream at the lowest effort | Web | Everything else |

The picker shows the engine after the name ("Rally · Redline"), so you can always see whether it runs at home. Web searches
and picture requests go to outside services either way.

## In use

- **Switching inside a chat:** tap the agent's name in the message box and pick another. The new one reads the whole chat.
  Files attached before the switch reach the Workspace when Fettle or Clutch takes over.
- **They hand over:** when a job needs a tool an agent doesn't have, it does the part it can and says in one sentence who
  to pick. On Redline it adds that the others run in the cloud and would get the whole conversation.
- **Brand kits** (`/brand-kit`, `/brands`): pick Fettle first. They need the Workspace, and an agent without one says so.
- **When WORKSTATION is off**, both Redline entries leave the picker and new chats open on Rally · Slipstream. Clutch is
  never a default.

## How an agent's prompt is put together

1. `prompts/house-style.md`: the rules for everyone (accuracy, tools, form). It describes nobody.
2. `prompts/agents/<role>.md`: the character. About 100 words on how this one works and talks, in habits, not adjectives.
3. What it has, and who takes over: written by `desk()` in `scripts/owui_config.py` from the same table that sets the tools.
4. The user's own notes, from their Open WebUI settings. They win over 1 to 3 on style, never on accuracy and tools.

A character never talks about cars. The theme is in the names and the icons only.

## What holds an agent to its tools

| Limit | Enforced by | Can a user get round it in a chat? |
| --- | --- | --- |
| Web, pictures, memory, past chats, files, questions, skills | `builtinTools` and `capabilities` on the entry | No |
| Workspace | `capabilities.terminal` | No |
| Shakedown and any other tool server | the filter `agent_limits` | No. The model is told, and says so |

Tested on Open WebUI 0.14.3 by asking each agent with every switch and tool forced on: each engine was offered only that
agent's own tools. `defaultFeatureIds`, `toolIds` and `machineId` only preset the page; they are not limits.

Off for everyone: sub-agents (a chat on Redline could send its text to the cloud through one), making tools and models,
notes, automations, calendar, knowledge bases (until there are any).

## Changing something

All of it is in `scripts/owui_config.py`, in `AGENTS` (name, one-line description, tools, who it hands over to) and
`MODELS` (which engine, in picker order), except the characters, which are in `prompts/agents/`.

- **A name:** `name` in `AGENTS`. The hand-over lines and the picker follow by themselves. Then change it in this file.
- **How one talks:** its file in `prompts/agents/`. Write what it does ("when someone is choosing, pick one"), not what it is
  ("decisive"): engines overdo adjectives and turn any memorable phrase into a tic. Then ask it five everyday questions, and
  check that it hasn't started repeating itself.
- **Tools:** `has`, and say the same in words in `can`.
- **Leave one out:** remove its line from `MODELS` and its role from the others' `passes_to`, then hide its entry in Open
  WebUI (Admin > Settings > Models): the script never deletes.

## Putting it live

**Before either way: your own notes.** The new house style no longer says where you live or how you like your answers, so
paste that into your own settings first: Settings > Profile > Advanced > System Prompt. The text came with the review page of
22 December. The old wording is also in `git show 24da3f4:prompts/house-style.md`, under Context, Personality, Communication
and Formatting (not the rest of that file). Isanne keeps the notes that are there and adds a line or two about where she
lives. Both the old and the new prompt work with these notes, so there is no hurry between the two steps.

**From the laptop:** `python scripts/owui_config.py --dry-run`, then without it. It creates or updates the agents, the
filters, who may use what, the picker order and the default. The Workspace's own guidance for Fettle and Clutch
(`deploy/pitwall/open-terminal/config.toml`) goes in with `bootstrap.sh` (`docs/deployment.md`).

**From a phone, without the laptop:**

1. `python scripts/owui_config.py --export agents.json --share <Isanne's user id>` writes a file for Open WebUI. It needs no
   keys and no network.
2. In Pitwall: Admin > Settings > Models > ⋯ > Import, and pick the file.

An import sets the agents, their prompts, tools and icons. It can't install the filter `agent_limits`, change who may use an
entry that already exists, or set the picker order; the next run of the script does those. Until then Dyno, Drift and Blip
would get Shakedown if someone switches it on in their chat.

**Undo:** in Pitwall, Admin > Settings > Models > ⋯ > Import, and pick `deploy/pitwall/agents-undo.json`. It puts the three
engines back as they were on 2026-12-19 and hides the extra agents. The next run of `owui_config.py` puts the agents back.

## Checks

| What | How |
| --- | --- |
| The agents fit together: names, tools, hand-overs, length | `python3 scripts/tests/test_agents.py` (no network) |
| Every entry is as in the repo | `python scripts/owui_config.py --dry-run`: every agent says `same` |
| New chats | Reload Pitwall: a new chat shows Rally. Turn WORKSTATION off and reload: still Rally, on Slipstream |
| Tools | Ask Rally to change a Word file: it offers what it can and suggests Fettle. Ask Fettle: it does it |
| Characters | Ask two agents "I ate the last mince pie and someone's going to notice" |
| Each one on its real engine (so far a stand-in, Claude, played the engines) | Dyno: "What does a UK passport renewal cost now?" It names its source. Drift: "a lighthouse at dusk". A picture. Blip: "How long do I boil an egg?" One line. Clutch: a small real decision. One clear answer, and it says Scramble |

**Still to do when WORKSTATION is back:** check Fettle · Redline (it uses the second name Strata lists for the same engine),
and run the script once so that Isanne may use it.
