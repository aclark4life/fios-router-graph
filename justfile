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
