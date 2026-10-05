# Prompt Registry

Versioned AI prompt files (ADR-008). Every AI result must record the prompt
file + version that produced it.

Families (populated in Phase 3 — empty by design in Phase 1):

- `moment-selection/` — choosing candidate moments
- `narration/` — commentary script generation
- `metadata/` — titles, descriptions, tags

Naming convention: `<family>/v<N>.md` with a YAML frontmatter header
(`version`, `created`, `model_hint`, `schema`). Results reference the file
path + version for provenance (see `PROVENANCE.md`).
