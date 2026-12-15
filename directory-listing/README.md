# EdgeSpeak

**English** · [简体中文](README.zh-CN.md)

Private, on-device speech workflows for Claude Code. EdgeSpeak transcribes and aligns audio and
video on your own machine through the local `edgespeak-cli`. EdgeSpeak does not upload your recordings.

## What it does

| Skill | What it does |
|-------|--------------|
| `edgespeak-transcribe` | Transcribe audio or video to text, SRT, or JSON with word timing, anonymous speaker labels, and caption-shaping options |
| `edgespeak-align` | Force-align audio against a transcript you already have to get word-level timestamps |
| `edgespeak-segment` | Split long or unpunctuated text into natural sentences, or re-split a word-timed transcript |

Claude uses these skills when a request fits. You can also call one directly, for example
`/edgespeak:edgespeak-transcribe`.

## Requirements

- **The local EdgeSpeak CLI.** Follow the install steps at
  [edgespeak.com/docs/cli](https://edgespeak.com/docs/cli#install). It runs on macOS Apple Silicon,
  Linux x86_64, and Windows x64 (the EdgeSpeak desktop app also ships it).
- **Claude Code on that same machine.** The skills call the CLI on your computer, so they do not
  run inside the claude.ai chat sandbox. Add the plugin from the Claude directory and use it in
  Claude Code.
- **An EdgeSpeak account activation.** Run `edgespeak-cli login`, sign in on the official website,
  and approve this device to sync your Free or subscription plan, or historical buyout entitlement.
  Free does not require a purchase. See [edgespeak.com](https://edgespeak.com) for plans.

## Data and network use

- EdgeSpeak transcribes audio and video on your machine, and these skills do not upload them.
  Transcript text you ask Claude to work with becomes part of your Claude conversation.
- `edgespeak-cli` contacts edgespeak.com to activate or refresh a license, and downloads model
  files on first use from download.edgespeak.com and EdgeSpeak's model repositories on huggingface.co
  and modelscope.cn.

Privacy policy: [edgespeak.com/privacy](https://edgespeak.com/privacy)

## More EdgeSpeak skills

Karaoke captions, timed-transcript translation, evidence-based speaker naming, and more ship with
helper scripts, so they are published in the EdgeSpeak marketplace for Claude Code instead. See
[edgespeak.com/docs/skill](https://edgespeak.com/docs/skill) for how to add them. That marketplace
also carries the three skills above, so use one source or the other to avoid loading them twice.

## Support

Report problems at [github.com/lattifai/EdgeSpeak/issues](https://github.com/lattifai/EdgeSpeak/issues).

## License

Apache-2.0. See [LICENSE](LICENSE).
