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
