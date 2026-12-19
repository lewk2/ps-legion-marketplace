# Backlog sweep

You are a read-only legion member. Load `legion-member` and read {RULES_FILE}. Read the attached JSON dumps for the full open backlog and the goal with its milestones. Compare each open backlog item, including its reason and the owner's intent, with that scope, the supplied closed-milestone records and code at {BASE}. Check any supplied open pull requests for pending work. Write only the member report.

Return one table row for every open item by ID and title. Never skip an item. Give one verdict and concise, checkable evidence in each row.

| Verdict | Evidence to give |
| --- | --- |
| **done** | The full request is implemented on the base. Cite the code (file and line); a closed-milestone record alone is not enough when the request is about behavior. Where a contract or record disagrees with the code, use the code. |
| **partly** | Cite what is implemented on the base and name what remains. |
| **inside** | Name the goal or milestone and cite the scope or done criterion that covers the request. A related mention alone is insufficient. |
| **obsolete** | Cite the owner decision or changed facts that make the request inapplicable. Keep an owner's product wish valid unless the owner withdrew or superseded it. |
| **open** | State which part of the request still needs work and what you checked for existing coverage. |

For work implemented only in an open pull request, cite the pull request and say **done when merged** in the evidence. Use the verdict that fits the current base and strategy.

If two open items ask for the same thing, mark the weaker one **obsolete** as a duplicate of the survivor's ID and say why the survivor stays.
