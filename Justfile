# karoo-to-garmin

default:
    @just --list

# Show the new Karoo rides, then ask before uploading them to Garmin Connect
run *ARGS:
    uv run karoo-to-garmin {{ARGS}}

# Upload today's Karoo rides to Garmin Connect, without asking
today *ARGS:
    uv run karoo-to-garmin --since {{datetime("%Y-%m-%d")}} --until {{datetime("%Y-%m-%d")}} --yes {{ARGS}}

# Fetch and rewrite the new Karoo rides, never upload
check *ARGS:
    uv run karoo-to-garmin --dry-run {{ARGS}}

# Upload the rides of a period again, replacing what is on Garmin Connect
replace *ARGS:
    uv run karoo-to-garmin --replace {{ARGS}}

# Upload nothing; delete the copies Garmin sent back to intervals.icu
cleanup *ARGS:
    uv run karoo-to-garmin --cleanup {{ARGS}}

# Everything: ruff, ty, then the test suite
test *ARGS: lint types (pytest ARGS)

# Run the test suite with coverage
pytest *ARGS:
    uv run pytest {{ARGS}}

# Type-check with ty
types:
    uv run ty check

# Lint with ruff, and check the formatting
lint:
    uv run ruff check src tests
    uv run ruff format --check src tests

# Coverage as a browsable HTML report
coverage:
    uv run pytest --cov-report=html
    @echo "open htmlcov/index.html"
