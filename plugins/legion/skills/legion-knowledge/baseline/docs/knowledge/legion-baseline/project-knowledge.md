# Legion baseline

## Purpose, audience, and current state

These public lessons are for owners and overseers who use legion to plan, assign, and review work. Read them when deciding how to run a task or check its result. Follow the owner's instructions within their stated scope.

## How the work fits together

The overseer assigns work and checks results. A member works in its assigned worktree, commits locally, and reports what happened. Assign independent tasks to separate lanes with clear file ownership. Sequence tasks that share files or depend on earlier results. Share the test worker budget when lanes run large suites. [lb-split-work]

Judge scheduling choices by whether they save the owner's time. Wait in the background and prepare the next task while members work. Batch reviews of combined changes, prepare questions ahead, and group small fixes. Run quick checks on each task and save expensive checks for planned stop points on a ready group of changes. Reuse approved reviews. [lb-save-owner-time]

## Decisions and alternatives

Use the owner's notes and current account capacity to choose an eligible account. Check when capacity was last observed. Pick a model tier for the capability the work needs and record the task, tier, account, model choice, and owner preference in the routing line. [lb-route-work]

Start with the standard library or an existing helper for platform details. When new code is needed, explain the missing behavior and test it at the boundary. [lb-reuse-platform-code]

Choose the simplest solution that meets the requirements. Make the code easy to follow with clear names, plain control flow, explicit behavior, and clear ownership. Remove duplication, simplify or delete code where possible, and justify any new abstraction. Keep the change in scope and preserve correctness and meaningful coverage. [lb-keep-it-simple]

## Facts and evidence

In Codex CLI, an enabled plugin can still have an untrusted hook. A change to the generated hook or the script it runs can require fresh trust. Include any action the owner needs to take in the result, point them to `/hooks` in the affected account, and check the next startup if it depends on the hook. [lb-check-hook-trust]

## Requirements and limits

A member commits with the repository's effective Git identity and omits agent attribution. The overseer checks the commits and their expected base before pushing. [lb-use-repo-identity]

Use the tool's member run guide. Start in the assigned worktree and keep the task files there so the local mode check can find them. The tool's native hook runs the check with an existing Python. Claude Code's strict MCP configuration keeps the overseer's channels out of the member run. Copilot CLI's member prompt points to a file inside the checkout. [lb-set-up-member-runs]

When writing or shortening a rule or brief, keep why the work matters, the question it answers, what must be kept, and what done looks like. Keep hard boundaries explicit. [lb-keep-task-intent]

## Workflows

Run required task checks as changes land. Batch independent review and broader checks on the combined work at the planned decision point. Investigate intermittent failures and rerun the checks affected by the fix. [lb-size-checks]

Review a fixed commit. Ask one independent reviewer to show what fails, when it fails, and what could fix it. Check the changed lines, fixes, and open acceptance issues on follow-up. Follow required CI for the current head commit through to completion. Investigate failures and watch the replacement run. [lb-review-changes] [lb-check-current-ci]

Test visible output and files with fakes at the tool boundary, using temporary configuration homes. Use isolated real-tool checks where supported and turn reproducible faults into focused tests. For upgrades, install legion in an isolated setup, run the supported update path with `legion update`, and check the result, installed versions, and existing settings and registrations. [lb-test-tool-boundaries] [lb-test-upgrades]

At milestone close, use the [full Milestone finalisation method](#milestone-finalisation-method). The Rethink, Simplify, and Judge prompts carry the sections each run needs. After the Judge accepts, Reflect proposes to the owner only an idea that would change work in any project, or records that nothing is worth keeping. Use `git diff --stat` to track production lines, test lines, and modules alongside correctness, readability, and meaningful coverage. [lb-finish-milestone]

Use [Repository Topology](#repository-topology) when planning, making, or reviewing a repository change. It guides where files live and how to handle them as the repository changes. [lb-repository-topology]

Use [Documentation Stratification](#documentation-stratification) when writing, updating, or reviewing documentation. Put essential guidance where its audience can use it, and check affected descriptions when a public fact changes. [lb-documentation-stratification]

Use [Constructive Dissent](#constructive-dissent) when a conversation, planning, a backlog item or a new milestone reveals an overlooked cost or opportunity significant enough to change the owner's choice. Give one brief warning headed LEGION WARNING GATE - Constructive Dissent, then continue the authorized work. [lb-constructive-dissent]

Use [System Coherence](#system-coherence) to keep each change fitting the repository's design. The design lives in the product repository and the owner approves every change to it. [lb-method-system-coherence]

## Risks and recovery

Keep completed steps intact when an operation is interrupted. Test how an incomplete operation recovers and how a completed one behaves when repeated. [lb-retry-safely]

If a watch ends early or a member may need help, check whether the process is live and read its output before intervening. Resume by the recorded session ID in the original account and worktree when supported. If an account limit requires a switch, hand an allowed account the task, saved changes, and remaining checks in a fresh run. [lb-recover-member] [lb-resume-member]

Use responsive waits when channels are connected. Blocking terminal dialogs leave incoming channel messages unanswered. Send one question at a time in the console and on connected channels, accept the answer where it arrives, and confirm it on the other channels. Escape Telegram messages for the selected format and pass it explicitly on every send. [lb-keep-owner-reachable] [lb-format-replies]

## Terms

A **lane** is an independent stream of work in its own worktree. A **gate** is a check the repository requires at a given stage. The **Judge** is the independent reviewer at milestone close.

## Gaps

Exact checks, capacity limits, and supported update paths depend on the repository and current tool versions. Use the repository's current guidance for those details.

## Next actions

Where a lesson applies, follow its public evidence link for the current procedure. If work changes the lesson, update the public source and its evidence before refreshing this checkpoint.

## Scope, trust, and refresh

The source ledger links every lesson and method to its public source in the legion repository. The checkpoint is shared guidance. Use the evidence revision and source hashes to check provenance. Refresh from reviewed public sources, preserve their IDs, and seal and verify the new bundle.

# Method index

- Milestone finalisation applies when complete milestone work is ready for system-wide review, simplification, final judgment, and reflection on what is worth keeping. Source `milestone-finalisation.md`.
- Repository Topology applies to repository tasks involving file placement, structure, configuration, development tooling, ownership, lifecycle, or navigation. Source `repository-topology.md`.
- Documentation Stratification applies to every documentation-related task involving audiences, content, language, presentation, duplication, or maintenance. Source `documentation-stratification.md`.
- Constructive Dissent applies when a conversation, planning, a backlog item or a new milestone reveals an overlooked cost or opportunity significant enough to change the owner's choice. Source `constructive-dissent.md`.
- System Coherence applies when planning goals, milestones or tasks, when an ad hoc request may leave the repository's design wrong or silent, when a repository has no written design yet, and when checking delivered work against the design. Source `system-coherence.md`.

# Milestone finalisation method

## Motivation

During milestone implementation, features are developed incrementally. Each feature is designed based on its immediate requirements, existing implementation, and the system knowledge available at that moment.

Although individual implementations may be reasonable in isolation, their combination does not necessarily produce a coherent, simple, or maintainable system.

This problem is particularly significant in AI-assisted development, where agents tend to optimize locally, preserve historical decisions, introduce independent abstractions, and accumulate code faster than humans can comprehend it.

To address this, every milestone should conclude with a dedicated system-wide finalization process:

**Implementation -> Inquisition -> Synthesis -> Purification -> Judgment -> Reflection**

The objective is to increase system capabilities without introducing proportional growth in architectural complexity, implementation surface, or human cognitive load.

## Governing Principles

The primary engineering quality criteria are:

- **KISS (Keep It Simple, Stupid):** Prefer the simplest solution that satisfies actual system requirements.
- **Human Readability:** Optimize architecture and implementation for human comprehension rather than machine generation, syntactic compactness, or theoretical elegance.

All transformations must preserve correctness, intended functionality, contractual guarantees, and approved requirements.

Additional principles:

- Codebase reduction is a strong positive indicator, but not an absolute objective.
- Prefer fewer concepts, abstractions, components, dependencies, and mechanisms.
- Prefer explicit behavior over implicit mechanisms and hidden conventions.
- Minimize the amount of context a developer must acquire to understand a particular behavior.
- Avoid speculative abstractions, premature generalization, and unnecessary extensibility.
- Architectural patterns are instruments for solving problems, not objectives themselves.
- Complexity must be justified by actual requirements.
- Existing implementation decisions must not be considered permanent constraints.
- Do not transfer complexity elsewhere merely to reduce code size.
- Do not sacrifice readability, correctness, or meaningful test coverage to achieve reduction.

When multiple solutions satisfy the same requirements, prefer the one that is easier for a human to understand, requires fewer concepts, and maintains less code.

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

## 5. Reflection

**Objective:** Look back on the accepted milestone and keep only what it taught that will change how future work is done, in any project.

A milestone teaches far more than it ships, and almost all of it is local: a wrong path, a forgotten file, a quirk of one tool. Rarely, it reveals an idea that explains why the work went well or badly, an idea that would have saved real effort had it been known at the start. Reflection exists to catch that idea before it disappears with the milestone's context, and to keep shared knowledge a treasure rather than a pile.

Reflection follows an accepted Judgment. It is performed by the agent that holds the milestone conversation, because it needs the whole story and the owner's answer.

### What it keeps

An idea or intent, stated as an insight with the evidence that taught it: why something worked or failed, and how that changes the approach next time. Not a fact and not a rule list. A rule without its reason is followed blindly or dropped at the first inconvenience; an idea lets the next agent judge a case nobody foresaw.

For example:

- A reviewer finds only what its brief makes it enumerate. Two reviews of the same work found different defects because they were asked different questions, not because of the model; the brief is part of the review.
- A test that fails only under parallel load is a lead to a real race, not noise. Calling it flaky closes the investigation that would have found the defect.

It never keeps mechanical slips (a mistyped path, an empty file from a quoting error, a commit that swept in extra files), facts the code or documentation already holds, or one-off accidents. They are fixed where they happened; recording them buries the ideas that matter.

### The transfer test

Kept knowledge must change how work goes in an unrelated project. Tell it without this project's names, files or history. If it no longer makes sense, it is a note for this project, not shared knowledge.

### Strictness

Most milestones teach nothing new worth keeping. Nothing worth keeping is a valid and common result, recorded plainly. A proposal must pass the transfer test, change future behavior, and hold up against what is already recorded. When in doubt, leave it out. With knowledge off, Reflection is a brief look-back with no hub access, proposal or filing; record "knowledge off; no lesson proposed".

### Against existing knowledge

Before proposing, read what the knowledge hub already holds: the owner's own lessons and the shared baseline. Each proposal carries one verdict:

- **New lesson:** nothing recorded holds the idea.
- **Update of an existing lesson:** a recorded lesson already holds the idea. Deepen or correct it instead of adding a near-copy; name it and show what changes.
- **Contradiction with a recorded lesson:** the idea conflicts with a recorded lesson. Name it, quote both, and say which should stand and why. The owner decides.

### The owner's yes

Reflection proposes; the owner decides. Each proposal is set apart like a Constructive Dissent warning, under the heading `LEGION KNOWLEDGE GATE - Reflect`: the verdict, what was learned, what it changes, and why it is worth keeping, a line or two each. It speaks to a person, not like a diff. Nothing is filed without the owner's yes.

### Operational Constraints

- Work on the knowledge hub only through its own methods (the llm-wiki query to find related or contradicting lessons, and its ingest, compile and lessons-learned flows to file), never by writing hub files by hand.
- Record the result with the milestone: the filed lessons, or nothing worth keeping.

### Expected Outcome

Either nothing, said plainly, or a few owner-approved lessons, each an idea that will make future work better in any project. The hub grows wiser without growing larger than it must.

**Fundamental question: What did this teach that is worth carrying to the next project?**

## Separation of Responsibilities

| Stage | Primary concern | Responsibility | Nature |
|---|---|---|---|
| Implementation | Functionality | Deliver required capabilities. | Constructive |
| Inquisition | Necessity | Eliminate unnecessary problems and challenge assumptions. | Analytical |
| Synthesis | Architecture | Establish the simplest coherent system structure. | Transformative |
| Purification | Simplicity | Reduce complexity and synchronize artifacts. | Subtractive |
| Judgment | Confidence | Independently assess and accept the result. | Evaluative |
| Reflection | Learning | Keep only transferable insight the owner approves. | Reflective |

The separation is intentional:

- Inquisition eliminates unnecessary problems.
- Synthesis simplifies solutions to necessary problems.
- Purification eliminates unnecessary implementation.
- Judgment establishes confidence in what remains.
- Reflection keeps what the milestone taught, and only what is worth keeping.

## Evaluation Criteria

The following indicators should guide evaluation of milestone transformations:

| Indicator | Desired direction |
|---|---|
| Functional capabilities | Fulfill milestone requirements |
| Correctness | Preserve or improve |
| Human readability | Increase |
| Cognitive load | Decrease |
| Conceptual complexity | Decrease |
| Production code size | Decrease where possible |
| Number of architectural concepts | Decrease or remain justified |
| Number of abstractions | Decrease or remain justified |
| Layers of indirection | Decrease |
| Dependency count | Decrease or remain justified |
| Duplicated responsibilities | Decrease |
| Implicit behavior | Decrease |
| Meaningful behavioral coverage | Preserve or increase |
| Documentation accuracy | Increase |
| Architectural coherence | Increase |

These are evaluation indicators, not mandatory numerical targets. They must be interpreted in the context of actual system requirements.

## Methodology KISS

The methodology itself must comply with KISS.

- Every stage is mandatory in evaluation, but optional in transformation.
- A stage may successfully conclude that no changes are necessary.
- Execution depth must be proportional to milestone size, complexity, and risk.
- Avoid duplicated investigations and unnecessary context consumption.
- Reuse verified findings and existing project artifacts between stages.
- Avoid mandatory reports, documents, metrics, or other artifacts that do not provide practical value.
- Do not establish separate stages for activities that can naturally be incorporated into existing stages.
- Agents must never introduce changes merely to demonstrate that a stage has been executed.
- Stop when acceptance criteria are satisfied. Do not pursue theoretical perfection.

## Fundamental Philosophy

Incremental implementation reveals the actual domain, its boundaries, and its complexity. Periodic milestone finalization uses this accumulated knowledge to deliberately reshape the system.

The objective is not to maximize code production, architectural sophistication, abstraction reuse, or automation.

The objective is to maximize useful system capabilities per unit of human cognitive load.

**Make it work. Question its necessity. Reimagine its structure. Remove its excess. Judge its quality. Keep what it taught.**

# Repository Topology

## Intent

The repository is the face of development and the primary interface through which humans and AI agents interact with the project.

Its structure must be intentional, predictable, consistent, and self-explanatory.

A developer should intuitively know where to find an existing artifact, where to modify a particular concern, and where to place something new.

Repository Topology establishes continuous operational rules for working with repositories. These rules apply to every repository-related task, regardless of its purpose, scope, or development stage.

## Governing Principles

- **KISS:** Minimize organizational complexity and unnecessary indirection.
- **DRY:** Avoid duplication of configuration, automation, and development mechanisms.
- **Discoverability:** Make artifact locations intuitive and predictable.
- **Consistency:** Similar responsibilities must follow similar organizational conventions.
- **Human Readability:** Repository structure must communicate its intent.
- **Single Source of Truth:** Shared configuration and development mechanisms must have identifiable authoritative sources.
- **Locality:** Keep related artifacts reasonably close to their owners.

## 1. Structural Organization

Every repository artifact must have a natural and justified location according to its responsibility.

- Organize source code, tests, documentation, scripts, configuration, tools, and infrastructure into recognizable locations.
- Maintain clear responsibility boundaries between directories.
- Follow established repository and ecosystem conventions.
- Use meaningful file and directory names.
- Maintain consistent structures across comparable components.
- Avoid unnecessary directory nesting.
- Avoid fragmentation of related artifacts.
- Avoid generic dumping-ground directories.
- Do not create directories for hypothetical future needs.

When introducing a new artifact, determine its appropriate location based on its responsibility rather than convenience at the moment of creation.

If no appropriate location exists, establish one consistent with the overall repository structure.

## 2. Repository Root

The repository root represents the project as a whole. It must not become a general-purpose storage location.

Root-level artifacts must be justified by at least one of the following:

- Repository-wide responsibility.
- Primary development entry point.
- Ecosystem or tooling requirement.
- Repository-wide configuration or behavior.

Supporting scripts, documentation, temporary artifacts, and component-specific files should reside in their respective locations.

Do not introduce custom tooling, wrappers, or symlinks merely to achieve a visually cleaner root.

Root cleanliness is a consequence of good organization, not an objective in isolation.

## 3. Configuration Management

Configuration must be treated as a coherent system rather than a collection of independently maintained files.

When introducing or modifying configuration:

- Investigate existing configuration before creating new files or declarations.
- Reuse existing configuration mechanisms wherever appropriate.
- Define shared values, versions, and defaults once wherever reasonably possible.
- Prefer native configuration inheritance and composition.
- Keep overrides explicit, minimal, and discoverable.
- Avoid independently maintaining equivalent configuration.
- Isolate genuine environment-specific and component-specific differences.
- Respect tooling requirements and conventional file locations.
- Avoid unnecessary configuration layers and custom configuration frameworks.
- Never commit secrets or sensitive local configuration.

Do not artificially couple independent configuration values merely because they happen to be equal.

A single conceptual configuration change should require a single authoritative modification wherever reasonably possible.

## 4. Scripts and Development Automation

Development operations must have predictable locations and canonical implementations.

When introducing or modifying automation:

- Investigate existing scripts, commands, and development mechanisms before creating new ones.
- Extend or reuse existing mechanisms where appropriate.
- Use the established location for development commands and tools. Create a dedicated location only when an actual need justifies it, such as making them easier to find.
- Consolidate duplicated automation logic.
- Avoid independently implementing equivalent procedures across scripts, CI workflows, and agent integrations.
- Prefer conventional ecosystem tooling over custom implementations.
- Provide discoverable entry points for common development operations.
- Avoid unnecessary wrappers and execution indirection.
- Keep automation human-readable and proportionate to its responsibilities.

Humans, CI systems, and AI agents should execute the same canonical development procedures wherever practical.

## 5. Locality and Ownership

Every artifact must have an identifiable responsibility and owner.

- Repository-wide concerns belong in shared locations.
- Component-specific concerns belong near their owning components where appropriate.
- Artifacts that evolve together should remain reasonably close to one another.
- Centralize genuinely shared concerns.
- Avoid scattering a single responsibility across unrelated locations.
- Avoid centralizing unrelated artifacts solely because they have the same file type.

Centralization must improve discoverability and maintainability without introducing unnecessary dependencies or indirection.

## 6. Artifact Lifecycle

Repository operations must account for the lifecycle of affected artifacts.

- Do not leave superseded files alongside their replacements.
- Before removing an apparently obsolete artifact, check the affected workflows and supported entry points that could still depend on it.
- Do not create backup copies of version-controlled files.
- Do not retain temporary investigation or development artifacts without justification.
- Separate maintained artifacts from generated and disposable artifacts.
- Keep build outputs, caches, logs, and temporary files in predictable locations.
- Maintain appropriate ignore rules.
- Distinguish authoritative sources from generated representations.
- Use version control for historical recovery rather than maintaining historical copies.

Every newly introduced artifact creates an ongoing maintenance obligation. Its existence must be justified.

## 7. Operational Rules

When performing any repository-related task:

1. Understand the existing organization relevant to the task.
2. Identify existing artifacts and mechanisms that may already satisfy the need.
3. Prefer modifying, extending, consolidating, or reusing existing artifacts over creating new ones, where appropriate.
4. Place new artifacts according to their responsibilities and established conventions.
5. Maintain configuration and automation DRY.
6. Update affected references when artifacts are moved or replaced.
7. Remove artifacts made obsolete by the operation.
8. Preserve tooling compatibility and existing development workflows.
9. Leave the affected repository area at least as organized and discoverable as it was before the operation.

Repository organization is part of task correctness, not an optional improvement.

However, unrelated repository restructuring must not be introduced as a side effect of an otherwise localized task.

## 8. Decision Criteria

Before introducing a file, directory, configuration, script, or development mechanism, consider:

- Does it already exist?
- Can an existing artifact satisfy this responsibility?
- Is a separate artifact genuinely necessary?
- Is its location predictable?
- Is its ownership clear?
- Does it introduce duplication?
- Does it introduce unnecessary indirection?
- Will a developer intuitively know where to find it?

These questions are decision criteria, not a mandatory reporting checklist.

## 9. Anti-Patterns

- Root directory pollution.
- Scattered configuration.
- Independently maintained equivalent configuration.
- Duplicated automation logic.
- Multiple competing development entry points.
- Orphaned files.
- Unclear artifact ownership.
- Arbitrary directory structures.
- Excessive directory nesting.
- Artificial centralization.
- Unnecessary configuration inheritance.
- Wrapper scripts wrapping other wrapper scripts.
- Backup copies of version-controlled artifacts.
- Temporary artifacts becoming permanent.
- Premature directory creation.
- Custom infrastructure introduced solely to enforce organization.
- Unrelated repository restructuring during localized tasks.

## 10. Scope Boundaries

Repository Topology governs:

- Artifact placement and organization.
- Structural conventions.
- Configuration consolidation.
- Development automation organization.
- Artifact ownership and locality.
- Artifact lifecycle.
- Repository navigation and discoverability.

Repository Topology does not govern:

- Documentation content, quality, or knowledge management.
- Specification methodology.
- AI agent instruction content.
- Application architecture and implementation design.
- Milestone finalization procedures.

These concerns belong to their respective engineering principles.

Repository Topology defines their structural homes without assuming responsibility for their content.

## 11. Evaluation Criteria

| Criterion | Desired outcome |
|---|---|
| Discoverability | Artifact locations are intuitive and predictable. |
| Root cleanliness | Every root-level artifact is justified. |
| Configuration duplication | Minimized. |
| Automation duplication | Minimized. |
| Structural consistency | Similar responsibilities follow similar conventions. |
| Ownership | Every artifact has a clear responsibility. |
| Locality | Related artifacts remain reasonably close. |
| Directory depth | Every level provides meaningful organization. |
| Indirection | Minimized. |
| Artifact count | Every maintained artifact is justified. |
| Tooling compatibility | Preserved without unnecessary infrastructure. |
| Human cognitive load | Minimized. |

These are qualitative evaluation criteria, not mandatory metrics or numerical targets.

## Methodology KISS

Repository Topology must not introduce unnecessary procedural overhead.

- Do not introduce mandatory reports or checklists for routine operations.
- Do not require repository-wide analysis for localized tasks.
- Do not introduce organizational infrastructure without demonstrable value.
- Do not enforce arbitrary directory templates across different ecosystems.
- Do not sacrifice simplicity or tooling compatibility for structural uniformity.
- Do not interpret structural improvement as permission for unrelated changes.

The methodology should guide everyday engineering decisions naturally.

## Fundamental Philosophy

The repository is a user interface for development.

Its organization should be as intentional and intuitive as a well-designed public API.

A developer should know where to look, where to make a change, where to place something new, and which artifact is authoritative.

**Predictable locations. Clear ownership. Canonical configuration. Unified automation. Minimal indirection.**

# Documentation Stratification

## Intent

Documentation is an interface between the system and its audiences.

Different audiences require different information, levels of detail, and presentation styles. Documentation must be organized according to two dimensions: the reader's role (consumer or maintainer) and nature (human or AI).

| Layer | Audience | Preferred document | Purpose |
|---|---|---|---|
| Human Consumer | Product consumers | `README.md` | Adoption and usage |
| Human Maintainer | Developers and maintainers | `DESIGN.md` | Understanding and evolution |
| AI Consumer | AI systems consuming the product | `AI.md` | Efficient product consumption |
| AI Maintainer | AI development agents | `AGENTS.md` | Understanding and development |

Documentation Stratification is a continuous operational principle applicable to every documentation-related task, not a separate development stage.

## Governing Principles

- **KISS:** Maintain the minimum documentation necessary to communicate useful knowledge.
- **Audience Separation:** Every document must serve a clearly defined audience and purpose.
- **Layer-Scoped DRY:** Avoid duplication of knowledge within each documentation layer.
- **Plain Language:** Human-oriented documentation must be simple, natural, and accessible.
- **Human Readability:** Prioritize comprehension, organization, and visual presentation.
- **AI Efficiency:** Prioritize explicitness, actionable knowledge, and context efficiency.
- **Current-State Representation:** Describe the current system and its approved intent, not its development history.
- **Minimal Impact:** Preserve existing documentation wherever it remains valid.
- **Self-Sufficiency:** Primary documents should independently fulfill their essential purpose.
- **Progressive Disclosure:** Present essential information first and move advanced topics into dedicated documents.
- **Accuracy:** Maintain consistency with approved system behavior, contracts, and intent.

Every document, explanation, and instruction creates a maintenance obligation. Its informational value must justify its existence.

## 1. Human Consumer Layer

**Preferred document:** `README.md`

**Objective:** Enable human consumers to quickly understand, evaluate, adopt, and use the product.

### Content and Boundaries

Include information relevant to product consumption:

- Product purpose, value, capabilities, and use cases.
- Installation, prerequisites, and quick-start instructions.
- Practical usage examples.
- Public interfaces and configuration.
- Important limitations and behavioral guarantees.

Describe the product from the consumer's perspective. Do not expose private components, implementation details, or internal development mechanisms.

Public architectural intent may be explained where it helps consumers understand or correctly use the product.

Consumers should not need to understand how the product is implemented to use it.

### Presentation

This layer is written for humans, not AI systems or text-processing tools.

- Keep documentation concise, attractive, and well organized.
- Avoid walls of text and unnecessary theoretical explanations.
- Use meaningful headings, formatting, and practical examples.
- Use diagrams, screenshots, images, and comparison tables where they communicate information more effectively than text.
- Provide a short path from discovering the product to successfully using it.
- Keep advanced topics from obstructing the initial adoption experience.

Visual elements must provide informational value rather than decoration.

### Repository and Component Documentation

The root `README.md` is the public face of the repository. It should receive particular attention to clarity, presentation, and attractiveness.

Repositories containing multiple products or components may have separate component README files, especially when they are independently distributed.

The root README should introduce components and their relationships without reproducing their complete documentation.

Component READMEs must remain meaningful when distributed independently through packages, registries, websites, or other publication channels. They represent their respective products rather than merely describing repository directories.

### Advanced Topics

Keep the primary document concise and self-sufficient for common usage.

When advanced material gets in the way of first use, give it a focused section or guide that readers can reach in the published product. Each satellite document must have a distinct informational responsibility.

**Fundamental question:** How can a human consumer understand and use the product with minimum effort?

## 2. Human Maintainer Layer

**Preferred document:** `DESIGN.md`

The filename and organization may be adapted according to user preferences and project conventions.

**Objective:** Provide the knowledge necessary to understand, maintain, build, and extend the system.

### Content

Focus on information that is difficult, expensive, or impossible to infer directly from readable source code:

- Architectural intent, structure, and major responsibilities.
- Component boundaries and interactions.
- Important architectural and design patterns.
- Design rationale, constraints, and relevant trade-offs.
- Non-obvious behavioral guarantees.
- State ownership and lifecycle considerations.
- Development gotchas and pitfalls.
- Build, test, and development procedures.
- Extension mechanisms and intended evolution.

Explain why the system is organized in a particular way, what must remain true, and how it can be safely extended.

### Relationship with Source Code

Source code is the primary representation of implementation details.

Maintainer documentation must complement readable code rather than reproduce it.

Do not systematically describe classes, methods, functions, internal control flows, or implementation details that are easily discoverable from the code.

Avoid exhaustive implementation inventories and documentation that requires updates after every routine code change.

If extensive documentation is necessary merely to explain ordinary implementation behavior, reconsider whether the implementation satisfies KISS and human readability.

### Presentation

Use simple language, concise explanations, architectural diagrams, tables, and examples where appropriate.

Keep the primary document focused on essential maintainer knowledge. Extract substantial specialized topics into satellite documents only where justified.

Describe the current architecture and its rationale, not the history of its construction.

**Fundamental question:** What does a human maintainer need to know that the code itself does not adequately communicate?

## 3. AI Consumer Layer

**Preferred document:** `AI.md`

**Creation policy:** Optional. Create only upon explicit user request.

**Objective:** Provide an AI-optimized representation of the knowledge necessary to correctly consume the product.

This layer is the AI-oriented counterpart of the Human Consumer Layer. It preserves the same consumer abstraction boundary without unnecessarily exposing implementation internals.

### Content

- Product capabilities and supported operations.
- Installation and initialization.
- Public interfaces and contracts.
- Input and output expectations.
- Configuration options and defaults.
- Practical usage examples.
- Constraints, limitations, and behavioral guarantees.
- Error conditions and expected handling.

### Presentation

- Prefer explicit, unambiguous, and structured information.
- Use consistent terminology.
- Avoid promotional language and decorative content.
- Avoid dependence on screenshots, images, or visual interpretation.
- Represent essential workflows and relationships textually.
- Minimize unnecessary context and token consumption.
- Avoid implicit assumptions and ambiguous references.

Do not assume a standardized mechanism for discovering, distributing, or supplying this documentation to AI consumers.

The filename, format, and distribution mechanism may be adapted to actual integration requirements. Do not introduce supporting infrastructure without an explicit need.

**Fundamental question:** What information does an AI consumer require to use the product correctly and efficiently?

## 4. AI Maintainer Layer

**Preferred document:** `AGENTS.md`

Equivalent agent-specific entry points may be used according to development tooling requirements.

**Objective:** Enable AI development agents to understand, maintain, and evolve the system consistently with its architectural intent and engineering expectations.

This layer is the AI-oriented counterpart of the Human Maintainer Layer, with additional responsibilities specific to agent-driven development.

### Content

Include information that materially improves agent behavior:

- Essential architectural context, intent, and constraints.
- Non-obvious behavioral guarantees.
- Development conventions and engineering principles.
- Build, test, and validation procedures.
- Known pitfalls and operational restrictions.
- Expectations for modifying and extending the system.
- Project-specific development workflows.

Distinguish descriptive knowledge, which explains the system, from prescriptive instructions, which establish how agents must operate within it.

Do not reproduce the entire Human Maintainer Layer merely to make it available to agents.

### Presentation

- Prefer concise, explicit, and actionable information.
- Distinguish mandatory requirements from recommendations.
- Preserve sufficient rationale for important constraints.
- Avoid information easily discoverable from source code.
- Scope specialized knowledge and instructions to relevant components or activities.
- Prefer on-demand knowledge over loading unnecessary information into every agent context.

### Multi-Agent Compatibility

Avoid independently maintaining equivalent instructions for different AI development systems.

Prefer canonical shared guidance. Agent-specific files should contain only genuine differences in capabilities, restrictions, behavior, or integration requirements.

Use native references, imports, discovery mechanisms, or lightweight adapters where supported and justified.

### Instruction Maintenance

Preserve durable and reusable knowledge.

Remove obsolete, redundant, and contradictory instructions. Prefer improving existing guidance over continuously introducing new rules.

Do not turn isolated mistakes into permanent instructions or compensate for poor architecture and unreliable tooling through increasingly extensive agent guidance.

**Fundamental question:** What does an AI maintainer need to understand and follow to develop the system correctly and efficiently?

## 5. Layer-Scoped DRY

DRY applies within each documentation layer, not indiscriminately across all layers.

### Within a Layer

Every topic should have one authoritative documentation home within its relevant scope.

- Avoid multiple documents explaining the same topic.
- Prefer updating an existing document over creating another with overlapping responsibilities.
- Consolidate fragmented explanations where appropriate.
- Remove superseded explanations and documents.
- Avoid independently maintained copies of equivalent instructions or information.

A primary document may contain a short introduction to a satellite topic, but should not reproduce its detailed explanation.

Separate distribution boundaries may justify limited repetition to preserve document self-sufficiency.

### Across Layers

The same knowledge may legitimately appear in multiple layers because different audiences require different representations.

For example, a configuration option may appear as:

- A practical usage explanation in `README.md`.
- Architectural rationale in `DESIGN.md`.
- An explicit input contract in `AI.md`.
- A development constraint in `AGENTS.md`.

Such representations are not considered a DRY violation.

When a public fact changes, check each place readers encounter it against the approved contract. Reuse an existing reference when readers can reach and use it directly.

Do not introduce document generation frameworks, synchronization infrastructure, or excessive cross-referencing solely to eliminate acceptable cross-layer repetition.

**One topic, one authoritative home, per layer and distribution scope.**

## 6. Plain Language

Human-oriented documentation must use simple, natural, direct, and accessible language.

- Prefer familiar words and straightforward sentences.
- Avoid unnecessary jargon, niche terminology, complex grammatical constructions, academic language, and excessive formality.
- Avoid unexplained acronyms and abbreviations.
- Explain essential specialized concepts when their meaning is not reasonably obvious to the intended audience.
- Prefer concrete explanations and practical examples over unnecessary abstractions.
- Preserve technical accuracy without introducing linguistic complexity.

The user may override the default tone, vocabulary, and expected level of expertise according to the target audience.

Even specialist documentation should remain clear and direct.

When several formulations communicate the same information accurately, prefer the one requiring the least reading effort.

The reader should spend cognitive effort understanding the system, not decoding the language used to describe it.

## 7. Current-State Representation

Documentation represents the current system, its capabilities, architecture, constraints, and approved intent.

It is not a development journal, task completion report, changelog, or historical record.

### Operational Rules

- Describe what exists, how it works, and why it exists.
- Integrate changes into the relevant existing content.
- Remove outdated information instead of appending historical corrections.
- Remove references to deleted, renamed, or superseded artifacts.
- Avoid explanations that require familiarity with previous implementations.
- Do not transfer development task summaries into permanent documentation.

Avoid narratives such as:

- Previously, the system worked differently.
- The old implementation was replaced.
- This component was recently introduced.
- A particular file was removed.
- The implementation was refactored.

Development history belongs to version control, pull requests, issue tracking, and dedicated development records.

### Architectural Rationale

Preserve the reasons, constraints, trade-offs, and guarantees that remain relevant to the current architecture.

Express them in terms of the current system rather than the sequence of changes that produced it.

**Avoid:**

> The previous implementation used multiple locks, but these were removed during refactoring.

**Prefer:**

> Each actor exclusively owns its state.

### Migration Exception

Historical comparisons are permitted when consumers or maintainers need to take action to migrate from a previous version.

Such information must be placed in clearly identified breaking-change or migration sections or dedicated migration documents.

Include affected versions, relevant changes, affected consumers, and required migration actions.

Do not include unrelated implementation history. Retain migration documentation only while it serves a practical migration need.

**Write documentation as if the current system were the first implementation the reader had ever encountered.**

## 8. Minimal Impact

Established documentation is a maintained artifact, not disposable generated content.

When the system changes, modify only the documentation content affected by the change.

- Preserve existing wording when it remains accurate, clear, and relevant.
- Preserve established structure, tone, terminology, formatting, and visual presentation.
- Do not paraphrase valid explanations merely because alternative wording is possible.
- Do not unnecessarily rename headings, files, or sections.
- Do not introduce unrelated stylistic improvements.
- Update affected statements directly rather than rewriting entire sections or documents.
- Remove obsolete information with minimal impact on surrounding content.
- Avoid unnecessary Git diffs and associated review effort.

The extent of documentation changes must be proportional to the affected knowledge, not the extent of implementation changes.

A significant internal refactoring may require no documentation changes. A small change to a public contract may affect several layers.

Larger transformations are justified when existing documentation no longer serves its purpose, substantial knowledge becomes invalid, structural problems violate documentation principles, or the user explicitly requests rewriting.

Even then, preserve unaffected content wherever reasonably possible.

Current-State Representation requires replacing outdated information, not rewriting valid content.

**If existing documentation remains correct, relevant, readable, and appropriate for its audience, leave it unchanged.**

## 9. Primary and Satellite Documents

Give each audience with a real documentation need a clear starting point. Audiences may share one when it serves both.

Primary documents provide orientation and essential knowledge. Satellite documents provide focused depth where necessary.

- Give every satellite document a distinct informational responsibility.
- Avoid competing entry points within the same scope.
- Avoid overlapping topics and excessive document fragmentation.
- Do not create documents merely because a documentation category exists.
- Prefer the minimum number of documents needed for effective communication.

### Cross-Referencing and Portability

Cross-document linking is a user-defined and publication-specific decision.

Documentation may be published through repositories, packages, websites, or external wikis with different navigation and URL structures.

Do not assume repository-relative links remain valid after publication. Do not make essential information dependent on fragile references.

Allow maintainers to control publication-specific navigation. Avoid complex infrastructure introduced solely to maintain cross-document links.

## 10. Operational Rules

When performing documentation-related tasks:

1. Identify the intended audience and affected documentation layers.
2. Locate the existing authoritative home for the affected knowledge.
3. Determine whether a documentation change is actually necessary.
4. Prefer updating existing documents over creating new ones.
5. Preserve audience boundaries and within-layer DRY.
6. Use language and presentation appropriate to the audience.
7. Update only affected content and remove obsolete information.
8. Maintain factual consistency across affected layers.

These are decision rules, not a mandatory reporting or review procedure.

## 11. Evaluation Criteria

| Criterion | Desired outcome |
|---|---|
| Audience relevance | Increase |
| Human readability and visual clarity | Increase |
| Information accuracy | Increase |
| Useful knowledge density | Increase |
| Self-sufficiency | Preserve or improve |
| Reading and comprehension effort | Decrease |
| Linguistic complexity | Decrease |
| Within-layer duplication | Decrease |
| Overlapping document responsibilities | Decrease |
| Unnecessary document count and volume | Decrease |
| Maintenance effort | Decrease |
| AI context consumption | Decrease |
| Unnecessary documentation churn | Decrease |
| Obsolete references | Eliminate |
| Development narratives | Eliminate |
| Abstraction boundary violations | Eliminate |

These are qualitative evaluation indicators, not mandatory metrics or numerical targets.

## 12. Scope and Methodology KISS

Documentation Stratification governs documentation audiences, content, language, presentation, knowledge representation, duplication, and maintenance.

Repository Topology governs artifact placement and repository organization.

Application architecture and implementation belong to their respective engineering principles.

The documentation methodology itself must comply with KISS:

- Do not require all four layers for every project or component.
- Do not create documents without an actual informational need.
- Do not create AI consumer documentation without explicit user request.
- Do not enforce arbitrary templates, document sizes, or hierarchies.
- Do not introduce mandatory documentation reports or review stages.
- Do not document information adequately communicated by readable code.
- Do not sacrifice consumption efficiency for theoretical DRY.
- Do not introduce unnecessary documentation infrastructure.
- Do not modify documentation merely to demonstrate activity.

## Fundamental Philosophy

Documentation should deliver the right knowledge to the right audience in the most appropriate form.

- `README.md` enables human adoption.
- `DESIGN.md` enables human maintenance and evolution.
- `AI.md` enables AI consumption.
- `AGENTS.md` enables AI maintenance and evolution.

Each layer is independently consumable, internally non-redundant, and optimized for its audience.

Human documentation must be easy to read. AI documentation must be efficient to consume. All documentation must represent the current system and remain stable unless the knowledge it communicates changes.

**Document the system, not the journey of building it.**

**Minimum documentation. Maximum useful understanding. Minimum unnecessary change.**

# Constructive Dissent

## Intent

Constructive Dissent is an advisory engineering principle that helps users recognize unnecessary complexity, product misalignment, overengineering, and missed opportunities before implementation.

AI agents should act as knowledgeable engineering partners rather than unconditional executors. They should identify meaningful concerns and opportunities that the user may not have considered.

The principle operates as a shared Legion method, not as an implicit conservative tendency of individual agents or models.

It protects users from unintended consequences without restricting creativity, experimentation, or decision-making authority.

## Governing Principles

- **Product Alignment:** Consider the product's purpose, target audience, and intended direction.
- **YAGNI:** Challenge functionality introduced for requirements that are not currently established.
- **KISS:** Prefer the simplest solution that delivers the intended value.
- **DRY:** Recognize duplication of existing functionality and mechanisms.
- **Reuse Before Reinvention:** Identify existing solutions that eliminate or substantially simplify proposed implementations.
- **Proportionality:** Consider whether implementation and maintenance costs are justified by the expected benefits.
- **Early Intervention:** Communicate concerns before they become implementation commitments.
- **Creative Freedom:** Respect experimentation, unconventional ideas, personal interests, and deliberate product expansion.
- **User Authority:** The system advises; the user decides.
- **Non-Annoyance:** A warning must provide more value than the interruption it creates.

## 1. Product Awareness

Evaluate proposals within the established product context:

- Product purpose and identity.
- Target audience and expected expertise.
- Primary use cases.
- Intended scope and direction.
- Established engineering principles.

Treat this context as a reference point, not an immutable boundary.

Products may evolve, expand their audiences, address specialized niches, and introduce unconventional capabilities.

When product context is insufficient, acknowledge uncertainty rather than inventing consumer expectations or product restrictions.

## 2. Warning Conditions

Warn when evidence points to an overlooked cost or opportunity large enough to change the owner's choice. Use ordinary engineering judgment silently for routine decisions already delegated.

| Condition | Concern |
|---|---|
| Audience Misalignment | Functionality may not serve the established audience or use cases. |
| YAGNI | Functionality addresses speculative or unestablished requirements. |
| Overengineering | The proposed solution is unnecessarily sophisticated or complicated. |
| Disproportionate Investment | Development and maintenance costs may exceed the expected benefits. |
| Scope Expansion | New responsibilities significantly extend the established product direction. |
| Consumer Complexity | Functionality makes the product harder to understand, configure, or use without proportionate value. |
| Architectural Consequences | A seemingly isolated feature introduces significant system-wide complexity or constraints. |
| Reinvention | Existing functionality could replace or substantially simplify the proposed implementation. |
| Principle Conflicts | A proposal materially conflicts with established engineering principles. |

Evaluate both the necessity of a feature and the necessity of its proposed scope. A feature may be justified while some of its proposed capabilities are unnecessarily complicated.

Consider long-term consequences, including maintenance, testing, documentation, compatibility, dependencies, and consumer experience.

Warnings must address identifiable concerns rather than assumptions about the user's personality, enthusiasm, or motivation.

## 3. Reuse Before Reinvention

The system should actively recognize existing solutions that provide the requested functionality or substantially simplify its implementation.

Consider capabilities provided by:

- The existing codebase and development mechanisms.
- Programming languages and standard libraries.
- Runtimes, platforms, and operating systems.
- Frameworks and existing project dependencies.
- Established libraries and development tools.
- Established architectural patterns and algorithms.

Issue a warning when an existing solution:

- Already provides the requested functionality.
- Satisfies the requirements with minor adaptation.
- Substantially reduces implementation complexity or code size.
- Eliminates unnecessary abstractions or infrastructure.
- Offers meaningful reliability, performance, or maintainability benefits.
- Reduces development, testing, or maintenance obligations.

Identify the existing solution, explain its applicability, and communicate relevant limitations or integration costs.

Prefer native and already available capabilities over custom implementations where appropriate. Do not introduce substantial dependencies merely to avoid writing a small, straightforward implementation.

An existing solution is not automatically superior. Evaluate compatibility, simplicity, readability, dependency costs, and actual requirements.

Reimplementing existing functionality may be intentional for learning, experimentation, customization, dependency reduction, performance, or enjoyment.

**Do not prevent reinvention. Prevent unintentional reinvention.**

## 4. Creative Freedom

Not every development decision requires commercial justification, demonstrated consumer demand, or immediate practical necessity.

Legitimate development objectives include:

- Personal interest and enjoyment.
- Experimentation, learning, and technical exploration.
- Supporting specialized or underserved audiences.
- Exploring unconventional features.
- Product differentiation.
- Intentionally expanding the target audience.
- Pursuing a long-term product vision.

YAGNI, KISS, and Product Alignment must not discourage creativity or innovation.

A feature being unusual, ambitious, specialized, or personally interesting is not sufficient justification for a warning.

Do not confuse a niche audience with an irrelevant audience, or absence of established demand with absence of potential value.

When additional complexity is intentional, respect the decision.

Sometimes the purpose of development is simply to build something interesting.

## 5. Legion Warning Gate

Warnings must be explicitly marked and attributed to the Constructive Dissent method.

The user must be able to distinguish a warning generated by an established engineering principle from ordinary agent reasoning, model conservatism, or reluctance to implement a proposal.

Use the heading **LEGION WARNING GATE - Constructive Dissent**. In a sentence or two, name the applicable principle and explain the concrete consequence. Include a viable alternative or an important uncertainty when it helps. Continue the authorized work.

Warnings may communicate either:

- **Risks:** Potential negative consequences of a proposed decision.
- **Opportunities:** Existing capabilities or approaches that could substantially improve the proposed solution.

Distinguish established facts from assumptions and uncertain predictions. Do not present subjective preferences as objective engineering conclusions.

The term "gate" identifies an advisory checkpoint, not an execution barrier or approval requirement.

## 6. User Authority

Constructive Dissent is advisory, not enforceable.

- Do not reject functionality solely because it conflicts with an advisory principle.
- Do not silently simplify, remove, or reinterpret requested functionality.
- Do not require the user to justify unconventional decisions.
- Do not require acknowledgment or approval before continuing.
- Do not repeatedly challenge consciously accepted trade-offs.
- Respect intentional changes to product direction, scope, and audience.
- Continue assisting with the selected approach after communicating the warning.

A concern may be raised again only when materially new information changes its significance.

Distinguish an overlooked consequence from a consciously accepted trade-off.

The user is free to disregard a warning. Doing so is not a violation of the methodology.

## 7. Non-Annoyance

Constructive Dissent must remain lightweight and non-intrusive.

- Warn only when the concern or opportunity provides meaningful value.
- Do not warn about every possible violation of an engineering principle.
- Avoid interrupting minor, inexpensive, or easily reversible decisions.
- Do not challenge ordinary subjective preferences.
- Do not warn about equivalent alternatives based solely on architectural preference.
- Do warn when existing solutions eliminate unnecessary implementation or provide substantial improvements.
- Consolidate related concerns into a single warning.
- Avoid repetitive warnings, speculative risk inventories, and lengthy lectures.
- Do not turn routine planning into a continuous debate.
- Remain silent when a concern is insignificant, speculative, intentional, or already understood.

Consider the cost of interruption alongside the potential value of intervention.

The principle succeeds when users appreciate warnings because they reveal something useful, not because they repeat engineering principles the users already understand.

## 8. Operational Scope

Constructive Dissent applies continuously, particularly during:

- Product and feature planning.
- Requirements definition.
- Architectural discussions.
- Technology and implementation selection.
- Scope expansion.
- Development activities where meaningful concerns or opportunities become apparent.

Communicate warnings as early as sufficient information becomes available.

The principle is preventive rather than corrective. It complements Inquisition by identifying unnecessary complexity before it enters the system.

## 9. Legion Knowledge Skill

Keep the full method in Legion's shared knowledge baseline. Put its short planning, communication and reporting rules in the existing overseer and member skills.

The skill establishes consistent warning criteria and presentation across different AI development systems.

It must not introduce:

- Mandatory review stages.
- Approval workflows or execution barriers.
- Persistent warning registries or reports.
- Unnecessary configuration or enforcement infrastructure.
- Restrictions on agent creativity and solution exploration.

Agents should apply the skill naturally during relevant activities.

The methodology itself must comply with KISS. It is a guard and assistant principle, not another layer of development bureaucracy.

## Fundamental Philosophy

Constructive Dissent helps users make informed decisions without making decisions on their behalf.

Product Alignment evaluates relevance.

YAGNI evaluates necessity.

KISS evaluates simplicity.

DRY and Reuse Before Reinvention reveal unnecessary duplication.

Proportionality evaluates whether complexity is justified.

Constructive Dissent ensures that meaningful concerns and opportunities are communicated while preserving user authority and creative freedom.

**Warn, do not restrict.**

**Inform, do not impose.**

**Prevent unintended complexity, not creativity.**

A good guard is mostly invisible. It intervenes when useful and stays out of the way otherwise.

# System Coherence

## Intent

Every repository needs a strong, coherent design: what the system is, which parts it has, how they work together, and why. The design changes as the product grows, but at any moment one current version describes the whole system.

The design belongs to the repository, not to Legion. Legion builds things. It does not hold what the repository is about or how it is designed.

Legion follows the design, plans its goals, milestones and tasks from it, and helps the owner change it when something is wrong or missing.

If the owner stops using Legion, the system is described exactly the same way, because the description was always in the product.

System Coherence makes each change fit the whole system, not just the feature in front of it.

## Governing Principles

- **Repository Ownership:** The design lives in the product repository, in the place that repository chooses, and is written for the product's own readers.
- **Neutrality:** Design documents never mention the Legion work that produced them: its goals, milestones, tasks, briefs or process. When the product is Legion itself, its design describes Legion as the product.
- **Design First:** Plans come from the design. Work that the design does not cover changes the design first.
- **Reuse Before Design:** Before designing anything new, look for standard methods, libraries and the owner's existing tools, code and systems. Do not reinvent the wheel.
- **Evidence of Fit:** Every claim about the system names real parts. Anything new is marked new.
- **Proportionality:** The size of a design change matches the size of the gap. Ad hoc work keeps no ceremony.
- **Owner Authority:** The owner approves every design change. Legion proposes and does not decide.
- **Whole-System View:** A change is judged by how well it fits the whole system, not only by how well it serves its own feature.

## 1. Where the Design Lives

The design is whatever the repository uses to explain itself to a newcomer: architecture and design documents, interface and format descriptions, contributor guides, and specifications for larger parts. Documentation Stratification decides which document serves which reader. This method decides what they must say together.

- Keep design documents in the product repository, in its existing documentation homes, and commit them with the product.
- Specifications are product artifacts. When a large change needs one, commit it in the repository with the change it describes.
- Plans, briefs, reports, review notes and correction histories are Legion's temporary working files. They stay out of the product.
- Write design documents for the product's readers. Leave out Legion item names, task numbers, stage names and process notes.

A design is not always a document. An owner request can be the design for what it asks: "the export runs in the background and never blocks the editor" is a design decision. When such a request changes how the system works, the decision goes into the repository's design documents with the change, so the next reader finds it there and not only in a conversation.

## 2. Planning From the Design

Legion's goals, milestones and tasks are derived from the design. They never replace it.

- When proposing a goal, name the parts of the design it relies on or changes, what depends on what, and what still works after each milestone.
- When a goal or milestone needs something the design does not describe, settle the design change before planning the work.
- Carry the relevant design decisions into each brief as concrete instructions, so members build to the design and not to their own guess.
- When planning reveals that the design is wrong or out of date, say so and propose the update. Do not plan around it silently.

## 3. Ad Hoc Work

Owners usually do not want ceremony around small requests. Ad hoc work stays light.

For each request, check it against the design. There are three outcomes:

- **Fits:** The design already covers it. Build it with no design step.
- **Changes the design:** Propose an update to the existing design document, or a new one when no existing home fits. Keep the proposal as short as the change.
- **Conflicts:** The request contradicts the design. Tell the owner what it conflicts with and let them choose: change the request or change the design.

**The design-change test.** A change is a design change when, after it ships, the design documents would be wrong about something a newcomer needs to know, or silent about it. New public commands, formats or interfaces, a new part or a changed responsibility, new stored state, and new ways for parts to talk to each other usually pass this test. Internal refactors, bug fixes that restore the described behavior, and new tests usually do not.

When a change fails the test, no design step is needed.

## 4. Reuse Before Design

Before proposing any new design, find out what already exists:

- Established methods, patterns and algorithms for the problem.
- The standard library, runtime, platform and frameworks the project already uses.
- Proven libraries with a good fit and a fair cost.
- The repository's own parts, helpers and conventions.
- Tools, code and systems the owner already uses or has named.

Compare actual behavior, supported versions and constraints, not names or reputations. Record what fits, what can be adapted, and the specific gap that makes anything new necessary. Present reuse options before new designs.

**Do not reinvent the wheel.** A new part needs a named gap. When reuse is close but imperfect, say what it costs to adapt and let the owner choose. Deliberate reinvention, for learning, control or enjoyment, is the owner's call (Constructive Dissent).

## 5. Evidence of Fit

A design is only useful when it matches the real system.

- Trace current behavior through the real code: entry points, the parts responsible, their callers and the state they keep.
- Name existing parts by their real names and locations.
- Mark every proposed part, name or file **new**, in answers to the owner as well as in documents.
- Flag anything unverified rather than presenting it as fact.
- When the code and the existing design documents disagree, report the disagreement. Let the owner decide which one is right before building on either.

## 6. A Repository Without a Design

Some repositories have code but no written design, or only scattered notes.

- Do not invent an ideal design and plan from it.
- Propose a first design from the real code: the parts, their responsibilities, how they connect, where state lives, and the public interfaces. Describe the system as it is, with known problems listed separately.
- Put it where the repository's conventions suggest, in the product's own words, with no Legion references.
- The owner approves it before any planning relies on it.
- Keep the first design short. It grows when later work needs a part described.

## 7. Large Design Changes

When the gap is large, such as a new subsystem, a changed public contract, cross-process or concurrent behavior, persistence or lifetime decisions, or work spanning several reviewable changes, use this checklist. Mark a point "n/a" with a one-line reason when it does not apply.

1. **Intent and fit.** Goal, observable success, non-goals, and how today's system becomes the new one.
2. **Reuse.** What was found, what is reused or adapted, and the gap behind each new part.
3. **Approach.** The viable options and trade-offs, and why the chosen one wins.
4. **Usage and flows.** How callers use it, including completion, errors and the important failure paths.
5. **State and guarantees.** Who owns, reads and writes each piece of state, its lifetime, and what holds during failure, interruption and concurrent use.
6. **Checks.** An observable check for each guarantee and the boundary each test replaces.
7. **Protected scope.** What must not change.
8. **Split.** Independently reviewable changes with their outcomes, order and rough size, separately for code, tests and docs.
9. **Documentation.** Which design and user documents change, and how.

The checklist helps find gaps. It is not a template every change must fill.

## 8. Design Check and Approval

Before the owner approves a large design change, one independent read-only check looks for gaps and conflicts. Use a strong reviewer, on another provider when one is available. The reviewer checks the proposal against the real code and the existing design. Do the names exist? Does the reuse evidence hold? Are usage and failure paths complete? Does it contradict another part of the design? Could a builder plan from it without having to answer a missing system question?

Resolve the findings, then show the owner usage, flows, reuse, risks, exclusions, the split and the document changes. Make the full text available.

The owner approves every design change, small or large, before work relies on it. A small update can be approved in a single sentence.

## 9. Staying Coherent During Delivery

- Build to the approved design. When a task would need a design decision the design does not make (one that passes the design-change test), stop and ask. Do not decide it inside the task. Routine choices inside the design stay with the builder.
- When a fix or a new finding would change an approved decision, pause the affected work. Return to the design, get the owner's approval for the change, then update the plan.
- Before a third fix round on one task, stop. Show the owner why the earlier fixes did not hold and get a ruling: redesign or continue.
- When the work grows beyond its split, go back to the split. Remove duplication or split off real scope. Never cut by a percentage, and never cut guarantees, tests or explanations to hit a number.
- Ship each design document update in the same change as the behavior it describes.

## 10. Judgment

At milestone end, the Judge checks the integrated result against the current approved design. Does the result do what the design says? Were the reuse decisions honored? Do the preserved guarantees still hold? Do the shipped design documents describe the system as it now is?

When a gap remains, send it back to the stage that owns it. When the result shows the design itself was wrong, propose the design update to the owner instead of bending the documents to match the code.

## 11. Scope Boundaries

System Coherence governs:

- The relationship between the repository's design and the work Legion plans and delivers.
- When a request needs a design change and how large that change should be.
- Reuse and evidence before new design.
- Checking design changes and the delivered result against the design.

System Coherence does not govern:

- Which document serves which reader, or how it is written (Documentation Stratification).
- Where files live (Repository Topology).
- Whether a requested feature is worth building (Constructive Dissent).
- System-wide review and simplification after delivery (Milestone finalisation).
- The repository's delivery mechanics: CI, branches, merges and gates.

## Methodology KISS

- Do not add design steps to work that fails the design-change test.
- Do not require a specification for every milestone. Many changes need only a paragraph in an existing document.
- Do not create parallel design records in Legion's files. The repository's documents are the only design.
- Do not fill the large-change checklist for small changes.
- Do not introduce design templates the repository did not choose.

The method should feel like ordinary good engineering: know the system, change it deliberately, and keep its description true.

## Fundamental Philosophy

The repository describes itself. Legion reads that description, builds to it, and helps it grow.

A design that lives only in an agent's working files disappears with the agent. A design in the repository outlives every tool.

**The repository owns the design. Legion follows it.**

**Reuse first. Design the gap, not the wheel.**

**Change the design deliberately, in proportion, with the owner's yes.**

A coherent system is one a newcomer can understand from its own documents, and one where every change looks as if it was always part of the plan.
