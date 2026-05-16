# Contributing

Thanks for considering a contribution! This library was extracted from a production AI coaching backend and is maintained as a clean, vocabulary-parameterized, LLM-provider-agnostic tool.

## Ground rules

1. **Stay domain-neutral.** The whole point of the extraction was to remove the Medicare/sales coupling. If your change adds a hardcoded vertical to default prompts or models, it doesn't belong here.
2. **Vocabulary stays caller-supplied.** Default vocabulary changes need a CHANGELOG entry and an example. Don't hardcode endpoint types in the agents.
3. **LLM provider remains pluggable.** Tests must use pydantic-ai's `TestModel` — never make a real LLM call in CI.
4. **No breaking changes without a major bump.** v0.x.x can move; once v1.0.0 lands, `SiteSchema`, `NetworkSignature`, and `EndpointType` shapes are stable.

## Dev setup

```bash
git clone https://github.com/axumquant/site-mapper-agents.git
cd site-mapper-agents
python -m venv .venv
source .venv/bin/activate          # or .venv\Scripts\Activate.ps1 on Windows
pip install -e ".[dev]"
pytest                              # 43 tests, ~2-3s
ruff check src/                     # lint
```

## Useful commands

```bash
pytest -v                                  # verbose run
pytest tests/test_healer.py -v             # one file
pytest -k "test_vocab_merge"               # by name
ruff check src/ tests/                     # lint
ruff check --fix src/ tests/               # auto-fix
python -m build                            # build wheel + sdist for PyPI
```

## Reporting issues

Open a GitHub issue with:

- Python version (`python --version`)
- Pydantic-AI version (`pip show pydantic-ai`)
- A minimal CDP burst fixture (sanitized — no real PII)
- The `SiteSchema` the Architect produced (if applicable)
- The Eavesdropper failure trace

For **security issues**, see [SECURITY.md](./SECURITY.md) — don't open a public issue.

## Pull requests

1. Fork, branch from `main`.
2. Write a failing pytest case FIRST, using `TestModel` for deterministic LLM stubbing.
3. Implement the fix.
4. Verify: `pytest && ruff check src/` must both pass.
5. Add a `[Unreleased]` line to `CHANGELOG.md`.
6. Tag `@JUNX-10010` for review.

## Code style

- Python 3.11+.
- `from __future__ import annotations` at the top of every module.
- Strict typing — `mypy` / `pyright`-clean. Avoid `Any` in public signatures.
- Public API exported via `src/site_mapper_agents/__init__.py`. Anything else is internal.
- Pydantic v2 for all entities. Use `BaseModel`, never `dataclass`, for anything that crosses the public API.
- No `print()` — use the module logger (`logging.getLogger(__name__)`).
