# 2. LangGraph runs a fixed supervisor graph

**Status:** accepted, 2026-12-27

**Context.** Agents should run in parallel, only when there is data for them, and one failure must not stop the rest.
A free conversation between agents would be slower, more expensive and impossible to test exactly.

**Decision.** The supervisor is a LangGraph `StateGraph` with fixed steps. `plan_agents` decides which agents run and
starts them with `Send`. Results are combined by a reducer, not by messages between agents.

**Consequences.** Runs are repeatable, and every step can be tested alone. Agents cannot ask each other questions;
cross-agent conclusions are made in the merge step.
