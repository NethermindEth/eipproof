PY ?= .venv/bin/python
PORT ?= 8765
ARGS ?=
API ?= https://nethermindeth.github.io/eipproof/api
PREV ?=
PREV_ARG = $(if $(PREV),--prev "$(PREV)")
PREVIEW ?= /tmp/eipproof-digest.txt
PAYLOAD ?= /tmp/eipproof-digest-payload.json

.PHONY: help venv test golden check build offline serve site digest digest-local digest-check

help:
	@echo "make site      build site/ from the latest snapshot and serve it on http://localhost:$(PORT)"
	@echo "make test      unit, golden and site tests"
	@echo "make golden    rewrite tests/golden/ after an intended output change"
	@echo "make build     fetch public data, write snapshots/ and site/"
	@echo "make offline   rebuild site/ from the latest snapshot, no network"
	@echo "make check     HTML balance and internal links of site/"
	@echo "make serve     serve site/ on http://localhost:$(PORT)"
	@echo "make venv      install the pinned dependencies into .venv with uv"
	@echo "make digest    print the text of the weekly Slack blocks from the published API (API=... for another)"
	@echo "make digest-local  print the text of the weekly Slack blocks from site/api"
	@echo "make digest-check  check the Slack payload from API: block limits, every link and number against hive, EIPs and execution-specs"

venv:
	uv sync -q --frozen

test: venv
	$(PY) -m pytest -q tests

golden: venv
	UPDATE_GOLDEN=1 $(PY) -m pytest -q tests/test_site.py tests/test_digest.py

check: venv
	$(PY) -m eipproof.sitecheck site

build: venv
	$(PY) -m eipproof.cli build $(ARGS)

offline: venv
	$(PY) -m eipproof.cli build --offline $(ARGS)

serve:
	cd site && python3 -m http.server $(PORT) || { echo "Could not serve on port $(PORT). If it is busy, run: PORT=8766 make site"; exit 1; }

site: offline
	$(MAKE) serve

digest: venv
	$(PY) -m eipproof.cli digest --dry-run --api "$(API)" $(PREV_ARG)

digest-local: venv
	$(PY) -m eipproof.cli digest --dry-run --api site/api $(PREV_ARG)

digest-check: venv
	$(PY) -m eipproof.cli digest --dry-run --api "$(API)" $(PREV_ARG) --payload-out $(PAYLOAD) > $(PREVIEW)
	$(PY) -m eipproof.digestcheck $(PAYLOAD) --api "$(API)" $(PREV_ARG)
