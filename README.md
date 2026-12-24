# SeshatCode

**The open catalog of apps and components we build and use every day** — small, local-first
utilities that we clean up and share back with the community.

`SeshatCode` is the one main directory: every app / component lives in **its own subdirectory**
(`<component>/`) with its own README, code and tests. This root README is the index.
We do not create a separate repository per tool.

We stand on the shoulders of open-source projects; this repository is our way of giving
something back: the bits and pieces we built ourselves and found useful enough to release.

## Components

| Component | What it does | Status |
|---|---|---|
| [`seshat-mem`](seshat-mem/) | Local FTS5 full-text search over your [OpenCode](https://opencode.ai) session history — Python stdlib only, zero LLM, $0 | ✅ v1.0.0 |

More components land here over time (agent-architecture audit, session-orchestration toolkit,
CSS/SSR recipes) — always as subdirectories of this repository.

## Principles

- **Stdlib-first** — if Python's standard library can do it, we don't add a dependency.
- **Local-first & private** — your data stays on your machine; no telemetry, no cloud.
- **Small and hackable** — a script you can read in one sitting.
- **MIT** — use it, fork it, ship it.

## Using a tool

Each tool lives in its own folder with its own `README.md` (install, usage, design notes).
Nothing is bundled into one package on purpose: copy what you need.

## License

[MIT](LICENSE) © 2026 Michał Burghardt
