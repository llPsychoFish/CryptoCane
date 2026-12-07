"""Worker package: long-running ingest and scheduled-jobs processes.

Each worker is its own container/process (``python -m app.workers.<name>``) so a
streaming or scheduler loop never runs inside a FastAPI request worker.
"""
