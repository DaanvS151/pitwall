import pathlib, re
css = '\n'.join(p.read_text(errors='ignore') for p in pathlib.Path('/app/build/_app/immutable/assets').glob('*.css'))
i = css.find('html.dark{--app-base-900')
seg = css[max(0, i - 200): i + 2500]
for m in re.finditer(r'html\.(?:dark|not\(\.dark\))[^{]*\{(--app-base-[\w]+):([^}]{0,140})\}', css):
    if 'color-mix' in m.group(2):
        print(m.group(1), '=', m.group(2))
