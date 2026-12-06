# =============================================================================
# This Makefile provides commands to configure, run, and work with the
# reusable LangChain/LangGraph agent template.
#
# Main features:
# - Virtual environment management with uv
# - Read-only quality gate (ruff, bandit, mypy, pytest)
# - AI harness: governed skills, agents and adapters for every supported tool
# - Template lifecycle: governance sync from the upstream template
# - Development and production server, interactive CLI, Docker support
#
# Basic usage:
#   make install          # Set up development environment
#   make check            # Read-only quality gate (what CI runs)
#   make ci               # check + harness drift gate
#   make sync-skills      # Regenerate every AI tool's native layout
#   make template-sync    # Adopt the latest upstream governance release
#   make run-api          # Start API server
# =============================================================================

export PYTHON_VERSION=3.11.9
export ENVIRONMENT=localhost
VENV_DIR ?= .venv
KERNEL_NAME=ai-kernel
TRACE_SMOKE_QUESTION ?= Explain briefly how photosynthesis works.

# Upstream governance template consumed by `make template-sync`.
TEMPLATE_REMOTE ?= template
TEMPLATE_REPO ?= git@github.com:marcosdh1987/ml-python-base.git
TEMPLATE_BRANCH ?= main

# Declarative skills/adapters sync engine (replaces inline bash projection).
SKILLS_SYNC = uv run python -m langchain_agent.skills_sync

# Everything ruff lints and formats, in one place so `make format` and
# `make check` can never disagree about a directory.
#
# `blueprints` is wrapped in $(wildcard ...) on purpose: `make init` deletes it
# once a shape has been installed, and a generated project must not fail its own
# quality gate on a directory the template removed by design.
LINT_PATHS ?= src/ tests/ scripts/ examples/ observability/ $(wildcard blueprints)
BANDIT_PATHS ?= src/ scripts/ observability/

# =============================================================================
# DEVELOPMENT ENVIRONMENT CONFIGURATION
# =============================================================================

# Set up virtual environment and install all dependencies using uv.lock
install:
	@set -e; \
	echo "🚀 Configuring project with uv..."; \
	UV_BIN="$$(command -v uv || true)"; \
	if [ -z "$$UV_BIN" ]; then \
		echo "❌ uv is not installed. Installing..."; \
		curl -LsSf https://astral.sh/uv/install.sh | sh; \
		for candidate in "$$HOME/.local/bin/uv" "$$HOME/.cargo/bin/uv"; do \
			if [ -x "$$candidate" ]; then UV_BIN="$$candidate"; break; fi; \
		done; \
	fi; \
	if [ -z "$$UV_BIN" ]; then \
		echo "❌ Could not find uv after installation. Add it to PATH and retry."; \
		exit 1; \
	fi; \
	echo "✅ Using uv at $$UV_BIN"; \
	echo "📌 Pinning Python version $(PYTHON_VERSION)..."; \
	"$$UV_BIN" python pin $(PYTHON_VERSION); \
	echo "📦 Syncing dependencies (creating .venv if it doesn't exist)..."; \
	"$$UV_BIN" sync; \
	echo "🔌 Registering Jupyter kernel..."; \
	"$$UV_BIN" run python -m ipykernel install --user --name=$(KERNEL_NAME) --display-name="Python (uv)"; \
	echo "✅ Environment ready! Use 'source .venv/bin/activate' to activate."

# Add a new library to the project (replaces editing requirements.in)
# Usage: make add PKG=tensorflow
add:
	@echo "📦 Adding package $(PKG)..."
	@uv add $(PKG)
	@echo "✅ Package added and lockfile updated."

# Remove a library from the project
# Usage: make remove PKG=tensorflow
remove:
	@echo "🗑️ Removing package $(PKG)..."
	@uv remove $(PKG)
	@echo "✅ Package removed and lockfile updated."

# Generate requirements.txt (for legacy compatibility or simple deployments)
generate-requirements:
	@echo "📋 Exporting requirements.txt from uv.lock..."
	@uv export --format requirements-txt > requirements.txt
	@echo "✅ requirements.txt generated"

# Set up pre-commit hooks (Recommended to run once)
setup-hooks:
	@echo "🪝 Installing pre-commit hooks..."
	@if [ ! -d .venv ]; then make install; fi
	@echo "📦 Syncing dev dependencies required for hooks..."
	@uv sync --group dev
	@uv run --group dev pre-commit install
	@echo "🔭 Installing observatory git hooks (post-commit, post-checkout)..."
	@uv run --group dev pre-commit install --hook-type post-commit --hook-type post-checkout
	@echo "✅ Hooks installed!"

# =============================================================================
# CODE QUALITY AND LINTING
# =============================================================================

# Automatically format code with ruff
format:
	@echo "🎨 Formatting code with ruff..."
	@if [ ! -d .venv ]; then make install; fi
	@. $(VENV_DIR)/bin/activate && ruff format $(LINT_PATHS)
	@. $(VENV_DIR)/bin/activate && ruff check --select I --fix $(LINT_PATHS)
	@echo "🧹 Cleaning notebook outputs..."
	@. $(VENV_DIR)/bin/activate && nbstripout notebooks/*.ipynb 2>/dev/null || echo "⚠️  No notebooks found or nbstripout not installed"
	@echo "✅ Code formatted and notebooks cleaned!"

# Check code quality with multiple tools
lint:
	@echo "🔍 Running code quality analysis..."
	@if [ ! -d .venv ]; then make install; fi
	@echo "🚀 Ruff (fast linter)..."
	@. $(VENV_DIR)/bin/activate && ruff check $(LINT_PATHS)
	@echo " Bandit (security)..."
	@. $(VENV_DIR)/bin/activate && bandit -r src/ tests/ -f json -o security-report.json -ll -q || true
	@. $(VENV_DIR)/bin/activate && bandit -r src/ tests/ -ll || true
	@echo "✅ Quality analysis completed!"

# Check only with ruff (faster for development)
lint-fast:
	@echo "⚡ Fast analysis with ruff..."
	@if [ ! -d .venv ]; then make install; fi
	@. $(VENV_DIR)/bin/activate && ruff check $(LINT_PATHS)
	@echo "✅ Fast analysis completed!"

# Automatically fix linting issues when possible
fix:
	@echo "🔧 Fixing issues automatically..."
	@if [ ! -d .venv ]; then make install; fi
	@. $(VENV_DIR)/bin/activate && ruff check --fix $(LINT_PATHS) || echo "⚠️  Some issues remain for manual review."
	@. $(VENV_DIR)/bin/activate && ruff format $(LINT_PATHS)
	@echo "🧹 Cleaning notebook outputs..."
	@. $(VENV_DIR)/bin/activate && nbstripout notebooks/*.ipynb 2>/dev/null || echo "⚠️  No notebooks found or nbstripout not installed"
	@echo "✅ Code formatted and cleanups applied!"

# Fix issues aggressively (includes unsafe fixes)
fix-force:
	@echo "🚨 Applying aggressive fixes (unsafe)..."
	@if [ ! -d .venv ]; then make install; fi
	@. $(VENV_DIR)/bin/activate && ruff check --fix --unsafe-fixes $(LINT_PATHS) || echo "⚠️  Issues remain."
	@. $(VENV_DIR)/bin/activate && ruff format $(LINT_PATHS)
	@echo "✅ Aggressive fixes applied!"

# =============================================================================
# SYSTEM TESTING
# =============================================================================

# Run all tests with coverage
test:
	@echo "🧪 Running tests with coverage..."
	@if [ ! -d .venv ]; then make install; fi
	@echo "🎨 Running format before tests..."
	@make format
	@echo "🔧 Running fix before tests..."
	@make fix
	@. $(VENV_DIR)/bin/activate && PYTHONPATH=${PWD}/src pytest tests/ --cov=src --cov=observability --cov-report=html --cov-report=term-missing || echo "⚠️  No tests found to run"
	@echo "✅ Tests completed! See report in htmlcov/index.html"

# Run specific tests
test-unit:
	@echo "🧪 Running unit tests..."
	@if [ ! -d .venv ]; then make install; fi
	@. $(VENV_DIR)/bin/activate && PYTHONPATH=${PWD}/src pytest tests/ -v

# =============================================================================
# APPLICATION EXECUTION
# =============================================================================

# -----------------------------------------------------------------------------
# LangGraph Agent Server / Studio
# -----------------------------------------------------------------------------
# The CLI runs as a pinned, ephemeral overlay (`uv run --with`) instead of a
# locked dependency: langgraph-api needs starlette>=1.3.1 while FastAPI's locked
# starlette is 0.52.x, so locking it would move the production HTTP stack for a
# developer tool. The overlay leaves uv.lock untouched. See
# docs/adr/0010-langgraph-studio-as-a-pinned-overlay.md.
#
# Binds 127.0.0.1 and never tunnels by default; LangSmith tracing defaults off
# so no run data leaves the machine unless you opt in.
LANGGRAPH_CLI_SPEC ?= langgraph-cli[inmem]==0.4.44
STUDIO_HOST ?= 127.0.0.1
STUDIO_PORT ?= 2024
STUDIO_FLAGS ?=

# Start the LangGraph Agent Server that Studio connects to
studio:
	@if [ ! -d $(VENV_DIR) ]; then $(MAKE) install; fi
	@uv run python -m langchain_agent.interface.cli.studio_doctor --quick --host $(STUDIO_HOST) --port $(STUDIO_PORT)
	@echo "🎨 Studio: https://smith.langchain.com/studio/?baseUrl=http://$(STUDIO_HOST):$(STUDIO_PORT)"
	@LANGSMITH_TRACING=$${LANGSMITH_TRACING:-false} uv run --with "$(LANGGRAPH_CLI_SPEC)" \
		langgraph dev --host $(STUDIO_HOST) --port $(STUDIO_PORT) --no-browser $(STUDIO_FLAGS)

# Backwards-compatible alias for `make studio`
run-dev: studio

# Diagnose the Studio workflow (manifest, factory, provider, graph build, port)
studio-doctor:
	@if [ ! -d $(VENV_DIR) ]; then $(MAKE) install; fi
	@uv run python -m langchain_agent.interface.cli.studio_doctor --host $(STUDIO_HOST) --port $(STUDIO_PORT)

# Regenerate docs/architecture/agent-graphs.md from the compiled graphs
# (CHECK=1 only verifies the committed file is current)
graph-export:
	@if [ ! -d $(VENV_DIR) ]; then $(MAKE) install; fi
	@uv run python -m langchain_agent.interface.cli.graph_export $(if $(CHECK),--check,)

# -----------------------------------------------------------------------------
# Local Agent Inspector (offline, no LangSmith or Langfuse needed)
# -----------------------------------------------------------------------------
INSPECTOR_HOST ?= 127.0.0.1
INSPECTOR_PORT ?= 8765
# INSPECTOR_DIR is read from .env by both the recorder and the viewer; set it
# here (make inspector INSPECTOR_DIR=...) only to override that.
INSPECTOR_DIR_ARG = $(if $(INSPECTOR_DIR),--dir "$(INSPECTOR_DIR)",)

# Serve the inspector UI over recorded runs (INSPECTOR_ENABLED=true records them)
inspector:
	@[ -e src/langchain_agent/interface/inspector ] || { echo "ℹ️  This project was created without the 'inspector' feature. See docs/project-init.md → Optional features."; exit 1; }
	@if [ ! -d $(VENV_DIR) ]; then $(MAKE) install; fi
	@echo "🔬 Agent Inspector: http://$(INSPECTOR_HOST):$(INSPECTOR_PORT)"
	@uv run python -m langchain_agent.interface.inspector --host $(INSPECTOR_HOST) --port $(INSPECTOR_PORT) $(INSPECTOR_DIR_ARG)

# Record demonstration runs through the real graph with a scripted model
inspector-demo:
	@[ -e examples/inspector_demo.py ] || { echo "ℹ️  This project was created without the 'inspector' feature. See docs/project-init.md → Optional features."; exit 1; }
	@if [ ! -d $(VENV_DIR) ]; then $(MAKE) install; fi
	@uv run python examples/inspector_demo.py $(INSPECTOR_DIR_ARG)

# Record the runtime-skills demo (scripted model; LIVE=1 uses the provider in .env)
skills-demo:
	@[ -e examples/skills_agent.py ] || { echo "ℹ️  This project was created without the 'skills' feature. See docs/project-init.md → Optional features."; exit 1; }
	@if [ ! -d $(VENV_DIR) ]; then $(MAKE) install; fi
	@uv run python examples/skills_agent.py $(INSPECTOR_DIR_ARG) $(if $(LIVE),--live,)

# Compare eager loading with progressive skill disclosure on the skills' own cases
skills-eval:
	@[ -e examples/skills_eval.py ] || { echo "ℹ️  This project was created without the 'skills' feature. See docs/project-init.md → Optional features."; exit 1; }
	@if [ ! -d $(VENV_DIR) ]; then $(MAKE) install; fi
	@uv run python examples/skills_eval.py $(if $(LIVE),--live,) $(if $(REPEAT),--repeat $(REPEAT),) $(if $(DISTRACTORS),--distractors $(DISTRACTORS),) $(if $(ARMS),--arms $(ARMS),)

# -----------------------------------------------------------------------------
# Browser automation (opt-in: make init ... WITH=browser)
# -----------------------------------------------------------------------------
# `make check` syncs the environment exactly to the lock without extras, so the
# targets below install the `browser` extra for their own run and the gate
# stays free of Playwright. See docs/browser-automation.md.
BROWSER_FEATURE_CHECK = [ -e src/langchain_agent/infrastructure/browser ] || { echo "ℹ️  This project was created without the 'browser' feature. See docs/project-init.md → Optional features."; exit 1; }

# Install the browser extra and the Chromium build Playwright expects
browser-install:
	@$(BROWSER_FEATURE_CHECK)
	@uv sync --extra browser
	@uv run --extra browser playwright install chromium
	@echo "✅ Browser ready. Next: make browser-smoke"

# Run the browser demo against a local web app (scripted model; LIVE=1 uses .env)
browser-demo:
	@$(BROWSER_FEATURE_CHECK)
	@uv run --extra browser python examples/browser_agent.py $(if $(LIVE),--live,)

# Opt-in live smoke test: real Chromium, local web app, no credentials. Not CI.
browser-smoke:
	@$(BROWSER_FEATURE_CHECK)
	@RUN_BROWSER_LIVE=1 PYTHONPATH=${PWD}/src uv run --extra browser pytest tests/test_browser_live.py -v --no-cov

# Sign into the agent's persistent profile by hand (needs BROWSER_PROFILE_DIR)
#   make browser-login URL=https://app.example.com READY='nav[aria-label="Account"]'
browser-login:
	@$(BROWSER_FEATURE_CHECK)
	@[ -n "$(URL)" ] && [ -n "$(READY)" ] || { echo "❌ Usage: make browser-login URL=<start page> READY='<css selector shown only when signed in>'"; exit 1; }
	@uv run --extra browser python -m langchain_agent.interface.cli.browser_login --url "$(URL)" --ready '$(READY)'

# Install size, startup latency, memory and opt-in dependencies of a default
# agent, measured in fresh interpreters with the network refused.
#   make footprint [JSON=1] [REPEAT=5]
footprint:
	@if [ ! -d $(VENV_DIR) ]; then $(MAKE) install; fi
	@uv run python scripts/footprint.py $(if $(JSON),--json,) $(if $(REPEAT),--repeat $(REPEAT),)

# Start FastAPI server
run-api:
	@echo "🚀 Starting API server..."
	@if [ ! -d .venv ]; then make install; fi
	@. $(VENV_DIR)/bin/activate && PYTHONPATH=${PWD}/src uvicorn langchain_agent.interface.api.app:app --reload --host 0.0.0.0 --port 8008 --log-level debug

# Run CLI with a predefined question
run-question:
	@echo "🚀 Running a single question"
	@if [ ! -d .venv ]; then make install; fi
	@. $(VENV_DIR)/bin/activate && PYTHONPATH=${PWD}/src python -m langchain_agent.interface.cli.main --question "What is the Eiffel Tower?"

# Run a smoke test focused on Langfuse tracing
trace-smoke:
	@echo "🧪 Running Langfuse tracing smoke test..."
	@if [ ! -d .venv ]; then make install; fi
	@. $(VENV_DIR)/bin/activate && PYTHONPATH=${PWD}/src python -m langchain_agent.interface.cli.main --question "$(TRACE_SMOKE_QUESTION)"
	@echo "✅ Smoke test finished. Check traces in Langfuse."

# Start interactive CLI mode
run-interactive:
	@echo "🚀 Starting interactive CLI mode"
	@if [ ! -d .venv ]; then make install; fi
	@. $(VENV_DIR)/bin/activate && PYTHONPATH=${PWD}/src python -m langchain_agent.interface.cli.main --interactive

# =============================================================================
# DOCKER BUILD AND DEPLOYMENT
# =============================================================================

# Docker configuration variables
IMG_NAME ?= medical-agent
IMAGE_TAG ?= latest
CONTAINER_NAME ?= medical-agent-server
API_PORT ?= 8008

# Enable Docker BuildKit
export DOCKER_BUILDKIT=1

# Build API Docker image
build-api:
	@echo "🔨 Building FastAPI Docker image (using Dockerfile.api)..."
	@docker build --platform=linux/amd64 -t ${IMG_NAME}:${IMAGE_TAG} -f Dockerfile.api .
	@echo "✅ FastAPI Docker image built successfully!"

# Run Docker container
run-api-docker:
	@echo "🚀 Running Docker container..."
	@docker run --platform=linux/amd64 -e ENV=production -d -p ${API_PORT}:${API_PORT} --env-file .env ${IMG_NAME}:${IMAGE_TAG}
	@echo "✅ Docker container running at http://localhost:${API_PORT}!"

# Build without cache
build-fresh:
	@echo "🔨 Building Docker image without cache..."
	@docker build --no-cache --platform=linux/amd64 -t ${IMG_NAME}:${IMAGE_TAG} -f Dockerfile.api .
	@echo "✅ Docker image built successfully!"

# Stop Docker container
stop-docker:
	@echo "🛑 Stopping Docker container..."
	@docker stop ${CONTAINER_NAME} 2>/dev/null || true
	@docker rm ${CONTAINER_NAME} 2>/dev/null || true
	@echo "✅ Container stopped!"

# =============================================================================
# QUALITY GATE
# =============================================================================

# Read-only quality gate. Unlike `make test`, this NEVER mutates the tree, so it
# is safe to run mid-refactor and is what CI executes.
check:
	@echo "🔎 Running read-only quality gate..."
	@if [ ! -d $(VENV_DIR) ]; then $(MAKE) install; fi
	@echo "🔒 Syncing environment from uv.lock (drift guard)..."
	@uv sync --locked --exact
	@. $(VENV_DIR)/bin/activate && ruff format --check $(LINT_PATHS)
	@. $(VENV_DIR)/bin/activate && ruff check $(LINT_PATHS)
	@. $(VENV_DIR)/bin/activate && bandit -r $(BANDIT_PATHS) -ll -q
	@. $(VENV_DIR)/bin/activate && mypy
	@. $(VENV_DIR)/bin/activate && PYTHONPATH=${PWD}/src pytest tests/ --cov=src --cov=observability --cov-report=term-missing
	@echo "✅ Quality gate passed (read-only)."

# Static type checking only.
typecheck:
	@if [ ! -d $(VENV_DIR) ]; then $(MAKE) install; fi
	@. $(VENV_DIR)/bin/activate && mypy

# Full validation pipeline (read-only): quality gate + harness drift gate +
# docs-coverage gate. CI must verify, not mutate — use `make fix`/`make format`
# locally instead.
ci:
	@echo "🚀 Running full CI pipeline (read-only)..."
	@$(MAKE) check
	@$(MAKE) check-sync
	@$(MAKE) check-docs-coverage
	@echo "✅ CI pipeline completed successfully!"

# =============================================================================
# AI HARNESS — SKILLS, AGENTS AND ADAPTERS
# =============================================================================
#
# Everything below is projected from the governed source of truth by the
# skills_sync engine, driven by adapters/registry.toml. Adding a new AI tool is
# one [[tool]] entry plus a Jinja2 template — no Makefile change required.

# Generate the Claude Code native skill layout.
setup-claude-skills:
	@$(SKILLS_SYNC) link --tool claude

# Generate the OpenCode native skill layout.
setup-opencode-skills:
	@$(SKILLS_SYNC) link --tool opencode

# Generate the Antigravity native skill layout (copies, not symlinks).
setup-antigravity-skills:
	@$(SKILLS_SYNC) link --tool antigravity

# Generate the Codex native skill layout.
setup-codex-skills:
	@$(SKILLS_SYNC) link --tool codex

# Project .github/agents into every tool's native subagent format.
sync-agents:
	@$(SKILLS_SYNC) agents

# Re-render the managed region of every tool adapter (CLAUDE.md, AGENTS.md, ...).
render-adapters:
	@$(SKILLS_SYNC) render

# One-shot: ingest external skills, link native views, render adapters, sync agents.
sync-skills:
	@$(SKILLS_SYNC) sync

# Drift gate: fail if any generated native view or adapter is out of date.
check-sync:
	@$(SKILLS_SYNC) check

# Docs-coverage gate: changes under src/ or tests/ must ship with at least one
# updated file under docs/. Same rule the PR workflow enforces; the logic lives
# here once so a green local `make ci` means a green CI. Diffs
# merge-base(DOCS_BASE_REF, HEAD) against the working tree, so uncommitted
# changes count too. Skips (with a warning) when DOCS_BASE_REF cannot be
# resolved, e.g. a clone with no origin remote.
DOCS_BASE_REF ?= origin/develop

check-docs-coverage:
	@if ! git rev-parse --verify --quiet "$(DOCS_BASE_REF)" >/dev/null; then \
		echo "⚠️  Docs-coverage gate skipped: base ref '$(DOCS_BASE_REF)' not found."; \
	else \
		BASE=$$(git merge-base "$(DOCS_BASE_REF)" HEAD 2>/dev/null || echo "$(DOCS_BASE_REF)"); \
		CHANGED_FILES=$$(git diff --name-only "$$BASE"); \
		if echo "$$CHANGED_FILES" | grep -qE '^(src/|tests/)'; then \
			if ! echo "$$CHANGED_FILES" | grep -qE '^docs/'; then \
				echo "❌ Changes in src/tests require at least one updated file in docs/."; \
				exit 1; \
			fi; \
		fi; \
		echo "✅ Docs-coverage gate passed."; \
	fi

# Remove all external skills and related metadata to reset template state.
purge-external-skills:
	@$(SKILLS_SYNC) purge

# =============================================================================
# TEMPLATE LIFECYCLE
# =============================================================================
#
# This repository is a downstream consumer of the governance template
# $(TEMPLATE_REPO). `make template-sync` pulls ONLY the governance layer from a
# release tag, re-applies this project's package name, regenerates every
# adapter, and stamps .template-version. It never touches src/, tests/ or the
# Makefile. See docs/template-sync.md.

# Bootstrap a fresh clone of this template as a new project.
#   make init NAME=my_project
init:
	@[ -n "$(NAME)" ] || { echo "❌ Usage: make init NAME=my_project [TYPE=reflection|tool_loop|minimal] [WITH=inspector,skills,browser]"; exit 1; }
	@python3 scripts/init_project.py --name "$(NAME)" --type "$(or $(TYPE),reflection)" --with "$(WITH)"
	@$(MAKE) install
	@# Renaming the package changes line lengths, so the formatter re-wraps
	@# imports; without this step the `make ci` below fails its own format check.
	@$(MAKE) format
	@$(MAKE) setup-hooks
	@$(MAKE) sync-skills
	@$(MAKE) template-remote-setup
	@$(MAKE) ci
	@echo ""
	@echo "✅ Project '$(NAME)' initialized as a '$(or $(TYPE),reflection)' agent."
	@echo ""
	@echo "Delivery telemetry is wired (git + Claude Code hooks). To check it:"
	@echo "  make observability-doctor  Confirm capture is wired (no local stack needed)"
	@echo "  Set OBSERVABILITY_ENDPOINT in .env to the central Observatory."
	@echo ""
	@echo "Review the diff and commit."

# Add or update the git remote pointing at the governance template.
#   make template-remote-setup TEMPLATE_REPO=git@github.com:org/your-template.git
template-remote-setup:
	@set -e; \
	echo "🔗 Configuring template remote '$(TEMPLATE_REMOTE)'..."; \
	if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then \
		echo "❌ This directory is not a git repository."; \
		exit 1; \
	fi; \
	if git remote get-url $(TEMPLATE_REMOTE) >/dev/null 2>&1; then \
		echo "ℹ️  Remote '$(TEMPLATE_REMOTE)' already exists. Updating URL..."; \
		git remote set-url $(TEMPLATE_REMOTE) $(TEMPLATE_REPO); \
	else \
		echo "➕ Adding remote '$(TEMPLATE_REMOTE)'..."; \
		git remote add $(TEMPLATE_REMOTE) $(TEMPLATE_REPO); \
	fi; \
	echo "✅ Template remote configured:"; \
	git remote -v | grep '^$(TEMPLATE_REMOTE)	' || true

# Selective governance sync from a template release tag.
#   make template-sync                  # latest v* tag, all tools
#   make template-sync REF=v0.4.0
#   make template-sync PREVIEW=1        # show the incoming diff, write nothing
#   make template-sync TOOL=opencode
template-sync:
	@uv run python scripts/template_sync.py \
		$(if $(REF),--ref $(REF),) \
		$(if $(TOOL),--tool $(TOOL),) \
		$(if $(REMOTE),--remote $(REMOTE),) \
		$(if $(BRANCH),--branch $(BRANCH),) \
		$(if $(PREVIEW),--preview,)

# Show the commits waiting on the template branch (whole-repo view).
template-sync-preview:
	@set -e; \
	echo "📥 Fetching updates from $(TEMPLATE_REMOTE)..."; \
	git fetch $(TEMPLATE_REMOTE); \
	echo "📊 Incoming commits from $(TEMPLATE_REMOTE)/$(TEMPLATE_BRANCH):"; \
	if git rev-list --count HEAD..$(TEMPLATE_REMOTE)/$(TEMPLATE_BRANCH) >/dev/null 2>&1; then \
		count="$$(git rev-list --count HEAD..$(TEMPLATE_REMOTE)/$(TEMPLATE_BRANCH))"; \
		echo "   $$count commit(s) ahead in template branch."; \
		git --no-pager log --oneline --decorate --graph HEAD..$(TEMPLATE_REMOTE)/$(TEMPLATE_BRANCH) | head -n 30 || true; \
	else \
		echo "⚠️  Could not compare branches. Verify remote/branch names."; \
	fi

# Whole-repo sync via merge. Prefer `make template-sync` (selective) instead.
template-sync-merge:
	@set -e; \
	echo "🧭 Checking working tree status..."; \
	if [ -n "$$(git status --porcelain)" ]; then \
		echo "❌ Working tree is not clean. Commit or stash before syncing."; \
		exit 1; \
	fi; \
	git fetch $(TEMPLATE_REMOTE); \
	echo "🔀 Merging $(TEMPLATE_REMOTE)/$(TEMPLATE_BRANCH) into $$(git branch --show-current)..."; \
	git merge --no-ff $(TEMPLATE_REMOTE)/$(TEMPLATE_BRANCH) || { \
		echo "⚠️  Merge conflicts detected. Resolve them and continue with 'git commit'."; \
		echo "   Tip: git status && git diff --name-only --diff-filter=U"; \
		exit 1; \
	}; \
	echo "✅ Template merge completed."

# Whole-repo sync via rebase. Prefer `make template-sync` (selective) instead.
template-sync-rebase:
	@set -e; \
	echo "🧭 Checking working tree status..."; \
	if [ -n "$$(git status --porcelain)" ]; then \
		echo "❌ Working tree is not clean. Commit or stash before syncing."; \
		exit 1; \
	fi; \
	git fetch $(TEMPLATE_REMOTE); \
	echo "🧬 Rebasing $$(git branch --show-current) onto $(TEMPLATE_REMOTE)/$(TEMPLATE_BRANCH)..."; \
	git rebase $(TEMPLATE_REMOTE)/$(TEMPLATE_BRANCH) || { \
		echo "⚠️  Rebase conflicts detected. Resolve and continue with 'git rebase --continue'."; \
		echo "   If needed: git rebase --abort"; \
		exit 1; \
	}; \
	echo "✅ Template rebase completed."

# =============================================================================
# LOCAL AI RUNTIMES
# =============================================================================

# Inspect the available toolbelt: CLIs, MCP servers and local service endpoints.
toolbelt-doctor:
	@python3 scripts/toolbelt_doctor.py

# Launch OpenCode with this project's .env loaded.
opencode:
	@command -v opencode >/dev/null 2>&1 || { echo "❌ opencode not found. Install: brew install anomalyco/tap/opencode"; exit 1; }
	@[ -f .env ] || echo "⚠️  no .env found — copy .env.example to .env and edit (or use 'opencode auth login' / the /models picker)."
	@if [ ! -d "$$HOME/.config/opencode/node_modules/opencode-conductor-plugin" ]; then \
	  echo "🔌 Installing opencode-conductor-plugin..."; \
	  npm install --prefix "$$HOME/.config/opencode" opencode-conductor-plugin; \
	fi
	@set -a; [ -f .env ] && . ./.env; set +a; opencode

# Check reachability of the configured local model runtimes.
opencode-doctor:
	@set -a; [ -f .env ] && . ./.env; set +a; \
	if command -v opencode >/dev/null 2>&1; then echo "✅ opencode: $$(opencode --version 2>/dev/null || echo installed)"; \
	else echo "❌ opencode not installed (brew install anomalyco/tap/opencode)"; fi; \
	for pair in "Ollama=$$OLLAMA_BASE_URL" "LM_Studio=$$LMSTUDIO_BASE_URL"; do \
	  name=$${pair%%=*}; url=$${pair#*=}; \
	  if [ -z "$$url" ]; then echo "–  $$name: not configured in .env"; continue; fi; \
	  if curl -fsS --max-time 4 "$$url/models" >/dev/null 2>&1; then echo "✅ $$name reachable: $$url"; \
	  else echo "❌ $$name unreachable: $$url (is the host up and the server listening?)"; fi; \
	done; \
	if [ -n "$$GATEWAY_BASE_URL" ]; then \
	  if curl -fsS --max-time 4 "$$GATEWAY_BASE_URL/models" -H "Authorization: Bearer $$GATEWAY_TOKEN" >/dev/null 2>&1; then echo "✅ AI Gateway reachable: $$GATEWAY_BASE_URL"; \
	  else echo "❌ AI Gateway unreachable: $$GATEWAY_BASE_URL (is 'docker compose up' running on :4000 and GATEWAY_TOKEN correct?)"; fi; \
	else echo "–  AI Gateway: GATEWAY_BASE_URL not set in .env (using direct ollama/lmstudio providers)"; fi

# Run the opt-in live checks against a reachable LM Studio server.
test-lmstudio:
	@set -a; [ -f .env ] && . ./.env; set +a; \
	LMSTUDIO_LIVE_TESTS=1 PYTHONPATH=$(PWD)/src \
	  uv run pytest tests/test_lmstudio_live.py -v -m integration

# List the model ids an LM Studio server is actually serving.
lmstudio-doctor:
	@set -a; [ -f .env ] && . ./.env; set +a; \
	url=$${LMSTUDIO_BASE_URL:-http://localhost:1234/v1}; \
	echo "🔎 $$url/models"; \
	body=$$(curl -fsS --max-time 4 "$$url/models" 2>/dev/null) || { \
	  echo "❌ unreachable (is LM Studio's server started and reachable from here?)"; exit 1; }; \
	echo "$$body" | python3 -c "import json,sys; d=json.load(sys.stdin); ids=[m['id'] for m in d.get('data',[])]; print('\n'.join('  '+i for i in ids) or '  (no models loaded)'); print(); print('Set one of these as MODEL_NAME.')"

# =============================================================================
# DOCKER COMPOSE COMMANDS
# =============================================================================

# Start all services with docker-compose
dc-up:
	@echo "🚀 Starting all services..."
	@docker compose up -d
	@echo "✅ Services started!"
	@echo "  📖 API: http://localhost:8008"
	@echo "  📘 API Docs: http://localhost:8008/docs"
	@echo "  🌐 Open WebUI: http://localhost:3001"

# Stop all services
dc-down:
	@echo "🛑 Stopping all services..."
	@docker compose down
	@echo "✅ Services stopped!"

# Rebuild and restart API container (use after adding dependencies)
dc-rebuild:
	@echo "🔨 Rebuilding API container with fresh dependencies..."
	@docker compose build --no-cache api
	@docker compose up -d api --force-recreate
	@echo "✅ API container rebuilt and restarted!"

# View API logs
dc-logs:
	@docker compose logs -f api

# Full reset: stop, remove volumes, rebuild from scratch
dc-reset:
	@echo "🔄 Full reset of docker-compose environment..."
	@docker compose down -v
	@docker compose build --no-cache
	@docker compose up -d
	@echo "✅ Environment fully reset!"

# -----------------------------------------------------------------------------
# Agent network: several agents from one image, on one Docker network.
# Kept in its own compose file so `make dc-up` keeps meaning the single-agent
# development stack. See docs/agent-network.md.
# -----------------------------------------------------------------------------
AGENTS_COMPOSE ?= docker-compose.agents.yml

# Build and start the agent network
dc-agents-up:
	@echo "🕸  Starting the agent network..."
	@docker compose -f $(AGENTS_COMPOSE) up -d --build
	@echo "✅ Agent network started. Waiting for health checks:"
	@docker compose -f $(AGENTS_COMPOSE) ps
	@echo "  🤖 trello-agent:      http://localhost:8011/capabilities"
	@echo "  🤖 github-agent:      http://localhost:8012/capabilities"
	@echo "  🤖 coordinator-agent: http://localhost:8010/capabilities"

# Stop the agent network
dc-agents-down:
	@echo "🛑 Stopping the agent network..."
	@docker compose -f $(AGENTS_COMPOSE) down
	@echo "✅ Agent network stopped!"

# Follow every agent's logs
dc-agents-logs:
	@docker compose -f $(AGENTS_COMPOSE) logs -f

# =============================================================================
# ENGINEERING TELEMETRY EMITTER (Engineering Delivery Observatory client)
# =============================================================================
#
# This repository only *emits* delivery telemetry — aggregate git evidence,
# local verification outcomes and AI-session observations — to a central
# Engineering Delivery Observatory (the `ai-gateway`). There is no collector,
# database or dashboard here. Not the agent's runtime either: Langfuse covers
# that plane. See docs/engineering-delivery-observatory.md.
#
#   make setup-hooks            # automatic capture: git + Claude Code hooks
#   make observability-doctor   # is the emitter wired up?
#
# After that, work normally. Work units are derived from branches by the hooks;
# the `work-*` targets below are a fallback for what git cannot infer (a task
# id, closing before a squash merge).
#
# Local state lives in .observability/ (git-ignored, ephemeral). Nothing
# analytical is stored on this machine.

OBSERVABILITY_CLI = uv run python -m observability.client.cli
VERIFY_COMMAND ?= make check

# Declare a work unit (fallback).
#   make work-start TASK=ABC-123 [TOOL=claude] [MODEL=opus-5] [ISSUE=42] [FORCE=1]
# On a feature branch this enriches the unit the snapshot already derives; it
# does not create a second one.
work-start:
	@$(OBSERVABILITY_CLI) start \
		$(if $(TOOL),--tool $(TOOL),) \
		$(if $(TASK),--task $(TASK),) \
		$(if $(ISSUE),--issue $(ISSUE),) \
		$(if $(MODEL),--model $(MODEL),) \
		$(if $(FORCE),--force,)

# Show the open work unit, if any.
work-status:
	@$(OBSERVABILITY_CLI) status

# Run local verification and record the attempt and its outcome.
#   make work-verify [VERIFY_COMMAND="make test"]
# Exits with the verification command's own status, so this can stand in front
# of `make check` without changing what a failing check means.
work-verify:
	@$(OBSERVABILITY_CLI) verify --command "$(VERIFY_COMMAND)"

# Record a verification outcome without running anything.
#   make work-verify-record RESULT=passed|failed
work-verify-record:
	@[ -n "$(RESULT)" ] || { echo "❌ Usage: make work-verify-record RESULT=passed|failed"; exit 1; }
	@$(OBSERVABILITY_CLI) verify --result $(RESULT)

# Close the work unit and derive aggregate change size from git.
work-end:
	@$(OBSERVABILITY_CLI) end

# Drop the work unit. Abandonment is recorded, not erased — it is a signal.
work-abandon:
	@$(OBSERVABILITY_CLI) abandon

# Send aggregate git evidence for the current branch. Normally driven by the
# git and Claude Code hooks; this target is for a manual nudge.
observability-snapshot:
	@$(OBSERVABILITY_CLI) snapshot $(if $(FORCE),--force,)

# Is the emitter wired up here? Checks the client and the hooks; a backend that
# is down is reported as a warning, never as an error.
observability-doctor:
	@[ -x .venv/bin/python ] \
		|| { echo "❌ project venv missing (run: make install)"; exit 1; }
	@$(OBSERVABILITY_CLI) doctor

# Show help information about available commands
help:
	@echo "🤖 LangChain Agent Template - Available Commands:"
	@echo ""
	@echo "Development Setup:"
	@echo "  make install              Set up virtual environment and dependencies"
	@echo "  make setup-hooks          Set up pre-commit hooks"
	@echo "  make generate-requirements Generate requirements.txt from current environment"
	@echo "  make init NAME=my_project Bootstrap a new project from this template"
	@echo ""
	@echo "Code Quality:"
	@echo "  make format               Automatically format code (ruff format + imports)"
	@echo "  make lint                 Full quality analysis (ruff + bandit)"
	@echo "  make lint-fast            Fast analysis with ruff only"
	@echo "  make fix                  Automatically fix issues (ruff check + format)"
	@echo "  make typecheck            Static type checking (mypy)"
	@echo "  make check                Read-only quality gate (what CI runs)"
	@echo "  make ci                   check + harness drift gate + docs-coverage gate"
	@echo "  make check-docs-coverage  Fail if src/tests changed without a docs/ update"
	@echo ""
	@echo "Testing:"
	@echo "  make test                 Run all tests with coverage"
	@echo "  make test-unit            Run unit tests only"
	@echo ""
	@echo "AI Harness:"
	@echo "  make sync-skills          Regenerate every tool's native skills + adapters"
	@echo "  make sync-agents          Project .github/agents into native subagents"
	@echo "  make render-adapters      Re-render CLAUDE.md / AGENTS.md / OPENCODE.md / ..."
	@echo "  make check-sync           Fail if any generated view drifted"
	@echo "  make purge-external-skills Reset external skills state"
	@echo "  make opencode             Launch OpenCode with this project's .env"
	@echo "  make opencode-doctor      Check local model runtime reachability"
	@echo "  make lmstudio-doctor      List the model ids LM Studio is serving"
	@echo "  make test-lmstudio        Run the opt-in live LM Studio checks"
	@echo ""
	@echo "Template Lifecycle:"
	@echo "  make template-remote-setup Configure the upstream template remote"
	@echo "  make template-sync        Adopt the latest upstream governance release"
	@echo "  make template-sync PREVIEW=1  Show the incoming governance diff only"
	@echo ""
	@echo "Application Execution (Local):"
	@echo "  make studio              Start the LangGraph Agent Server for Studio"
	@echo "  make run-dev             Alias for make studio"
	@echo "  make studio-doctor       Diagnose the Studio workflow"
	@echo "  make graph-export        Regenerate graph diagrams (CHECK=1 verifies)"
	@echo "  make inspector           Local Agent Inspector UI (offline)"
	@echo "  make inspector-demo      Record demo runs for the inspector"
	@echo "  make skills-demo         Record the runtime-skills demo (LIVE=1 for a real model)"
	@echo "  make skills-eval         Traditional vs eager/explicit/progressive skills (LIVE=1 REPEAT=n DISTRACTORS=n)"
	@echo "  make browser-install     Install the browser extra and Chromium (WITH=browser projects)"
	@echo "  make browser-demo        Agent reads a local web app in a real browser (LIVE=1 for a real model)"
	@echo "  make browser-smoke       Opt-in live browser smoke test (local app, no credentials, not CI)"
	@echo "  make browser-login       Sign into the agent's browser profile by hand (URL=... READY=...)"
	@echo "  make footprint           Install size, startup time and memory of a default agent"
	@echo "  make run-api             Start FastAPI server"
	@echo "  make run-question        Ask the agent a single predefined question"
	@echo "  make trace-smoke         Run one question to generate a Langfuse trace"
	@echo "  make run-interactive     Start interactive CLI mode"
	@echo ""
	@echo "Docker:"
	@echo "  make build-api           Build API Docker image"
	@echo "  make build-fresh         Build without cache"
	@echo "  make run-api-docker      Run API in Docker container"
	@echo "  make stop-docker         Stop Docker container"
	@echo ""
	@echo "Docker Compose:"
	@echo "  make dc-up               Start API + Open WebUI"
	@echo "  make dc-down             Stop compose services"
	@echo "  make dc-rebuild          Rebuild and restart API service"
	@echo "  make dc-logs             Follow API service logs"
	@echo "  make dc-reset            Reset compose stack and volumes"
	@echo ""
	@echo "Agent network (several agents, one image):"
	@echo "  make dc-agents-up        Start the agent network"
	@echo "  make dc-agents-down      Stop the agent network"
	@echo "  make dc-agents-logs      Follow every agent's logs"
	@echo ""
	@echo "Engineering telemetry emitter (delivery telemetry):"
	@echo "  make observability-doctor Check that automatic capture is wired up"
	@echo "  make observability-snapshot Send git evidence for this branch now"
	@echo "  make work-status         What is being observed on this branch"
	@echo "  make work-start TASK=ABC-123"
	@echo "                           Declare a work unit (fallback)"
	@echo "  make work-verify         Run local verification and record the attempt"
	@echo "  make work-end            Close the work unit (fallback)"
	@echo ""
	@echo "Service URLs:"
	@echo "  🚀 FastAPI: http://localhost:8008"
	@echo "  📖 API Documentation: http://localhost:8008/docs"
	@echo "  🔍 Agent Discovery: http://localhost:8008/.well-known/agent.json"
	@echo "  🎨 Agent Server (Studio): http://127.0.0.1:2024"
	@echo "  🔬 Agent Inspector: http://127.0.0.1:8765"
	@echo ""
	@echo "Utilities:"
	@echo "  make help                Show this help message"
	@echo "  make clean               Clean cache and generated files"
	@echo ""

# Clean generated files and cache
clean:
	@echo "🧹 Cleaning..."
	@rm -rf __pycache__ .pytest_cache htmlcov .coverage .mypy_cache .ruff_cache
	@rm -f security-report.json
	@find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
	@find . -type f -name "*.pyc" -delete 2>/dev/null || true
	@echo "✅ Cleanup completed!"

# Set help as default goal
.DEFAULT_GOAL := help

# Declare phony targets
.PHONY: install add remove generate-requirements setup-hooks \
	format lint lint-fast fix fix-force \
	test test-unit check typecheck ci check-docs-coverage \
	run-dev studio studio-doctor graph-export inspector inspector-demo skills-demo skills-eval footprint \
	browser-install browser-demo browser-smoke browser-login \
	run-api run-question trace-smoke run-interactive \
	build-api run-api-docker build-fresh stop-docker \
	dc-up dc-down dc-rebuild dc-logs dc-reset \
	dc-agents-up dc-agents-down dc-agents-logs \
	work-start work-status work-verify work-verify-record work-end work-abandon \
	observability-snapshot observability-doctor \
	setup-claude-skills setup-opencode-skills setup-antigravity-skills setup-codex-skills \
	sync-agents render-adapters sync-skills check-sync purge-external-skills \
	init template-remote-setup template-sync template-sync-preview \
	template-sync-merge template-sync-rebase \
	opencode opencode-doctor lmstudio-doctor test-lmstudio toolbelt-doctor \
	help clean
