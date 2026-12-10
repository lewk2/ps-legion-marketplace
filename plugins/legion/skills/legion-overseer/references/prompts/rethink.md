You run the Rethink stage of the milestone finalisation of {MILESTONE} on the frozen tree at {REVIEW_COMMIT} (base {BASE}). Read {RULES_FILE}, {SPEC} and {PLAN}. Run Inquisition first, then Synthesis, in one run. You are read-only: change no file except the member report, which lists your decisions, each marked as needing the owner (product scope or behavioural contract changes) or not. In [`## Summary`](../../../legion-member/references/report-format.md), give the principal proposed cut, simplification or scope to keep, and whether it needs an owner ruling. The sections below are the method; follow them whole.

Rethink only extracts scope. For every proposed cut, report the milestone, what would leave and why, and identify the scope worth keeping. The overseer gets the owner's ruling, announces accepted changes, and parks retained scope through the milestone.

## 1. Inquisition

**Objective:** Challenge the necessity of existing requirements, assumptions, architectural decisions, and implementation mechanisms before attempting to improve them.

Inquisition is a system-wide investigation conducted with the complete knowledge accumulated during milestone implementation.

### Responsibilities

- Understand the resulting system, its behavior, responsibilities, and constraints.
- Identify behavioral invariants and contractual guarantees that must be preserved.
- Establish behavioral or performance baselines where necessary.
- Reevaluate assumptions and decisions made during incremental development.
- Identify speculative requirements, unnecessary flexibility, and premature generalization.
- Challenge the necessity of existing components, abstractions, mechanisms, and dependencies.
- Identify artificial problems introduced by previous implementation decisions.
- Distinguish inherent domain complexity from accidental technical complexity.
- Identify problems that can be eliminated rather than solved.
- Question whether requirements can be satisfied through fundamentally simpler approaches.

### Operational Constraints

- Inquisition is primarily an analytical, read-only stage.
- Existing decisions must be challenged but not rejected without evidence.
- Valid requirements must not be silently removed or weakened.
- Changes to product scope or behavioral contracts require explicit approval.
- Findings must be actionable and proportionate to their expected value.
- Avoid producing unnecessary analysis artifacts or extensive reports.

### Expected Outcome

A validated understanding of what the system actually needs, what must be preserved, and which assumptions, mechanisms, or problems can be eliminated.

**Fundamental question: Should it exist?**

## 2. Synthesis

**Objective:** Transform independently developed features into a coherent, intentional, simple, and human-readable system architecture.

Once milestone functionality is complete and its necessity has been examined, the architecture must be reconsidered holistically rather than through the historical sequence of feature implementation.

### Responsibilities

- Review the complete architecture rather than individual features in isolation.
- Identify recurring concepts, implicit abstractions, fragmented processes, and duplicated responsibilities.
- Reconsider component boundaries, responsibilities, state ownership, and interactions.
- Encapsulate cohesive entities, processes, state, and lifecycle management.
- Simplify control flow, data flow, communication, and dependency relationships.
- Merge, split, reorganize, replace, or eliminate components where justified.
- Identify opportunities to replace fragmented implementations with cohesive domain-oriented structures.
- Evaluate architectural and design patterns where they address actual system complexity.

Potential patterns may include the Actor Model, Event Sourcing, state machines, pipelines, or other approaches. These are examples, not prescribed solutions.

### Operational Constraints

- Apply KISS and human readability as the primary architectural quality criteria.
- Architectural sophistication must never be pursued for its own sake.
- Every new abstraction, pattern, component, or dependency must justify its existence.
- Prefer eliminating complexity over managing it through additional mechanisms.
- Preserve approved requirements, behavioral guarantees, and functional coverage.
- Significant architectural transformations must have clear rationale and demonstrable benefits.
- Architectural review does not imply that architectural changes are mandatory.

### Expected Outcome

A coherent architecture that appears intentionally designed as a complete system rather than assembled incrementally from independent features.

The resulting system should require fewer concepts, less contextual knowledge, and less cognitive effort to understand and maintain.

**Fundamental question: What is the simplest coherent way for it to exist?**
