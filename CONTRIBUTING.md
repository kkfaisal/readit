# Contributing to readIT

Thanks for helping make research readable for everyone.

## Ground rules
- Be kind; see the [Code of Conduct](CODE_OF_CONDUCT.md).
- Open an issue before large changes so we can agree on the approach.
- Requirement IDs (for example `KG-6`, `LLM-4`) from [REQUIREMENTS.md](REQUIREMENTS.md) help link work to the plan.

## Setup
See **Development** in the [README](README.md). Tests never call real AI providers: they use the built-in
`fake` provider, so no API keys are needed.

## Before you open a pull request
- Backend: `uv run ruff check . && uv run ruff format --check . && uv run mypy readit && uv run pytest`
- Frontend: `npm run build`
- Add or update tests for behaviour you change.
- Keep the default images **Apache-2.0-compatible**: do not add GPL, AGPL or SSPL dependencies. Copyleft
  tools can be offered as optional add-ons. CI checks this.
- Never commit `.env`, API keys or real user data.

## Adding an AI provider
Add a `ProviderSpec` in `backend/readit/llm/providers.py` (name, LiteLLM prefix, whether it needs a key,
whether it has embeddings, and how to list models), then add tests in `backend/tests/`.

## Licence
By contributing, you agree that your contributions are licensed under the [Apache-2.0](LICENSE) licence.
