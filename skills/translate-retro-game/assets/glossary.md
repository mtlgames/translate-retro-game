# Glossary - <Game title>

Binding for every translator and reviewer. Agents propose additions in reports; only the controller edits this file.

## Rulings (asked of the user once; record date)
- Honorifics: <kept, hyphenated (Johannes-san) | dropped>. Name order: <JP | Western>. The ruling also covers titles
  and family terms: 先生 (Maria-sensei | Ms. Maria), 先輩 (-senpai), お姉ちゃん/兄貴 (onee-chan | sis), nickname 〜クン.
  Copy the ruling into `HONORIFICS` in `tools/batches.py` so `check` enforces it.
- Romanisation source: <official art / anime / Hepburn>.
- Credits: <stay kanji | English>.
- Register / flavour: <e.g. keep light JP flavour>. Sound effects: <*Slam!*>.
- Abbreviations: <default: full names and terms everywhere, prefer engine changes over shortening>.

## Style rules
- Punctuation map: 「」 -> "...", 『』 -> '...', ・・・ -> ..., ！？ -> !?, <more>.
- <voice notes per character, or point to docs/style-reference.md>

Tables below are enforced by `tools/batches.py check`. Separate alternate forms with `/` in JP, EN and Avoid (Avoid also takes commas).

## Characters
| JP | EN | max | notes | Avoid |
|---|---|---|---|---|

## Places
| JP | EN | max | notes | Avoid |
|---|---|---|---|---|

## Items / skills / terms
| JP | EN | max | notes | Avoid |
|---|---|---|---|---|

## Phrasing (from play)
Enforced on every English line by `tools/batches.py check` (Avoid column) and `humanqa.py rulings --check`. Separate alternate forms with `/`.

| Avoid | Prefer | why | from |
|---|---|---|---|

## Decisions from earlier batches
- <batch> <JP> -> <EN> (reason)
