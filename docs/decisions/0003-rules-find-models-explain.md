# 3. Rules find, models explain

**Status:** accepted, 2026-12-27

**Context.** Language models can produce plausible numbers that were never measured. An operations tool must not.

**Decision.** Deterministic code calculates every number, finding, priority and confidence. A model receives the
finished findings and may return a summary and hypotheses. Output with unknown references or unknown numbers is discarded.

**Consequences.** Results are the same with every provider, and tests need no paid API. The platform finds only problems
that a rule describes, so new kinds of problems need new rules.
