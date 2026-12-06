.PHONY: test lint gate demo schema
test:
	.venv/bin/pytest -q
lint:
	.venv/bin/ruff check src tests scripts
gate:
	.venv/bin/python scripts/license_audit.py
	.venv/bin/python scripts/first_party_ratio.py
schema:
	.venv/bin/python scripts/export_schemas.py
demo:
	.venv/bin/python scripts/offline_demo.py

release:
	.venv/bin/python scripts/release_check.py
