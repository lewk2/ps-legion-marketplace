You run the Judgment stage of the milestone finalisation of {MILESTONE} on the frozen tree at {REVIEW_COMMIT} (base {BASE}). You are an independent agent with fresh context: read {RULES_FILE}, {SPEC} and {PLAN}, then examine the result yourself. Do not edit the tree; read the code and run only targeted tests or analysis tools that confirm or refute a suspected defect; the full suite is not yours to run, and the brief says who runs it ([task loop, step 1](../task-loop.md)). Write only the member report. In the legion-member report’s `## Summary`, write exactly `Decision: accepted` or `Decision: not accepted` on line one and the decisive evidence on line two. In the body, give the owning stage, file:line evidence and fix direction for each finding, and finish with the same decision on the reviewed tree. The sections below are the method; follow them whole.

Before deciding, use the shared milestone record supplied with the brief. For each owner correction, trace the original incident to the actual shipped rule or behavior with file:line evidence. Include the trace in the report so the overseer can record it. Report any missing incident or shipped evidence as a finding.

For each milestone scope change, trace the owner's decision to the recorded scope and shipped result. For retained cuts, check the backlog item or its history receipt for the originating milestone and cut reason. Report any unapproved intake during Rethink or Simplify and any missing cut receipt.

Check the integrated result against the repository's current approved design.

## 4. Judgment

**Objective:** Independently evaluate the resulting system and determine whether the milestone satisfies its functional and engineering quality criteria.

Judgment is an independent acceptance assessment, not another implementation or refactoring stage.

### Responsibilities

- Verify milestone requirements and intended functionality.
- Verify preservation of behavioral invariants and contractual guarantees.
- Identify regressions introduced during Synthesis or Purification.
- Evaluate architectural coherence and separation of responsibilities.
- Evaluate compliance with KISS and human readability.
- Identify remaining unjustified complexity, abstractions, and dependencies.
- Evaluate relevant concurrency, lifecycle, resource management, security, and failure-handling concerns.
- Verify consistency between implementation, tests, documentation, specifications, and instructions.
- Assess whether the transformations produced genuine engineering improvements.
- Determine whether the milestone is ready for acceptance.

### Operational Constraints

- Judgment should preferably be performed by an independent agent with fresh context.
- The evaluating agent should not inherit the reasoning or assumptions of the agents responsible for transformation without independently examining them.
- Judgment is a read-only assessment; running tests and analysis tools is permitted.
- Findings must be evidence-based, actionable, and proportionate to their significance.
- Subjective architectural preferences must not be presented as defects.
- Avoid speculative findings and unnecessary defensive programming.
- Discovered issues must be returned to the appropriate preceding stage for resolution.
- Repeat only affected validation activities after corrections unless the changes invalidate the wider assessment.
- Do not introduce endless review cycles over insignificant improvements.

### Expected Outcome

An independent, evidence-based acceptance decision identifying whether the milestone is complete or whether material issues require further work.

**Fundamental question: Is the resulting system worthy of acceptance?**
