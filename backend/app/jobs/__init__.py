"""Background jobs, stored in Postgres and run by a worker process (ADR 0009).

registry.py   job types: a name and an ordered list of steps
runner.py     runs a job's steps, records progress, claims queued jobs
worker.py     the worker process: python -m app.jobs.worker
types/        the job types (parse_log_file, demo, ...)
"""
