# 5. Model keys come only from the environment

**Status:** accepted, 2026-12-27

**Context.** The API has no user accounts. If the dashboard could set a model key or endpoint, anyone who reaches it
could redirect scan data, or the key itself, to another server.

**Decision.** Keys and cloud endpoints are read from the backend environment. The dashboard chooses the provider, the
model, limits and how much data is shared.

**Consequences.** Changing a key needs a restart. The dashboard can show whether a key exists, but never its value.
