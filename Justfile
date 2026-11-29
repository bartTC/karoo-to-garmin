# karoo-to-garmin

default:
    @just --list

# Show the new Karoo rides, then ask before uploading them to Garmin Connect
run *ARGS:
    uv run karoo-to-garmin {{ARGS}}

# Fetch and rewrite the new Karoo rides, never upload
check *ARGS:
    uv run karoo-to-garmin --dry-run {{ARGS}}

# Upload the rides of a period again, replacing what is on Garmin Connect
replace *ARGS:
    uv run karoo-to-garmin --replace {{ARGS}}

# Upload nothing; delete the copies Garmin sent back to intervals.icu
cleanup *ARGS:
    uv run karoo-to-garmin --cleanup {{ARGS}}

# Run the test suite with coverage
test *ARGS:
    uv run pytest {{ARGS}}

# Lint with ruff
lint:
    uv run ruff check src tests

# Coverage as a browsable HTML report
coverage:
    uv run pytest --cov-report=html
    @echo "open htmlcov/index.html"
