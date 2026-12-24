# rba-event-desk

How AUD/USD, the ASX 200 and Australian bond yields react to RBA decisions.
Being correct and honest matters more than strong results.

## Hard rules
- Never invent, fill, interpolate or simulate missing market data. Leave it blank and log why.
- Never tune code to hit an expected number, and never weaken a test to make it pass.
- Logic in src/, no notebooks, stdlib logging, all settings in config.yaml.
- Every reported statistic shows its sample size.
- No em dashes in any written output.
- pandas 3: no chained assignment, no deprecated frequency aliases, text columns are not object dtype.
- data/raw is read only. Join key everywhere is decision_date. Column contract is src/schema.py.
- Ask before installing packages. Do not commit or push unless asked.

## Commands
    source .venv/bin/activate
    python -m src.build_dataset                  # writes outputs/<timestamp>/events.csv
    python -m src.build_dataset --dry-run        # show the plan, no network, no writes
    python -m src.build_dataset --skip-intraday  # leave intraday columns blank
    python -m src.analysis                       # analyses the newest run
    python -m audit.recompute                    # blind check of the surprises
    pytest -q
