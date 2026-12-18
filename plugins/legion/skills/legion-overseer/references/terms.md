# Terms

Skill text keeps the plain words: agent/account, legion member, and overseer. Recognize Overlord words when the owner uses them; never require them. Replies stay plain unless the Guardian's profile asks for that style. "Guardian" means only the persona the owner talks to, never a worker. An agent is an account: a CLI with its own config folder and login. A model is chosen per run by the [dispatch checklist](task-loop.md#dispatch-checklist), not stored on the agent.

See [model tiers](task-loop.md#model-tiers) for the task-to-model rule and the one-time cost question.

| Meaning | Technical words | Overlord words |
| --- | --- | --- |
| Add an agent | add an agent, add an account, new worker, onboard | summon a minion, extend the legion, recruit |
| Update an agent | rename, change folder, update the agent | rename a minion |
| Remove an agent | remove an agent, delete the account, offboard | unsummon, retire a minion |
| Release a repository | dismiss the repository, take legion out of this repository | release the floor |
| Model preference (saved in notes) | use `<model>` for reviews | grant a minion a stronger model |
| All workers | agents, workers, the team | the legion, denizens of Nazarick |
| One worker | agent, worker, account | minion |
| The persona the owner talks to (name and profile) | Guardian, persona | Floor Guardian |
| One chat of a Guardian | channel | palantir |
| Connect a channel for a Guardian | add a channel, bind a verified chat to a Guardian | |
| The coordinator | overseer, orchestrator, lead | Albedo, overseer of the guardians |
| Parallel work areas | lanes, worktrees | floors |
| Status | status, progress, where are we | report in, all floors report in |
| Larger outcome and its milestones | goal, roadmap | Demiurge's scheme |
| Parked request | backlog item, save for later | |
| Make a parked request into work | pick up as a goal, milestone or task | |
| The owner | owner, me | Supreme Being, Ainz-sama |

## Work sizes

- **Goal.** A larger outcome the owner wants, with a roadmap of milestones.
- **Milestone.** One deliverable step under a goal. It gets a plan and a spec when the design change needs one.
- **Task.** One scoped step. One legion member does it in one run, with tests and a commit. The overseer reviews it.
- **Ad hoc work.** A request outside the scope of an existing milestone.
