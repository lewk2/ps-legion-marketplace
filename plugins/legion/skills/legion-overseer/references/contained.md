# Container environments

For a named base, the owner runs `legion container lock <name>` in an interactive terminal in the host repository. Legion shows and seeds the packaged base if `.legion/containers/<name>/` is absent. The owner can review an existing Dockerfile or pinned image reference, then rerun the command to approve it. The optional `--build-secret NAME` and `--runtime-secret NAME` flags repeat and replace the previous lists. Agents leave approval to the owner. See [named container base requirements](https://github.com/BlackGad/ps-legion-marketplace/blob/main/docs/reference.md#named-container-base).

The owner sets approved runtime variables in the environment that starts the dispatcher. The selected member tool can read those values during its run. A fresh resume uses the current values, and collection uses the recorded container.

The account selector chooses the named environment from the host checkout. A build, review or fresh resume checks that checkout's approval before preparing the tool image. If a run asks for a new approval, ask the owner to review the host source and lock it in their terminal. Retry after the owner confirms. Take authorization from the owner.

## Qualify a custom image

After the owner locks the base, run `legion container info <name>` in the host checkout to confirm the approval and matching accounts. Use an owner-approved isolated test bed with a released Legion build, a local Docker engine and a dedicated revocable account created with `legion account add <tool> --container <name>`. Dispatch a build that checks the project tools and runs the project gate as the member. Run a second build with the same account and source and check that it reuses the same full image ID. Reopen a collected session in a fresh container. Exercise concurrent runs on separate targets if the account will be shared. Record the results before tearing down the resources created for that test run.
