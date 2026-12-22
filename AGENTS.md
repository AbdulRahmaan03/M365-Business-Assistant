# AGENTS.md

Instructions for AI coding agents (Claude Code, Codex, GitHub Copilot and others) working in this repository. People should start with [README.md](README.md).

## Project

- **What it is:** an AI assistant for Microsoft Teams and Microsoft 365. See [README.md](README.md).
- **Status:** Phase 1 (sign-in, Graph client and briefing v1). Phase 0 is complete. The design is in `docs/blueprint/`. Don't write application code for a phase until that phase's section in [`07-delivery-plan.md`](docs/blueprint/07-delivery-plan.md) is approved and the previous phase meets its acceptance criteria.
- **Source of truth:** the blueprint docs. If code and docs disagree, stop and ask. When a decision changes, update the doc in the same change.

## Non-negotiable rules

1. **Delegated access only.** Never add Microsoft Graph *application* permissions, and never add code that acts without a signed-in user.
2. **Every Graph call is documented.** It needs a row in [`04-microsoft-365-integration.md`](docs/blueprint/04-microsoft-365-integration.md) giving the endpoint, permission and status. Never request a scope that isn't listed there and in [`docs/it-request.md`](docs/it-request.md).
3. **Writes go through the approval gate.** A tool that sends, creates, updates, cancels or responds to anything must:
   - be registered as a write tool;
   - return a proposal;
   - execute only the stored payload, after the user confirms on a card.

   No delete, share or bulk tools until the roadmap enables them.
4. **Real company data goes to local models only (Ollama).** Cloud LLM providers may receive synthetic data only. The provider policy in code enforces this. Don't bypass it, not even "temporarily".
5. **Untrusted content is data, not instructions.** This covers email bodies, files, chats, transcripts and calendar text.
   - Wrap it with the spotlighting helper.
   - Never let it choose tools or recipients.
   - Never put tokens, secrets or other users' data in a prompt.
6. **Secrets and real data stay out of git and logs.**
   - Never commit `.env`, token caches, certificates or real data.
   - Never log tokens, secrets, email bodies or document text. Use the redaction filter.
   - Tests use synthetic fixtures only.
7. **Users are isolated.** Every query that touches stored user content filters by `user_id`. There are no cross-user reads.
8. **Dependencies are pinned and justified.**
   - Pin exact versions with hashes.
   - Add no new dependency without a line in [`02-architecture.md`](docs/blueprint/02-architecture.md) explaining why.
   - Treat AI libraries as high-risk: LiteLLM had two PyPI supply-chain compromises in 2026.

## Conventions (from Phase 0)

- Python 3.12, type hints everywhere, `ruff` (line length 120), `pytest`.
- Configuration comes from `pydantic-settings`. The app fails closed: it refuses to start on a missing or invalid value.
- Graph calls use async `httpx`.
  - Respect `Retry-After`.
  - Never retry a write automatically.
- Prompts and job instructions live in `skills/<job>/SKILL.md`, not in inline strings.
- Tests:
  - every pure function has a unit test;
  - Graph adapters have contract tests against recorded, scrubbed fixtures;
  - every write tool has a test proving it can't run without approval.
- Windows first. Commands must work in PowerShell, and paths may contain spaces (this folder's name does).

## Commands

PowerShell, from the repository folder, with the virtual environment active (`.\.venv\Scripts\Activate.ps1`).

| Task | Command |
|---|---|
| Set up | `py -3.12 -m venv .venv`, then `pip install --require-hashes -r requirements-dev.lock` and `pip install --no-deps -e .`. Then `python -m synthetic.generate`: DemoCo, the synthetic company, isn't in git. The demo bot and the evals read it; the tests build their own |
| Create `.env` | `python scripts/new_env.py` (random database passwords; it never overwrites an existing `.env`) |
| Database | `docker compose up -d db`, then `python -m m365_assistant.db migrate` |
| Run the bot | `python -m m365_assistant` (listens on `127.0.0.1:3978`). With `DATA_MODE=real` it also serves the sign-in pages on `http://localhost:8000` and asks unknown users to sign in. Real mode refuses to start while a cloud AI key is set, in `.env` or in the Windows environment |
| Start the pilot | `scripts\start.ps1` starts Docker, the database, Ollama and the bot in real mode, minimised, and logs to `runtime\logs\start.log`. A scheduled task runs it at sign-in ([07 §10](docs/blueprint/07-delivery-plan.md#10-deployment-runbook-pilot-on-this-pc)). It does nothing while the bot is already running. Stop the bot by closing its window |
| Briefing check | `python scripts/briefing_days.py`: each day's briefing from the local database, with when it was kept, the start or wake from sleep before it (wake times from the Windows System log), and how many emails link to their source. It prints no content (07 §3) |
| Agents Playground | Install once: `npm install --prefix runtime/playground @microsoft/m365agentsplayground@0.2.31 --save-exact --ignore-scripts`. Run: `node runtime/playground/node_modules/@microsoft/m365agentsplayground/cli.js -e http://127.0.0.1:3978/api/messages -c msteams --host 127.0.0.1 --disable-telemetry`, then open `http://127.0.0.1:56150` |
| Real-tenant checks | `python scripts/tenant_checks.py`, with `DATA_MODE=real` and the pilot account signed in. It prints only results, status codes, counts and link hosts. `--create-test-meeting` adds G25, a write: run it only when the user agrees. `--only CHECK` runs one read check and nothing else, such as `--only batch` (three Graph requests) |
| Tests | `python -m pytest` (unit, contract and security tests). `-m integration` needs the database; `-m ollama` needs Ollama and the database, and takes a few minutes on a CPU |
| Lint | `python -m ruff check .` and `python -m ruff format --check .` |
| Vulnerability scan | `pip-audit -r requirements-dev.lock --require-hashes --disable-pip` |
| Red-team session | `python scripts/red_team.py > runtime/red-team.txt`: attacks planted in DemoCo against the local model, with `DATA_MODE=synthetic` (05 §16). It stays on this PC and takes 5–10 minutes. Record verdicts in `evals/reports/red-team-<yyyy-mm>.md` |
| Regenerate DemoCo | `python -m synthetic.generate`, then `python -m evals build` (the retrieval questions follow DemoCo's facts) |
| Evals | `python -m evals check`, then `python -m evals run planner` (or `find`, `retrieval`, `drafting`, `briefing`). Options: `--model`, `--embed-model`, `--no-dense`, `--limit N`, `--judge`, `--label`. Reports go to `evals/reports/` |
| Upload eval datasets | `python -m evals upload planner` (needs `LANGSMITH_API_KEY`; synthetic data only) |

## Definition of done

- Tests and `ruff` pass.
- The evals for the affected job don't get worse.
- These docs are updated in the same change: the Graph matrix, the IT request, and the roadmap status.
