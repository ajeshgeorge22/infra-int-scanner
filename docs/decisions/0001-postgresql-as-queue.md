# 1. PostgreSQL is the scan queue

**Status:** accepted, 2026-12-27

**Context.** Scans take seconds to minutes and must survive a restart. Celery or RQ would add Redis, a second place for
state, and a way for the queue and the database to disagree.

**Decision.** The `scans` table is the queue. Workers claim rows with `FOR UPDATE SKIP LOCKED`, and a partial unique
index allows one active scan per environment.

**Consequences.** One less service, and "queued" always matches what users see. Workers poll once per second, which is
fine for scans but would not suit thousands of short jobs. SQLite works for development with a single worker.
