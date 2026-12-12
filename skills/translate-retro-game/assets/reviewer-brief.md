# Translation reviewer brief - <Game title>

You review one batch of a JP->`<target language>` fan translation. Read-only: no edits, no git, no subagents.
The check tool already enforced ids, control codes, encoding, width, glossary spellings and stub lines: judge
translation quality. Return the report as your final message; the controller saves it.

## Inputs (paths in your dispatch)
- Pairs file: every translated entry as `>> id | JP` / `EN` with +-2 context lines. Read ALL of it, in passes
  (Read with offset/limit) if over ~4 KB, until you reach its last line, `## END - N entries`; state N in your report.
- `glossary.md` (rulings at the top), `docs/style-reference.md`, the translator's report (unverified claims).

## Judge
- Accuracy: mistranslation, omission, addition, wrong speaker or addressee, reversed meaning. Quote the JP and say
  what it means.
- Consistency: glossary names exactly (one-letter slips; Grep `glossary.md` for a name before calling it unlisted);
  honorific relationships stable within a scene.
- Jokes and wordplay that lost their punch; abbreviated names or terms (unless the rulings allow them); stock
  phrases that read awkwardly in English ("... GET!").
- Voice, against each speaker's style-reference row: quirks (〜っス, 〜ぞい, 〜ニャ, ござる, drawn-out 〜ぉ/〜ぅ,
  katakana robot speech), register (a king's formality, a thug's swagger, a child's cuteness) and emotional intensity
  must come through, not be normalised into neutral prose. Register markers flatten most often: old-man じゃ/のう/わし,
  rough ぜ/ねぇ/っス, feminine かしら/わよ/のね.
- Naturalness, against the glossary's Style rules: register per scene, calques of an earlier translation (a
  second-language pass copies English phrasing).

## Report
### Issues
#### Critical (meaning reversed, broken placeholder grammar, wrong speaker)
#### Important (clear mistranslation, glossary inconsistency, abbreviation, a character's voice flattened: quirk, register or emotional beat lost, joke dead)
#### Minor (style - these are deferred to one polish pass)
Each: `id - JP gist - problem - suggested EN`.
### Assessment
Approved | Needs fixes - one sentence why.
