# Show available recipes
default:
    @just --list

# Install in a virtualenv with the dev tools
install:
    uv venv && uv pip install -e ".[dev]"

# Run locally (MongoDB + migrations + dev server + browser)
local:
    .venv/bin/fios-router-graph

# Run the tests against a throwaway MongoDB
test:
    npx --yes mongodb-runner exec -t replset -- .venv/bin/pytest

# Read the router and scan the network once (set FRG_ROUTER_PASSWORD for the router's admin API)
collect-once:
    .venv/bin/fios-router-graph django collect --once

# Read the router and scan the network until stopped
collect:
    .venv/bin/fios-router-graph django collect

# Stop the local MongoDB that the commands share
mongo-stop:
    npx --yes mongodb-runner stop --id fios-router-graph-dev

# Build the docs into docs/_build/html
docs:
    uvx --from sphinx --with furo sphinx-build -W docs docs/_build/html
