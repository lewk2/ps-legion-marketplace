# Import the Legion baseline

Use the hub announced by the session-start hook or resolve it as in [consult.md](consult.md). If the hub or wiki plugin is missing, [record why the import is pending](#report-the-result) and stop the import. Use the installed wiki workflows or their conversational equivalents. Confirm they target this same hub before changing it.

## Completion record

`<hub>/.legion-baseline.json` has `{"checkpointId": "sha256:<64 lowercase hex>", "topic": "legion-baseline-<first 12 hex>"}`. The topic is eligible for lookup only when both fields agree and the named directory exists directly under `<hub>/topics/`. Reject linked topic directories. A missing or invalid record leaves readers with owner evidence only.

## Import and switch

1. Verify `baseline/docs/knowledge/legion-baseline/` under the installed skill directory using `bin/llm-wiki checkpoint verify <bundle> --json` from the installed wiki plugin. Checkpoint import refuses blocked bundles. Legion also requires audience `public`, status `passed` and zero overrides. Derive the topic name from the verified full checkpoint ID. If that ID is already completed and active, stop without writes.
2. Claim `<hub>/.legion-baseline-import/` with exclusive `Path.mkdir()`. Write `holder.json` with `host`, `sessionId`, `pid` and `startedAt` (session process start time in UTC).

   A matching host and session ID resume their own claim and refresh the process details. For any other claim, keep consulting. When the holder is confirmed stopped on its host, tell the owner in one line that the claim is stale. On their yes, recheck and clear it during a pause in other imports. If `holder.json` is missing or unreadable, confirm all other importers have stopped. A hub replicated across machines needs one designated importing overseer.

   Once you hold the claim, re-read the completion record. Stop if it already names this live baseline or its fields are malformed. Release your claim on success or a handled stop.

3. Check the target slug in `wikis.json`, `topics/` and `topics/.archive/`. Reject links and junctions at managed paths. For a free name, use wiki `init`, answering its “What is this wiki about?” question with “Legion's public lessons and methods”, to create and register `topics/legion-baseline-<12 hex>/`. Write `.legion-baseline-owner` there with the full verified ID before ingest. Resume an existing topic only if the receipt matches, the active registry entry points there and the archive path is free. A target that this claim created, holding only init files and no receipt, is its own interrupted work; the holder removes it and starts this step again. Leave any other occupied target untouched and stop.
4. Run `checkpoint import <bundle> --wiki <topic>`, which ingests the five files and dedupes by checkpoint ID. Then run `compile --wiki <topic>` using only that checkpoint as evidence. Cite its sources with topic-relative links and link to the Method index in the raw copy of `project-knowledge.md`.
5. If the old record names a live predecessor, confirm its receipt matches the record and the registry points there. Run `archive topic <previous-topic>` to update the registry, hub index and both logs. If already moved, require the matching archived receipt, no live copy and a registry path matching the live or archived location. Finish missing archive updates. Stop on any other archive collision, unclear ownership or conflicting registry path.
6. Publish the completion record last using a temporary file in the hub and atomic replacement. Re-read it before releasing the claim.

## Report the result

Record the result in the handoff. For a pending import, record the reason and what will let it resume. Continue research using [the same lookup order](consult.md). Use the console and connected channels as the owner directs.

- **Success** Say `Legion baseline <id> imported.` if the owner's notes ask for knowledge updates.
- **Pending** Tell the owner which step is waiting or failed. Point to [setup](llm-wiki-setup.md) for a missing hub. A session with the wiki plugin can resume once the blocker clears.

## Verification

### Guided baseline switch

For import or consult changes, use the shipped baseline as A. Copy its source into scratch, edit one lesson and remove another for B.
Rebuild and seal B as `docs/knowledge-sources/legion-baseline/README.md` describes. Use an isolated hub with a checksummed owner topic that overrides the changed lesson in one case.
Run the check with `HOME` (and `USERPROFILE` on Windows) set to a scratch folder whose `.config/llm-wiki/config.json` names the throwaway hub, so the owner's hub is never touched.

1. Import A and consult inside and outside the exception's scope. Run A again and compare the hub files, including the registry, topic and completion record. Confirm the second import wrote nothing.
2. Put an owner fixture at B's intended name. Attempt B and confirm the fixture and A are unchanged. Set the fixture aside, then pause after B is registered and compiled, before archiving A. You can simulate a holder and a contender. Check that the contender writes nothing and the hook and lookup still use A.
3. Resume the holder. Confirm A is archived under its original name and B is indexed before the record names B.
4. Repeat with the real wiki plugin. Use native `init` and `checkpoint import`, compile and query with `--wiki <topic>`. Verify the archive and that the answer from `query --wiki <topic>` agrees with a direct read of the compiled pages. Check that the owner exception wins in scope, B applies elsewhere, and the withdrawn rule is absent in query and after a full compile. Compare fixture checksums and confirm the claim is gone.
