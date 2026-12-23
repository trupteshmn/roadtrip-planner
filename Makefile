.PHONY: install lint test eval-live run-web tf-init tf-plan tf-apply deploy-cloudrun deploy-agent-engine

PYTHON ?= .venv/bin/python
PYTEST ?= .venv/bin/pytest
RUFF ?= .venv/bin/ruff
ADK ?= .venv/bin/adk

PROJECT_ID ?= $(GOOGLE_CLOUD_PROJECT)
REGION ?= us-central1
SERVICE_NAME ?= roadtrip-planner-agent
REPO_NAME ?= roadtrip-planner
IMAGE_URI ?= $(REGION)-docker.pkg.dev/$(PROJECT_ID)/$(REPO_NAME)/$(SERVICE_NAME):latest

install:
	uv sync --extra dev

lint:
	$(RUFF) check roadtrip_planner server.py tests scripts

test:
	$(PYTEST) -v

eval-live:
	$(ADK) eval roadtrip_planner evals/roadtrip_golden.evalset.json --config_file_path=evals/test_config.json --print_detailed_results

run-web:
	$(ADK) web . --port 8080

tf-init:
	terraform -chdir=terraform init

tf-plan:
	terraform -chdir=terraform plan -var-file=terraform.tfvars

tf-apply:
	terraform -chdir=terraform apply -var-file=terraform.tfvars

build-image:
	gcloud builds submit --project=$(PROJECT_ID) --tag=$(IMAGE_URI) .

deploy-cloudrun: build-image
	terraform -chdir=terraform apply -auto-approve \
		-var-file=terraform.tfvars \
		-var="deploy_cloud_run=true" \
		-var="container_image=$(IMAGE_URI)"

deploy-agent-engine:
	$(PYTHON) scripts/deploy_agent_engine.py
