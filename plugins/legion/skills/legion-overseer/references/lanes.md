# Parallel lanes

Run as many lanes as there is independent work (owner notes may set a cap), each in its own worktree `.legion/temp/t<N>/` on a branch named `t<N>`. Split by owner type and disjoint files, not by equal task counts. Name file ownership in each task prompt. If two tasks change the same owner or lifecycle path, run them sequentially. A legion member needing another lane's file stops and reports the dependency; the overseer resolves it.

When the [task loop](task-loop.md#check-ownership) calls for a local full suite, by default allow two lanes to run the full test suite at once, or divide the test workers among the lanes to stay within the same worker budget.

Dispatch planned tasks with the lane worktree as `request.worktree`. A build needs a linked worktree. Put its brief, report and logs under its own `.legion/temp/`. Supply local plans and any approved spec the lane cannot read yet through [dispatch attachments](task-loop.md#dispatch). Copy evidence out before removing the worktree.

In Private mode, a new lane or review worktree has no `.legion/`. Before dispatch, the overseer copies `.legion/configuration/` and `.legion/scripts/` from the main tree into the same paths in the worktree. The copies are for the overseer's own gate runs in that worktree, not for members: every member runs in a private checkout, and in Private mode members receive no `.legion/` files (in Shared mode the tracked `.legion/` files come with the commit). Script or rules changes go through the main tree. Shared mode needs no copy. Git shares `info/exclude` across worktrees, so its `.legion/` entry keeps the copies and scratch ignored.

Review each lane's local commits and reports before integration. Cherry-pick into the working branch; preserve both handoff evidence sets and write one correct next action. Run affected indexed gates on the integrated tree. Close each dispatch as soon as its result is collected. Remove lane worktrees with plain `git worktree remove` only after needed reports and patches are archived. Never amend or force-push to resolve a lane collision.
