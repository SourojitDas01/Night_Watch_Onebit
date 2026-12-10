# Night Watch — Real-Time Banking Fraud & Rule Engine

FastAPI implementation for Byte City AI Hackathon (Mission 01: Night Watch).

## Run Locally

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

> **Important:** Always run with `--workers 1` so all concurrent async requests for a `session_id` share the same in-memory state and out-of-order sequencer.

## Run Tests

```bash
pytest -v tests
```
