# Everyday commands for the new app (backend/ + frontend/). `make help` lists them.
# The current Flask site keeps its own runner: run_local.py (see README).

.DEFAULT_GOAL := help
SHELL := /bin/bash
FRONTEND := frontend

# Admin commands (staff, owner-link, reset-link, reset-tour, tenant, operator-login) take ENV=local (default),
# ENV=staging or ENV=production. Both are reached through the Cloud SQL Auth Proxy, signed in as
# your Google account (gcloud auth application-default login, once) acting as
# that environment's deploy identity, the schema's
# owner (see docs/infrastructure.md). No database password exists anywhere.
ENV ?= local
INSTANCE := arq-proj:us-east1:arqproj-db
REMOTE_PORT := 5433
DEPLOY_ACCOUNT = portal-$(ENV)-deploy@arq-proj.iam.gserviceaccount.com
REMOTE_URL = postgresql+psycopg://portal-$(ENV)-deploy%40arq-proj.iam@127.0.0.1:$(REMOTE_PORT)/arqproj_$(ENV)
# Each environment's file bucket (A50; docs/infrastructure.md, "File buckets").
FILES_BUCKET_staging = arq-proj-portal-staging-files
FILES_BUCKET_production = arq-proj-portal-files

define on_database
	@if [ "$(ENV)" = "local" ]; then $(1); \
	elif [ "$(ENV)" = "staging" ] || [ "$(ENV)" = "production" ]; then \
	  command -v cloud-sql-proxy >/dev/null || { echo "Needs the proxy: brew install cloud-sql-proxy"; exit 2; }; \
	  log="$${TMPDIR:-/tmp}/cloud-sql-proxy-$(ENV).log"; \
	  test -f ~/.config/gcloud/application_default_credentials.json || { echo "Once per machine: gcloud auth application-default login"; exit 2; }; \
	  cloud-sql-proxy --auto-iam-authn --impersonate-service-account=$(DEPLOY_ACCOUNT) \
	    --port $(REMOTE_PORT) $(INSTANCE) >"$$log" 2>&1 & proxy=$$!; \
	  trap "kill $$proxy 2>/dev/null" EXIT; \
	  for i in $$(seq 40); do nc -z 127.0.0.1 $(REMOTE_PORT) 2>/dev/null && break; sleep 0.25; done; \
	  nc -z 127.0.0.1 $(REMOTE_PORT) >/dev/null 2>&1 || { echo "Could not reach the $(ENV) database:"; cat "$$log"; exit 1; }; \
	  MIGRATION_DATABASE_URL="$(REMOTE_URL)" $(1); \
	else echo "ENV must be local, staging or production"; exit 2; fi
endef

.PHONY: help setup seed dev serve build api-types test e2e screenshots lint format migrate migrate-storage thumbnails staff owner-link reset-link reset-tour tenant tenant-host operator-login alerts

help: ## List the commands
	@grep -E '^[a-z0-9-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-10s %s\n", $$1, $$2}'

setup: ## Once (and after pulling): packages, local databases, migrations, access, test offices
	uv sync
	cd $(FRONTEND) && npm ci
	uv run python -m backend.commands.local_db setup
	uv run alembic -c backend/alembic.ini upgrade head
	uv run python -m backend.commands.provision
	uv run python -m backend.commands.seed
	$(MAKE) api-types

seed: ## Test offices, projects and their owners' logins (safe to repeat; restores the passwords)
	uv run python -m backend.commands.seed

dev: api-types ## Backend + staff app with live reload → http://alinea.localhost:5173/painel
	@trap 'kill 0' EXIT; \
	uv run uvicorn backend.app:create_app --factory --reload --port 8000 & \
	(cd $(FRONTEND) && npm run dev) & \
	wait

serve: build ## The built app, as deployed → http://alinea.localhost:8000/painel
	LOCAL_SITE_PORT=8000 uv run uvicorn backend.app:create_app --factory --port 8000

build: ## Build the staff app into frontend/dist
	cd $(FRONTEND) && npm run build

api-types: ## Regenerate the staff app's API types from the backend
	uv run python -m backend.commands.openapi $(FRONTEND)/src/api/openapi.json
	cd $(FRONTEND) && npm run api-types

test: ## All fast tests: backend, staff app, and API types up to date
	uv run pytest -q
	cd $(FRONTEND) && npm run api-types:check && npm run typecheck && npm test

e2e: build ## Browser tests against the built app on a fresh local database
	cd $(FRONTEND) && npm run test:e2e

screenshots: build ## Staff app screenshots; with PR=<n>, published for that PR's description
	cd $(FRONTEND) && rm -rf screenshots && npm run screenshots
	@if [ -z "$(PR)" ]; then echo "Saved in $(FRONTEND)/screenshots (add PR=<n> to publish)"; exit 0; fi; \
	dir=$$(mktemp -d); \
	if git ls-remote --exit-code --heads origin screenshots >/dev/null 2>&1; then \
	  git fetch -q origin screenshots && git worktree add -q -B screenshots "$$dir" origin/screenshots; \
	else git worktree add -q --orphan -b screenshots "$$dir"; fi; \
	rm -rf "$$dir/pr-$(PR)" && mkdir -p "$$dir/pr-$(PR)" && cp $(FRONTEND)/screenshots/*.png "$$dir/pr-$(PR)/" && \
	git -C "$$dir" add "pr-$(PR)" && git -C "$$dir" commit -q -m "Screenshots for PR #$(PR)" && \
	git -C "$$dir" push -q origin screenshots; \
	git worktree remove --force "$$dir"; \
	echo; echo "## Screenshots"; echo; echo "| Screen | Desktop | Phone |"; echo "| --- | --- | --- |"; \
	for desktop in $(FRONTEND)/screenshots/*-desktop*.png; do \
	  name=$$(basename "$$desktop"); phone=$${name/desktop/phone}; \
	  url="https://github.com/fabiogelbcke/arqproj/blob/screenshots/pr-$(PR)"; \
	  echo "| $${name%.png} | <img src=\"$$url/$$name?raw=true\" width=\"420\"> | <img src=\"$$url/$$phone?raw=true\" width=\"160\"> |"; \
	done

lint: ## Code style checks
	uv run ruff check backend
	uv run ruff format --check backend
	cd $(FRONTEND) && npm run typecheck
	cd $(FRONTEND) && npm run lint

format: ## Fix Python formatting
	uv run ruff format backend

migrate: ## Apply new migrations to the local dev database
	uv run alembic -c backend/alembic.ini upgrade head

staff: ## Staff account + invite link: make staff TENANT=alinea EMAIL=you@x.com NAME=You [ROLE=owner] [ENV=staging|production]
	@test -n "$(TENANT)" -a -n "$(EMAIL)" -a -n "$(NAME)" || { echo "Usage: make staff TENANT=alinea EMAIL=you@x.com NAME=You [ROLE=owner] [ENV=staging|production]"; exit 2; }
	$(call on_database,uv run python -m backend.commands.staff add --tenant "$(TENANT)" --email "$(EMAIL)" --name "$(NAME)" --role "$(or $(ROLE),member)")

migrate-storage: ## Report what moving an office's files to Unio's bucket would make (COPY=1: copy them, writing the tables): make migrate-storage TENANT=alinea [COPY=1] [ENV=staging|production]
	@test -n "$(TENANT)" || { echo "Usage: make migrate-storage TENANT=alinea [COPY=1] [ENV=staging|production]"; exit 2; }
	$(call on_database,FILES_BUCKET=$(or $(FILES_BUCKET_$(ENV)),$(FILES_BUCKET)) uv run python -m backend.commands.migrate_storage "$(TENANT)" $(if $(COPY),--copy,--dry-run))

thumbnails: ## Small images of an office's files in Unio's bucket, once copied: make thumbnails TENANT=alinea [ENV=staging|production]
	@test -n "$(TENANT)" || { echo "Usage: make thumbnails TENANT=alinea [ENV=staging|production]"; exit 2; }
	$(call on_database,FILES_BUCKET=$(or $(FILES_BUCKET_$(ENV)),$(FILES_BUCKET)) uv run python -m backend.commands.make_thumbnails "$(TENANT)")

owner-link: ## One-time owner signup: make owner-link TENANT=alinea [DAYS=7] [ENV=staging|production]
	@test -n "$(TENANT)" || { echo "Usage: make owner-link TENANT=alinea [DAYS=7] [ENV=staging|production]"; exit 2; }
	$(call on_database,uv run python -m backend.commands.staff owner-link --tenant "$(TENANT)" --days "$(or $(DAYS),7)")

reset-tour: ## Show the project page's tour again: make reset-tour TENANT=alinea EMAIL=you@x.com [ENV=staging]
	@test -n "$(TENANT)" -a -n "$(EMAIL)" || { echo "Usage: make reset-tour TENANT=alinea EMAIL=you@x.com [ENV=staging]"; exit 2; }
	$(call on_database,uv run python -m backend.commands.staff reset-tour --tenant "$(TENANT)" --email "$(EMAIL)")

reset-link: ## New password link: make reset-link TENANT=alinea EMAIL=you@x.com [ENV=staging|production]
	@test -n "$(TENANT)" -a -n "$(EMAIL)" || { echo "Usage: make reset-link TENANT=alinea EMAIL=you@x.com [ENV=staging|production]"; exit 2; }
	$(call on_database,uv run python -m backend.commands.staff reset-link --tenant "$(TENANT)" --email "$(EMAIL)")

tenant: ## New office: make tenant SLUG=alinea NAME="ALINEA ARQUITETOS" HOST=address [ENV=staging|production]
	@test -n "$(SLUG)" -a -n "$(NAME)" -a -n "$(HOST)" || { echo "Usage: make tenant SLUG=alinea NAME=\"Office name\" HOST=address [ENV=staging|production]"; exit 2; }
	$(call on_database,uv run python -m backend.commands.tenants add --slug "$(SLUG)" --name "$(NAME)" --host "$(HOST)")

tenant-host: ## Another address for an office: make tenant-host SLUG=alinea HOST=address [PRIMARY=1] [ENV=staging|production]
	@test -n "$(SLUG)" -a -n "$(HOST)" || { echo "Usage: make tenant-host SLUG=alinea HOST=address [PRIMARY=1] [ENV=staging|production]"; exit 2; }
	$(call on_database,uv run python -m backend.commands.tenants add-host --slug "$(SLUG)" --host "$(HOST)" $(if $(PRIMARY),--primary))

operator-login: ## Give the admin actions' login its access (A38): make operator-login ENV=staging|production
	@test "$(ENV)" != "local" || { echo "Locally: see README, Operator dashboard locally"; exit 2; }
	$(call on_database,uv run python -m backend.commands.provision_operator --login "portal-$(ENV)-operator@arq-proj.iam")

alerts: ## The live site's email alerts (deploy/production/monitoring): make alerts EMAIL=you@x.com
	@test -n "$(EMAIL)" || { echo "Usage: make alerts EMAIL=you@x.com"; exit 2; }
	uv run python -m backend.commands.monitoring --email "$(EMAIL)"
