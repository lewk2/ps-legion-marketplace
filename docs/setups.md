# Setups that work

These are real setups people run with Legion, each one short. For how to build them, see the [Windows worker guide](remote-windows.md), the [Linux worker guide](remote-linux.md) and the [technical reference](reference.md).
To add yours, tell us in [#251](https://github.com/BlackGad/ps-legion-marketplace/issues/251) or use the "Share your setup" issue form.

## One Windows desktop, with test workers on Linux and Windows

- **Machines:** a Windows 11 desktop runs the overseer and the members. Two test workers check Legion itself: a Linux container on the desktop and a Windows laptop over SSH, prepared with one `remote.ps1` run.
- **Subscriptions and tools:** two Claude, two Codex and one Copilot subscription. The overseer prefers Claude Code with Opus. Builds and reviews go to different providers, so every change gets a second opinion from another vendor's model; Copilot adds Google's Gemini and xAI's Grok. Mostly driven from a phone over Telegram, sometimes by voice, transcribed offline.
- **What it solved:** work keeps moving when one subscription runs low, and independent tasks run side by side. The owner steers from the phone while away.
- **Watch out for:** keep the overseer's own subscription for the overseer and send builds and reviews to the others, or the session that leads the work runs dry first. Several accounts signed in to one subscription share one quota; `legion limits` shows them as one pool.
- **Legion version:** 0.43.1
- **Source:** [comment in #251](https://github.com/BlackGad/ps-legion-marketplace/issues/251#issuecomment-7630919700)

## A MacBook with two DGX Spark workers, one running a local model

- **Machines:** a MacBook Pro (Apple M5) runs the overseer and local members. Two DGX Sparks (GB10, ARM64 Linux) are SSH workers. One runs Linux .NET builds and test gates; the other serves Nemotron 3.5 Super locally with vLLM ([#250](https://github.com/BlackGad/ps-legion-marketplace/issues/250)).
- **Subscriptions and tools:** one Claude, one Codex and the local model. The overseer is Claude Code with Opus. Codex has the most headroom, so research, planning and builds go there; Claude does reviews and judging, which use fewer tokens. The author drives it from Teams, with an assistant bot replying in the chat.
- **What it solved:** the author wanted heavy agent work off the laptop, and a way to try local models without giving up cloud ones. Builds and gates run on real ARM64 Linux without tying up the laptop, and a local model takes Legion work with no cloud quota at all.
- **Watch out for:** on macOS the default SSH config sends `SendEnv LANG LC_*`, which Legion refuses for workers; add a host-specific `SendEnv -*` in an SSH drop-in ordered after the macOS default. Newer Legion versions accept this stock locale setting.
- **Legion version:** 0.43, plus #254 on the local-model worker
- **Source:** [comment in #251](https://github.com/BlackGad/ps-legion-marketplace/issues/251#issuecomment-7632757761)
