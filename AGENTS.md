# AGENTS.md — Development Guidelines

## Branching Strategy

- **All changes must be done in a `dev` branch.**
- The `dev` branch is **NEVER** to be pushed to `origin`.
- Development proceeds by
    - 1) investigation and planning tasks,
    - 2) fixing design & commit in dev,
    - 3) fixing code and commit in dev,
    - 4) fixing test and commit in dev,
    - 5) run [test, bug fixing, commit] loop until all tests are passed.
- When changes have been tested by the user, all changes must be **merged into the `master` branch**.
- The `master` branch is then **pushed to `origin`**.

## Design Documents

All development is governed by a design document.

- Design documents are titled `<subdirectory>-design.md`, placed in the corresponding subdirectory.
  - Example: `frontend/frontend-design.md`, `backend/backend-design.md`.
- Design documents have a **version** consisting of `major.minor`:
  - **Major** is bumped for new features.
  - **Minor** is bumped for changes or corrections.

## Application Versioning

Each application has a **version number** consisting of `major.minor.subminor`:

- **Major** and **minor** always correspond to the design document's version (`major.minor`).
- **Subminor** is used for bug fixes and small changes that do not require modification of the design document.

## Licensing

- This project is licensed under the **Apache License 2.0** (see `LICENCE.txt`), the same
  licensing scheme employed by the `whot` project. `NOTICE.txt` and `ABOUT.txt` carry the
  copyright and warranty disclaimer; `SPDX.txt` holds the canonical header.
- Every new source or script file must start with the licence header from `SPDX.txt` — the
  copyright line and the `SPDX-License-Identifier: Apache-2.0` line — in the language's own
  comment syntax (`//` for TS/TSX/JS/CJS, `#` for Python and shell, `/* */` for CSS,
  `<!-- -->` for HTML). A shebang line, where present, stays first; the header precedes the
  file's own description block.

## Thinking

- Do not loop
- If confused stop and ask for clarity

## Issues

- Issues are managed with the "gh issue" commands.
- They must be logged with appropriate labels e.g. bug,enhancement,frontend,backend,deye-cloud.

## Testing

- All tests are to be integrated into the suite under frontend/test or backend/test for future regression testing.
- Typescript can be linted with globally installed compiler.
