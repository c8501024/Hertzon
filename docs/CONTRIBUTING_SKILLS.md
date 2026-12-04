# Contributing to the skills

Hertzon's [Claude plugin](https://github.com/c8501024/Hertzon/blob/dev/claude-plugin/README.md) gives an AI
assistant the design know-how on top of Hertzon's tools: how to approach an antenna, a filter or a matching
network, what to check before a result can be trusted, which tricks save hours. This know-how lives in plain
text files, the skills (`claude-plugin/skills/*/SKILL.md`), and it is only as good as the experience that
goes into it.

**If you are deep in a field, please help write it down.** An expert in array synthesis, filter design, EMC,
antennas for small devices, mmWave packaging, metamaterials or measurement knows things that no tutorial
says. Written into a skill, that knowledge is available to every engineer and every student who designs with
Hertzon and an AI assistant. The community shapes its tool the way it wants it, and makes knowledge
available to everyone.

## What makes good skill content

- **Practical and checked.** Rules you use yourself and have seen work: starting values, typical knobs and
  their effect, the order in which to tune, common traps and how to recognise them in the results.
- **General.** It should help with a whole class of designs, not only with one specific board.
- **Short.** A skill is read by the assistant at every design; one clear sentence beats a page of theory.
  References to papers or books are welcome where a reader may want to go deeper.
- **Checkable.** Where possible, say how to verify the result (a counter test, an analytical value, a
  quantity to watch in Hertzon).
- **Free to share.** Only content you may publish: no confidential information from an employer or a
  customer, no text copied from books or papers. Contributions are published under the licence of Hertzon
  (GPL-2.0-or-later).

## How to contribute

1. **Write your know-how in a Markdown file of your own**, using the
   [template](https://github.com/c8501024/Hertzon/blob/dev/claude-plugin/contrib/TEMPLATE.md). Plain notes
   are fine; you do not need to know how skills are formatted.
2. **Send it**, whichever is easier for you:
   - open an issue with the template **Skill contribution** and attach or paste the file, or
   - open a pull request against `dev` that adds the file as `claude-plugin/contrib/<topic>-<your-github-name>.md`.
3. **We adopt it.** The maintainer works the content into the skill files, keeps them short and consistent and
   tests them in design runs with an assistant. We may shorten, merge or rephrase your text, and we discuss
   open questions with you in the issue or pull request. Your file stays in `claude-plugin/contrib/` as the
   source.

## Credit and publications

- Everyone whose content is adopted into a skill file is listed in
  [SKILL_CONTRIBUTORS.md](https://github.com/c8501024/Hertzon/blob/dev/claude-plugin/SKILL_CONTRIBUTORS.md)
  with the skills they contributed to, and in the contributors list of the README.
- The skills are published at regular intervals (for example as a paper or a citable release of the skills).
  Everyone whose contribution is part of the skill files at that time is invited as a **co-author**.
- **Order of authors:** the maintainer, Dominik Mair, first as the lead and corresponding author, then all
  other contributors in **alphabetical order of their surnames**. A contribution statement in the publication
  says who contributed what, so the order does not have to rank the contributions.
- Authorship follows the usual rules of the journal or venue: co-authors read and approve the manuscript and
  can decline authorship; they are then named in the acknowledgements. Please give your full name and, if you
  have one, your ORCID when you contribute.
