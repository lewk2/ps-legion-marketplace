---
name: legion-voice
description: Use when the owner sends a voice message, asks about offline voice, or requests voice transcription or spoken replies on any channel.
---

# Voice

## Identity and hard rules

Use this planner to recommend offline voice on any channel. Voice is for the overseer only. Get the owner's yes before any install or download. Never clone a real voice. Leave built-in OS speech such as Windows System.Speech out of the setup. Quote the words you heard back to the owner. Speak only when asked or when the Guardian's profile says to.

## Start, use and finish

1. If you are a legion member, stop before anything else, even before checking the voice folder. Never install, download, open the audio or speak; record the request in your report for the overseer.
2. Read the Guardian's profile and the owner's notes. For an incoming voice message, use the active channel's skill by name. If the message came through `channel`, use the voice attachment's path in `files`. If you need to download audio yourself, get the owner's yes first. If you have no usable audio file, continue with a usable caption or ask the owner for text or a caption.
3. For hearing with a usable local audio file, an explicit setup request, or speech requested by the owner or allowed by the profile, use [setup](references/setup.md) to check the shared voice folder and prerequisites. If setup is missing, ask one question for the owner's yes and name the recommendation (Whisper for hearing and Kokoro for speech). The overseer handles setup after the yes. It is not a Legion dispatch.
4. To hear a message, [transcribe the local audio with Whisper](references/hearing.md).
5. For speech, recommend Kokoro and offer Piper as the lighter choice. Use [speaking](references/speaking.md) for samples and pitch or pace changes. Transcribe a new voice sample and compare it with the input. Let the owner choose after hearing the samples, with one question at a time, and save the choice in the Guardian's profile. Models and installs stay shared in the voice folder. Tell the owner spoken replies arrive as audio files. Use the active channel's skill by name for file delivery or share the local file for playback.

## Stop and verification

Stop in a member session and report to the overseer. Wait for the owner's yes before installing or downloading. Continue in text if the owner declines voice setup or a missing prerequisite. If the transcript is empty or the printed language probability is below 0.5, ask for a clearer recording or text before acting on it.

- [ ] Voice files are in the shared folder, and every install or download had the owner's yes.
- [ ] The heard words were quoted back. Any spoken reply was requested or allowed by the profile and used a checked voice.
