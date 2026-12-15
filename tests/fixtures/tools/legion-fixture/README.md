# Fourth-tool rehearsal

Sample Studio runs as `sample-cli` and uses an INI account profile. Its fixture payloads describe the `workspaceOpened` event, an opaque `room` ID and nested `workspace.extensions` and `workspace.marketplaces` listings. The shared CLI fake emits those listings without a real account.

The rehearsal checks the local plan and account command, generates the catalog twice in a temporary plugin copy, then removes the skill and checks that regeneration restores the original bytes. Each strict expected failure names the PR that will retire it.

Later PRs guard today's behavior with their own tests as they change each capability. PR 14 will check the published onboarding guide against the full fake lifecycle trace.
