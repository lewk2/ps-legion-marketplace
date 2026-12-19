<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/banner.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/images/banner-transparent.svg">
    <img alt="Legion" src="docs/images/banner.svg" width="640">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/BlackGad/ps-legion-marketplace/actions/workflows/tests.yml"><img alt="tests" src="https://github.com/BlackGad/ps-legion-marketplace/actions/workflows/tests.yml/badge.svg?branch=main&event=push"></a>
  <a href="https://github.com/BlackGad/ps-legion-marketplace/actions/workflows/integration.yml"><img alt="integration" src="https://github.com/BlackGad/ps-legion-marketplace/actions/workflows/integration.yml/badge.svg?branch=main&event=push"></a>
  <a href="https://github.com/BlackGad/ps-legion-marketplace/releases"><img alt="release" src="https://img.shields.io/github/v/release/BlackGad/ps-legion-marketplace"></a>
</p>

Your AI coding agent is fast until it hits a limit, forgets the plan or quietly approves its own mistakes. Legion turns your AI coding tools into one team that finishes real work on its own: an **overseer** keeps the plan and the record, **members** on your other subscriptions do the tasks, and you step in only for the decisions that are yours.

**Built for professionals.** If you are an experienced developer, Legion multiplies you. It is not a factory that builds projects for you: you keep the ideas, the direction and the architecture, and Legion takes the mechanical work off your hands and keeps it moving. Your experience is what keeps the product sound; without it, quality drifts no matter how many agents run. With it, you get a team that brings your ideas to life at your pace, not theirs.

![Before: one session stops at its usage limit while two other subscriptions sit idle. After: the overseer joins all of them and passes a handoff forward.](docs/images/d0-problem.png)

## Why I built Legion

I develop with several AI subscriptions at once, from different providers. Each one runs out of limits at a different time. Again and again my work stalled while one subscription was resting and the others sat idle, waiting for me to notice and move the work over by hand.

Long sessions also forget. A context compaction or a restart, and the plan, the decisions and who was doing what were gone. One agent doing everything was slow, and it reviewed its own work; when a different provider reviewed it, it caught more. Running several agents by hand fixed the speed but meant juggling terminals, worktrees and branches until I lost track. I wanted to step away from the desk and still steer from my phone. And the lessons I learned on one project were lost by the next.

I did not want a machine that writes software instead of me. I wanted my experience to drive the product while the mechanical work got done. So I built one overseer to do the part I kept doing badly. It keeps the plan and the record, hands each task to a member on whichever subscription has room, has another provider review the result when one is available, asks me only the real decisions, and carries what it learned to the next project. Legion is made for autonomous development with a high rate of success, and the way it works is distilled from my own development experience.

## What Legion gives you

![The owner directs the overseer, which leads Claude Code, Codex and Copilot members and saves a handoff for the next session.](docs/images/d1-hero.png)

### Work keeps moving across subscriptions

Bring every subscription you have, from any supported tool: today Claude Code, Codex CLI and Copilot CLI, with more on the way. The overseer balances tasks between them by fit, room left and cost, so when one account runs low the work simply goes on elsewhere. Providers and models mix freely in one team.

Each account on this machine also stays an ordinary CLI you can open yourself, outside the overseer and its members, for example to sign in or add a plugin to that one account. [Run an account's tool directly](docs/reference.md#run-an-accounts-tool-directly)

![The overseer sends a task to Codex, the subscription with the most room left, while Claude Code and Copilot have less room left.](docs/images/d2-balance.png)

### Choose where each member works

When you add an account, you also choose where its member runs. The overseer works with all of them in the same way:

- **On your machine:** quick to set up, with your own access.
- **In a container:** once Docker and your worker account are set up, you can get started in Legion's ready-to-use environment. Each task runs as an unprivileged user in a fresh container with its own checkout. The worker's dedicated account folder stays available across tasks, and the container can reach the network.
- **On another machine:** a Windows, Linux or macOS box you reach over SSH, which keeps the work off your desk and spreads it across hardware. One guided setup prepares a [Windows PC](docs/remote-windows.md) or a [Linux PC](docs/remote-linux.md).

Containers work with Claude Code, Codex and Copilot members. SSH workers support Claude Code and Codex members.

If your project needs its own tools, you can approve a base environment for its container workers to share. Legion checks that the project's definition still matches your approval and that the approved base is available in Docker before starting a task. You approve changes to the base, and Legion can still update the coding tool it adds. [Container environments](docs/reference.md#named-container-base)

### The overseer remembers

The plan, the decisions and the next step live in your repository, not in one chat. The overseer's own context stays small and clean because members do the heavy work. When a session ends or restarts, the next one, even in a different tool, reads the record and carries on where the last one stopped.

### A second opinion from another provider

Each result gets a fresh pair of eyes: a separate member reviews it before the work lands. By default, when you have an eligible account with another provider, the review goes there, so the blind spots of one model are caught by another. Otherwise, a separate account on the same provider reviews it.

![Work moves from Plan to Dispatch, Build, Review and finally Merge, which the owner approves.](docs/images/d3-flow.png)

### You decide what matters

You and the overseer agree on the goal and the plan; then it breaks the plan into tasks and keeps going until the milestone is done. It brings you only real decisions: a choice of direction, a cost that looks overlooked, a risk worth a yes. You also choose how finished work lands, as a pull request you merge or straight onto your branch.

### Steer from your phone

![A phone connected to the overseer, which leads its members.](docs/images/d4-remote.png)

Remote control is optional, for when you step away. Keep talking to the overseer from your phone, answer its questions and read its reports while the work goes on. Use Telegram or Microsoft Teams to talk to your Claude or Codex overseer. For Teams on Claude, your Team or Enterprise organization must allow the Legion channel. More channels are coming. Say "use Telegram" or "use Teams" and the overseer walks you through it. You can even talk instead of type: send a voice message and Legion learns to understand it, and on request answers back in a voice of its own, all on your own machine.

### Lessons that carry over

The overseer works the way I learned to work: a tidy repository, docs kept in step with the code, a proper finish to every milestone. Turn on the shared knowledge during setup and it also keeps the lessons from each project, so the next one starts smarter. [How knowledge works](docs/reference.md#knowledge-baseline)

### A Guardian that can move between projects

Your overseer has a Guardian, a lasting identity with its own name, manner and channels.

## Quick start

Windows (PowerShell):

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.ps1)))
```

macOS and Linux:

```sh
curl -fsSL https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.sh | sh
```

The installer shows its plan and asks before it changes anything. Then:

1. Open your AI tool and say "Add a Codex agent called `codex-a`" (or a Claude or Copilot one). It shows you how to log in once.
2. Open a terminal in your repository and run `legion`. The first time, you pick or create a Guardian. Then say what you want done.

From then on, `legion` is all you need. In a new repository it starts the overseer and sets the repository up with you; in one you already work on, it picks up exactly where you left off. When you want another subscription to lead, `legion pick` lets you choose again. Several Guardians can oversee the same repository at the same time.

Add more subscriptions the same way whenever you like. `legion status` shows what is set up, and `legion update` keeps Legion current. [Commands, update and uninstall](docs/reference.md)

### Optional: another PC as a worker

To run members on a second Windows or Linux PC, prepare it once as its administrator; the script asks for a worker name and your public key, and prints what to check next.

Windows (PowerShell as administrator):

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/remote.ps1)))
```

Linux:

```sh
curl -fsSL https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/remote.sh | sudo sh
```

Then say "Add a remote Codex agent on build-box" and the overseer takes it from there. See the worker guide for [Windows](docs/remote-windows.md), [Linux](docs/remote-linux.md) or [macOS](docs/remote-macos.md).

## Working with Legion: hints from real use

Legion delivers working features. But a feature can work and still be built in a way that is hard to keep. This is where your experience matters. Here is how one project went for me.

1. **The specification was ignored.** The project had a large architecture specification. Legion's first run read the code around it, which worked, but it did not read the specification. It changed things that should stay the same, and it broke the specification. I told it to read and follow the specification. I also told it to tell me first when something in the work contradicts the specification. Theory and practice can differ, and something simple in words can be too hard to build. Legion saved this rule in its notes, memory and knowledge, and it followed the rule after that.
2. **The feature came with extras.** It built what I asked for, and it added things I did not ask for. For example, it added JSON serialization to entities that should be serialized only as binary. One library did not work on all platforms, so it replaced it with our own library. I had allowed that. Then it also switched old code to the new library. That old code should have stayed as it was, because we were building a new way next to it. I told it that old code must work as before and only new code uses the new library. It fixed this.
3. **The pull request was too big to review.** Next I got a pull request with 11k changed lines. Nobody can really review that. So I changed the process for this project: stacked pull requests, each one a finished, independent feature of a reasonable size. Legion worked this way from then on, and I could review every change.
4. **The series lost its coherence.** When the feature was done, the split had left a lot of repeated documentation. Many tests also checked almost the same things. So now I add one more milestone after a series. Its goal is less code and fewer repeated tests, with no lost features. Legion now plans with this in mind too.

The result was good for the business. But it was built in a way that would cost a lot of technical debt later. You are the one who can see that early.

These are things you can run into. Your flow may go differently from what you expect. That is normal. Build the habit of correcting Legion and telling it how to work. Say it once, and Legion keeps it in its notes and knowledge. Legion is not a magic box. It works well when you guide it.

## What is coming

Legion grows with the way I work. Next on the road:

- **More tools and models:** OpenCode, Google's Antigravity CLI, and local models through Ollama or LM Studio.
- **More channels:** Zoom Team Chat and Slack next to Telegram, with one way of talking across all of them.
- **A dashboard:** running members, pull requests, checks and limits at a glance.
- **Work around the clock:** tasks queued for the moment a subscription's limit resets.
- **A safer default:** members confined to the folders, tools and sites you approve.
- **One subscription is enough:** the full flow on a single account.
- **Beyond GitHub:** GitLab and Azure DevOps.

## Security

Choose where each member account runs. A local member has your full user rights. Its instructions ask it to stay in its checkout, and it can still access other files your login can reach. A container account uses a dedicated login in a local container. An SSH account uses the tools and permissions of its remote login. [Member placement](docs/reference.md#member-placement)

## Learn more

- [Setups that work](docs/setups.md): real setups, or share yours in [#251](https://github.com/BlackGad/ps-legion-marketplace/issues/251).
- [Technical reference](docs/reference.md): commands, installer options and files.
- [DESIGN.md](DESIGN.md): architecture, for contributors.
- [AI.md](AI.md): contracts for AI agents that use Legion.
- [CONTRIBUTING.md](CONTRIBUTING.md): how to send a pull request.

License: [MIT](LICENSE).
