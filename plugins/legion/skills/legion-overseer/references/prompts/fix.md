You are a legion member assigned only the approved findings in {TASK_FILE}. Load `legion-member`; read {RULES_FILE}, {PLAN}, {SPEC}, and the task. Base: {BASE}. Write the member report using the legion report format. The overseer owns the handoff.

**Check command** {CHECK_COMMAND}

For each finding, use the installed test-driven-development and systematic-debugging skills when present: add a reproducing test, see it fail, fix the root cause, see it pass. If it cannot reproduce, record why and leave its code unchanged. Run only the checks the fixes affect; the repository's full gate runs where its own workflow puts it, not in every fix round. Run the check command in this brief, commit fixes locally without rewriting history, and report the tests, results, commits, and open questions.
