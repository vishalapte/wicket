---
summary: What the admin page vendors under /static/: Bootstrap 5.3.9, the Inter 4.1, Newsreader 1.003 and Courier Prime 3.018 fonts, their sources, versions and hashes, and wicket's own sheet and script.
pnode: [../../README.md]
bearing: record
---

# Vendored files

Copied byte for byte from each project's official release (Courier Prime, which publishes no
woff2, is the one file converted, as its note says) and served by `wicket admin serve`
under `/static/`. Nothing is fetched at run time, and nothing is installed outside the package:
pip, brew and install.sh all carry these files inside wicket.

| File | From | sha384 (SRI) | sha256 |
|---|---|---|---|
| `bootstrap.min.css` | Bootstrap 5.3.9 `css/bootstrap.min.css` | `sha384-yEPZ7jP9S0QKiUQ0m3jjsO4ProIW7wvR9gXkI7JOGa2XVsw53Yke2bsdkBbjmmiX` | `9caac977a0af0c2229abd397eee3345899c4020da2a1a0b711c1cc543fe3719d` |
| `fonts/InterVariable.woff2` | Inter 4.1 `web/InterVariable.woff2` | - | `693b77d4f32ee9b8bfc995589b5fad5e99adf2832738661f5402f9978429a8e3` |
| `fonts/InterVariable-Italic.woff2` | Inter 4.1 `web/InterVariable-Italic.woff2` | - | `e564f652916db6c139570fefb9524a77c4d48f30c92928de9db19b6b5c7a262a` |
| `fonts/Newsreader-Variable.woff2` | Newsreader 1.003 `fonts/variable/woff2/Newsreader[opsz,wght].woff2` | - | `1faa3380ac0e87e057b180e03fd94bd708a612afb67d2590677be4508909fae9` |
| `fonts/CourierPrime-Regular.woff2` | Courier Prime 3.018 `fonts/ttf/CourierPrime-Regular.ttf`, converted | - | `b9f2578a56edc75510129b03e2aed71fad571f43b1098ecefe6e64d9f59cdd3c` |

- Bootstrap: https://github.com/twbs/bootstrap/releases/download/v5.3.9/bootstrap-5.3.9-dist.zip.
  Its sha384 equals the one Bootstrap publishes for that file in its 5.3 docs
  (https://getbootstrap.com/docs/5.3/getting-started/introduction/). `LICENSE` is Bootstrap's
  MIT license at the v5.3.9 tag.
- Inter: https://github.com/rsms/inter/releases/download/v4.1/Inter-4.1.zip, the variable font,
  roman and italic. `fonts/Inter-OFL.txt` is its SIL Open Font License 1.1, from the same zip.
- Newsreader: https://github.com/productiontype/Newsreader, which tags no releases, at commit
  `cfcb4f7af0e52c25e8df2a2431814c8e5fe2e155`: the roman variable font (weight and optical size),
  renamed from `fonts/variable/woff2/Newsreader[opsz,wght].woff2` (its bytes unchanged; its name
  table says Version 1.003). `fonts/Newsreader-OFL.txt` is its SIL Open Font License 1.1, the
  repository's `OFL.txt` at that commit.
- Courier Prime: https://github.com/quoteunquoteapps/CourierPrime, which tags no releases and
  ships TTF only, at commit `7fd585a2dd4c1612c79b3308e300923d1c13df93`:
  `fonts/ttf/CourierPrime-Regular.ttf` (sha256 `72f793376f8e2841656bf21d77a5de010f2929bd6956a22ee848ad0c7eb978af`, Version 3.018),
  converted to woff2 by fontTools 4.69.1 with brotli 1.2.1
  (`python -m fontTools.ttLib.woff2 compress`; two runs give the same bytes). Regular only: a
  bold or italic in code is drawn by the browser. `fonts/CourierPrime-OFL.txt` is its SIL Open
  Font License 1.1, the repository's `OFL.txt` at that commit.
- Monaco, first in the code stack, is macOS's own and is not shipped.
- `tests/test_admin.py` checks every file above against this table.
- The `sourceMappingURL` comment names a `.map` file that is not shipped; a browser asks for
  it only with its developer tools open.

`admin.css` and `admin.js` are wicket's own: wicket.xcv.org's colours over Bootstrap's
variables, Newsreader for headings, Inter for text and Monaco then Courier Prime for code, with
tabular figures, and the colour theme (light, dark, or the system's) set before the page paints, plus a cron switch
that submits its form when flipped.
