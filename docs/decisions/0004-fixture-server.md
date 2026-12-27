# 4. Test data comes from a separate server

**Status:** accepted, 2026-12-27

**Context.** Splunk, GPUs and failing clusters are hard to run locally. A demo mode inside the product could leak
sample data into real reports.

**Decision.** `demo/fixtures/server.py` answers like the real systems, and the normal connectors read from it. It adds a
response header that marks everything collected from it as fixture data, down to each evidence item.

**Consequences.** The product contains no sample findings, and the real connector code is what gets tested. A fixture
proves the request and response handling, not compatibility with every version of the real system.
