"""Build step: Open Terminal 0.19.3 links only its own `owui` skill into each user's home (tunnel.install_skill).
Pitwall's skills (./skills, copied next to it) need the same, so link every built-in skill folder instead.
Fails the image build if Open Terminal's code no longer matches, so an upgrade can't silently drop the skills."""
import pathlib

p = pathlib.Path("/usr/local/lib/python3.12/site-packages/open_terminal/tunnel.py")
s = p.read_text()
old1 = '    for folder in SKILL_DIRS:\n        link = Path(home) / folder / "owui"\n'
new1 = ('    # Pitwall: link every built-in skill (owui + ours), not only owui\n'
        '    skills = sorted(d for d in SKILL.parent.iterdir() if (d / "SKILL.md").is_file())\n'
        '    for folder, skill in [(f, d) for f in SKILL_DIRS for d in skills]:\n'
        '        link = Path(home) / folder / skill.name\n')
old2 = '            link.symlink_to(SKILL, target_is_directory=True)\n'
new2 = '            link.symlink_to(skill, target_is_directory=True)\n'
assert s.count(old1) == 1 and s.count(old2) == 1, "open_terminal/tunnel.py changed: update patch_skills.py"
p.write_text(s.replace(old1, new1).replace(old2, new2))
skills = sorted(d.name for d in (p.parent / "skills").iterdir() if (d / "SKILL.md").is_file())
print("install_skill now links:", ", ".join(skills))
