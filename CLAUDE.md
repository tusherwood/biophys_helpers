# biophys_helpers

## Dependencies

This project's environment is defined in `environment.yaml`.

Whenever you add or reference a new third-party dependency, add it to
`environment.yaml` in the same change. This includes:

- A new `import` of a package not already listed in the env.
- A new engine/backend that an existing library requires — e.g. `openpyxl`
  for pandas `.xlsx` I/O, which pandas treats as an optional extra and does
  not pull in on its own.

Guidelines:

- Add it as a conda dependency by default. Use a `pip:` subsection only if the
  package isn't available on the configured conda channels.
- Don't remove existing dependencies without first confirming nothing in the
  codebase still imports them.

## Commit messages

Follow the Blockly / Conventional Commits style for the subject line:

    <type>(<optional-scope>): <summary>

- `<type>` is a short lowercase word for the kind of change. Reuse the types
  already in this repo's `git log` before inventing a new one (e.g. `feature`,
  `fix`, `refactor`, `docs`, `chore`).
- `(<scope>)` is optional. Use it to name the area touched, e.g.
  `fix(gating): ...` or `analysis(2026-11-27_pipeline-testing): ...`.
- After the colon, give a lowercase, imperative summary of what changed.
- Put extra detail in the body, after a blank line.
- One type per commit. If a change needs two types (e.g. `bugfix: ... feature: ...`),
  split it into two commits.
