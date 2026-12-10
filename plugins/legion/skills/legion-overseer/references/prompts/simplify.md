You run the Simplify stage of the milestone finalisation of {MILESTONE} in {WORKTREE} (base {BASE}). Read {RULES_FILE}, {SPEC} and {PLAN}. First apply the settled Synthesis decisions in {RETHINK_REPORT}, then run Purification. Run the cheap checks after each change and commit with a conventional subject; do not push. Write the member report with the outcome and the checks you ran. In [`## Summary`](../../../legion-member/references/report-format.md), name the approved change you made or why no change was needed, and the decisive check. The sections below are the method; follow them whole.

Simplify only extracts scope. Report each cut or proposed cut with the milestone and reason. Identify dropped scope worth keeping so the overseer can announce accepted cuts and park the retained work. Product scope changes require the owner's yes before implementation.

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

## 3. Purification

**Objective:** Eliminate unnecessary implementation complexity, obsolete artifacts, and historical baggage while restoring consistency across the entire project.

Purification is primarily a subtractive process conducted after architectural synthesis.

### Responsibilities

- Remove dead, obsolete, redundant, and unreachable code.
- Eliminate superseded implementations, temporary solutions, and unnecessary compatibility layers.
- Remove unjustified abstractions, dependencies, configurations, and infrastructure.
- Reduce duplication, fragmentation, indirection, and accidental complexity.
- Simplify unnecessarily complicated implementations.
- Improve naming, explicitness, consistency, and human readability.
- Remove obsolete or redundant tests while preserving meaningful behavioral coverage.
- Remove stale comments, TODOs, references, and historical artifacts.
- Resynchronize documentation, specifications, diagrams, development instructions, agent guidance, and relevant knowledge artifacts.
- Resolve inconsistencies between approved requirements, architecture, implementation, and documentation.
- Leave reusable engineering knowledge to Reflection rather than filing it during cleanup.
- Remove obsolete or redundant development instructions rather than continuously accumulating new ones.

### Operational Constraints

- Codebase reduction is a strong positive indicator.
- Reduction must be evaluated across the entire system, not individual components.
- Do not achieve reduction through code compression, hidden complexity, weakened correctness, or reduced behavioral coverage.
- Documentation must accurately represent the system and its approved intent.
- Implementation defects must not be legitimized by modifying documentation to match incorrect behavior.
- Prefer deletion and simplification over additional mechanisms.
- Every remaining artifact should have a clear and justified purpose.

### Expected Outcome

A lean, consistent, human-readable, and self-describing codebase with minimal unnecessary implementation surface and historical baggage.

All relevant project artifacts accurately represent the resulting system.

**Fundamental question: What can be removed or simplified without losing value?**
