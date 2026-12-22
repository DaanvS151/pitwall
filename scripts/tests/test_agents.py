"""The agents hang together: run this after changing a name, a character or a tool. No network, no keys, a second or two.

    python3 scripts/tests/test_agents.py

It reads what `owui_config.py --export` writes, which is exactly what Open WebUI gets (docs/agents.md).
"""
import ast
import json
import pathlib
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
SOURCE = (ROOT / "scripts/owui_config.py").read_text(encoding="utf-8")
AGENTS = ast.literal_eval(re.search(r"^AGENTS = (\{.*?^\})", SOURCE, re.S | re.M)[1])
FILLED_IN = {"USER_NAME", "CURRENT_WEEKDAY", "CURRENT_DATE", "CURRENT_TIMEZONE"}      # by Open WebUI, in every chat
SAYS = {"web": r"search the web", "workspace": r"\bworkspace\b", "images": r"\bpictures?\b"}      # tool -> how `can` names it


def export():
    with tempfile.TemporaryDirectory() as d:
        f = pathlib.Path(d) / "agents.json"
        subprocess.run([sys.executable, "-I", str(ROOT / "scripts/owui_config.py"), "--export", str(f)], check=True, capture_output=True)
        return json.loads(f.read_text(encoding="utf-8"))


ROWS = export()
ROLE = {a["name"]: r for r, a in AGENTS.items()}


def rows():
    for x in ROWS:
        yield x, ROLE[x["name"].split(" \u00b7 ")[0]]


def test_every_agent_is_there_once_for_each_engine():
    assert {role for _, role in rows()} == set(AGENTS), "an agent without an entry, or an entry without an agent"
    assert len({x["id"] for x in ROWS}) == len({x["name"] for x in ROWS}) == len(ROWS)


def test_names_and_lines_fit_a_phone():
    for x, role in rows():
        assert re.fullmatch(r"[A-Z][a-z]{2,11}", AGENTS[role]["name"]), AGENTS[role]["name"]
        assert len(x["meta"]["description"]) <= 48, (x["name"], "is cut off in the picker")


def test_the_prompt_is_complete():
    for x, role in rows():
        p = x["params"]["system"]
        character = (ROOT / "prompts/agents" / f"{role}.md").read_text(encoding="utf-8").strip()
        assert p.startswith(f"You are {AGENTS[role]['name']}, ") and character in p, x["name"]
        assert "<<" not in p and set(re.findall(r"\{\{(\w+)\}\}", p)) <= FILLED_IN, x["name"]
        assert p.index("## Answers") < p.index("## How you work") < p.index("## What you have here") < p.index("## Personal notes")
        assert 60 <= len(character.split()) <= 150, (x["name"], len(character.split()), "words: too long gets ignored, too short is nobody")


def test_a_character_says_nothing_about_people_tools_or_cars():
    names = "|".join([a["name"] for a in AGENTS.values()] + ["Redline", "Slipstream", "Scramble", "Shakedown", "Pitwall"])
    for f in (ROOT / "prompts/agents").glob("*.md"):
        t = f.read_text(encoding="utf-8")
        found = re.findall(rf"\b(?:{names})\b|\{{\{{|South Africa|Gauteng|\brand\b|generate_image|\btools?\b|\u2014", t)
        assert not found, (f.name, found)


def test_tools_match_what_the_agent_is_told():
    for x, role in rows():
        has, meta = AGENTS[role]["has"], x["meta"]
        for tool, words in SAYS.items():
            told = re.search(words, re.split(r"You can't|You have no", AGENTS[role]["can"])[0])
            assert bool(told) == (tool in has), (x["name"], tool, "in `has` and in `can` don't match")
        assert meta["capabilities"]["terminal"] == ("workspace" in has) == (meta["machineId"] is not None), x["name"]
        assert meta["builtinTools"]["web_search"] == meta["capabilities"]["web_search"] == ("web" in has), x["name"]
        assert meta["builtinTools"]["image_generation"] == meta["capabilities"]["image_generation"] == ("images" in has), x["name"]
        assert not any(meta["builtinTools"][t] for t in ("subagents", "automations", "code_interpreter")), x["name"]
        assert ("agent_limits" in meta["filterIds"]) != ("shakedown" in has), (x["name"], "Shakedown must be stopped by the filter")


def test_whoever_is_named_can_take_over():
    for x, role in rows():
        p, passes = x["params"]["system"], AGENTS[role]["passes_to"]
        assert role not in passes and all(f"- {AGENTS[r]['name']}: {AGENTS[r]['takes']}." in p for r in passes), x["name"]
        if "Redline" in x["name"]:
            assert "stays there" in p and "run in the cloud" in p, "a chat at home has to say so before it is handed over"


if __name__ == "__main__":
    bad = 0
    for name, test in [(n, f) for n, f in list(globals().items()) if n.startswith("test_")]:
        try:
            test()
        except AssertionError as e:
            bad += 1
            print("FAIL", name, e)
    print("the agents hang together" if not bad else f"{bad} problem(s)")
    sys.exit(bool(bad))
