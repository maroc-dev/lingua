<div align="center">

<img src="lingua/assets/lingua.svg" width="96" height="96" alt="Lingua logo">

# Lingua

**Learn a language from the games, calls and videos you already enjoy.**

Lingua listens to any app on your PC and shows live translated subtitles on top of it.<br>
Speech recognition, translation, dictionaries and voices all run on your own computer.

[![Windows build](https://github.com/maroc-dev/lingua/actions/workflows/windows.yml/badge.svg?branch=main&event=push)](https://github.com/maroc-dev/lingua/actions/workflows/windows.yml?query=event%3Apush+branch%3Amain)
[![License: GPL v3](https://img.shields.io/badge/license-GPL--3.0-F2CF63)](LICENSE)
![Windows 11](https://img.shields.io/badge/Windows-11-4A4D53)
![Python 3.12](https://img.shields.io/badge/Python-3.12-4A4D53)

[Install](#install) · [Quick start](#quick-start) · [Guide](docs/GUIDE.md) · [Performance](#performance) · [Privacy](#privacy) · [Contribute](#contributing)

<img src="docs/images/hero.png" alt="A game with Japanese and English subtitles, a Discord call with the names of the speakers, and a window that explains the word for bridge">

<sub>Lingua's own subtitles and word window over a drawn scene.</sub>

</div>

## Why Lingua

You learn a language by meeting it often, in things you care about. But most games, calls and streams have no subtitles in the
language you are learning, and looking up every word takes the fun out of them.

**The goal:** turn the time you already spend playing, talking and watching into time with your new language. Free, private, and
light enough to stay on while you play.

## Features

| | |
|---|---|
| **Live subtitles for any app** | Words and translation appear while people talk, or as whole sentences |
| **Up to four apps at once** | Your game, your call and your browser each get their own subtitles |
| **Your own voice** | Speak into your microphone and see your words with their translation |
| **Click a word** | See its meaning and reading, which word of the other sentence it belongs to, and hear it spoken, without internet |
| **Names in Discord calls** | See who said each line, also when people talk at once |
| **Layouts** | Gaming, Cinema, Communication or your own, switched by a shortcut or by the app in front |
| **Private** | No account, no tracking, no server. Your audio and subtitles never leave your PC |

**Languages:** English, Chinese, Japanese, Korean, Russian, Portuguese and German, from any of them to any other.

<img src="docs/images/dashboard.png" alt="The Dashboard with a game and Discord as sources, each with its newest subtitle">

## Install

**You need:** Windows 11 and about 1 GB of free memory. No graphics card and no administrator rights.

1. Download [Lingua-Setup.exe](https://github.com/maroc-dev/lingua/releases/latest/download/Lingua-Setup.exe) and run it.
2. If Windows warns about an unknown publisher, choose **More info**, then **Run anyway**. The installer is not signed.

Later versions come with one click on **Update**, or by themselves if you turn that on in **Settings**.
All of them are under [Releases](https://github.com/maroc-dev/lingua/releases).

## Quick start

1. **Choose an app** to listen to, or your microphone, the language being spoken and the language you want to read.
2. **Pick a translation model.** After the download, listening and translating work without internet.
3. **Play, talk or watch.** The subtitles appear on top.

| Press | To |
|---|---|
| `Ctrl+Alt+E` | Move and change the subtitles, or click a word. Press it again to go back to your game |
| `Ctrl+Alt+H` | Hide or show the subtitles |

> [!TIP]
> Run games in **windowed or borderless mode**. Exclusive full screen hides the subtitles.

The [guide](docs/GUIDE.md) explains every page and setting.

## Models

The recommended ones are all you need to start. Lingua downloads only what you choose, and you can remove it again with one click.

| | Recommended | Download |
|---|---|---|
| **Speech** | TinyASR | 32 to 39 MB for each language |
| **Translation** | FuguMT, for Japanese to English and English to Japanese | 64 or 124 MB |
| | OPUS-MT, for Chinese, German, Portuguese and Russian to or from English, and Korean to English | 79 to 159 MB |
| | M2M100, for English to Korean and between two languages other than English | 496 MB |
| **Voice** | Darian Clear, English | Included |

<details>
<summary><b>All other models</b></summary>

| For | Model | Download | Good to know |
|---|---|---|---|
| Speech | Nemotron Live | 682 MB | Shows words while people talk, one model for every language |
| | Whisper Base | 148 MB | Shows each sentence after it was said |
| | Whisper Small | 486 MB | The same, best with one app |
| Translation | M2M100 Large | 1.3 GB | Slowest, usually reads more naturally |
| Corrections | Parakeet | 672 MB | Hears each sentence again on the processor |
| | Whisper Large Turbo | 574 MB | The same on a graphics card |
| Voices | Chotu-TTS | 5 MB | English, six voices |
| | Kitten TTS 2 Pico | 10 to 12 MB each | English, German, Portuguese, Russian |
| | Chibi-TTS | 16 MB | Japanese, two voices |

</details>

## Performance

Staying out of the way of your game comes first, so the results are public, also the bad ones.

| Measured | Result |
|---|---|
| Nobody talks | No cost that could be measured |
| One app talks, eight cores | A test game lost 1 to 2% of its average frames |
| Two apps talk, eight cores | It lost 3 to 4% |
| One app talks, two cores | It lost 3 to 18% with Nemotron Live, TinyASR was not measured there yet |
| Translation, no game running | About half a second after the voice |

The target is a loss of 3% at most while one app talks. With TinyASR it is met on eight cores. When your PC is fully busy, the game goes first and subtitles
come later or are left out. You can turn that around under **Languages**.
[All measurements, and how to test your own game](docs/PERFORMANCE.md).

## Privacy

Sound becomes text on your PC. Subtitles stay in memory for five minutes and are never saved. Lingua goes online only for:

| Connects to | When |
|---|---|
| Hugging Face, GitHub | You download a model, a voice or a dictionary |
| GitHub | At the start and every six hours to look for a new version, and to download it when you press **Update** or allowed automatic updates |
| A video website such as YouTube | A source plays it and its icon is missing |
| Discord | Only if you connect it, for your permission and the pictures of the people who speak |

[Privacy](PRIVACY.md) lists everything Lingua keeps on your PC and how to delete it.

## How it works

```mermaid
flowchart LR
    A[Sound of one app] --> B[Speech recognition]
    B --> C[Translation]
    C --> D[Subtitles on top of the app]
    B -.optional.-> E[Hear the sentence again]
    E -.corrects.-> C
    F[Discord: who is speaking] -.-> D
    D --> G[Click a word:<br>dictionary and voice]
```

Lingua is written in Python with PyQt5. Speech recognition runs on TinyASR, sherpa-onnx or faster-whisper, and translation on
CTranslate2. [Contributing](CONTRIBUTING.md) shows where to find each part in the code.

## Questions

<details>
<summary><b>Can I get banned for using it in a game?</b></summary>

Lingua records the sound that Windows plays, or your microphone if you choose it, and draws its own window on top. It does not hook into a game, read its memory or
change its files. No anti-cheat maker has checked it, so follow the rules of your game.
</details>

<details>
<summary><b>I see no subtitles over my game.</b></summary>

Switch the game to windowed or borderless mode. If they come very late or not at all while the game runs, choose
**Subtitles first** under **Languages**, **Advanced**.
</details>

<details>
<summary><b>What happens when people talk over each other?</b></summary>

Lingua hears a call as one sound. In Discord it names the people who talked, but some of their words can be missing.
</details>

<details>
<summary><b>Does it run on Linux, macOS or Windows 10?</b></summary>

No. Recording the sound of one app needs Windows, and Lingua is only tested for Windows 11.
</details>

<details>
<summary><b>How do I remove it?</b></summary>

Uninstall it in Windows. That removes the models and keeps your settings. [Privacy](PRIVACY.md) says how to delete those too.
</details>

## Documentation

| | |
|---|---|
| [Guide](docs/GUIDE.md) | Every page and setting |
| [Discord names](docs/DISCORD.md) | Connect Discord, and what to do when a name is missing |
| [Performance](docs/PERFORMANCE.md) | What Lingua costs and how accurate it is |
| [Privacy](PRIVACY.md) | What is kept, what is sent, and how to delete it |
| [Contributing](CONTRIBUTING.md) | Run, test and build Lingua |
| [Credits](NOTICE.md) | Models, dictionaries and libraries, with their licences |

## Contributing

Bug reports, ideas and pull requests are welcome. [Open an issue](https://github.com/maroc-dev/lingua/issues/new/choose) to say
what went wrong or what you miss. To work on Lingua, read [Contributing](CONTRIBUTING.md) and pick a
[good first issue](https://github.com/maroc-dev/lingua/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22). Trying Lingua
with your graphics card, your game or your first language helps as much as code.

## Credits and license

Lingua's speech engine began as part of [VoxGo](https://github.com/zxbb1190/VoxGo_game_voice_trans). It also stands on the work of
the people behind its models, dictionaries and voices, all named in [Credits](NOTICE.md).

Copyright (C) 2026 Marco Ferreira. Licensed under the [GNU General Public License v3.0](LICENSE).
