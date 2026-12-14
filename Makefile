PY := .venv/bin
ROWS ?= 5000000

.PHONY: install up down seed sync verify simulate bench test demo clean

install:            ## create .venv and install the project
	python3 -m venv .venv && $(PY)/pip install -q -e ".[dev]"

up:                 ## start PostgreSQL and ClickHouse
	docker compose up -d --wait

down:               ## stop them (data is kept in Docker volumes)
	docker compose down

seed:               ## fill PostgreSQL with $(ROWS) fake orders
	$(PY)/pg2ch seed --rows $(ROWS)

sync:               ## copy new/changed orders to ClickHouse
	$(PY)/pg2ch sync

verify:             ## compare both sides (fails if they differ)
	$(PY)/pg2ch verify

simulate:           ## insert and change some orders, like a live shop
	$(PY)/pg2ch simulate

bench:              ## time the report on both databases, write results/
	$(PY)/pg2ch bench

test:               ## run the test suite (needs `make up`)
	$(PY)/pytest -v

# Spelled out as commands: as prerequisites, make would run "sync" and "verify" only once.
demo: up            ## the whole story, end to end
	$(PY)/pg2ch seed --rows $(ROWS)
	$(PY)/pg2ch sync
	$(PY)/pg2ch verify
	$(PY)/pg2ch simulate
	$(PY)/pg2ch sync
	$(PY)/pg2ch verify
	$(PY)/pg2ch bench

clean:              ## stop containers AND delete their data
	docker compose down -v
