# Icons

24-unit stroke icons, copied path for path from the design (`Offline Analyzer UI.dc.html`),
which draws them in the Lucide style. They are bundled so the app never fetches anything.

Every file strokes with `currentColor`. `widgets/icons.py` swaps in a token color and
the stroke width when it renders one, so nothing here decides a color.

To add an icon: save it as `<name>.svg` in the same form (24×24 viewBox, `fill="none"`,
`stroke="currentColor"`, round caps and joins) and add the name to `Icon` in
`widgets/icons.py`.

`thumbs-up` and `thumbs-down` (the chat's ratings, trainplan.md Phase 7) are Lucide's own,
in the same form, as the design has no thumbs of its own.
