# lingua
A lightweight, open-source language immersion tool for Windows 11. Learn languages while gaming, chatting, or watching videos through real-time translated subtitles, customizable multi-source overlays, offline dictionaries, and local pronunciation. CPU-first, privacy-focused, and completely free.

> Early version, still being tested. Automatic Discord names have not been tried with a real account yet.

Languages: English, Chinese, Japanese, Korean, Russian, Portuguese and German, from any of them to any other.

## Install
1. Run `Lingua-Setup.exe`. It needs Windows 11 and no administrator rights. Windows may warn about an unknown publisher, because the installer is not signed: choose **More info**, then **Run anyway**.
2. Choose the app to listen to, the language being spoken and the language you want to read.
3. Pick a translation model. Each one shows its download size and the other languages it supports. After the download, listening and translating happen on your PC, without internet.

Lingua looks for a new version once a day and shows an **Update** button when there is one. It never updates by itself. If an update stops halfway, run `Lingua-Setup.exe` again. That repairs Lingua and keeps your settings.

## Use
- The words appear while people are still talking, in yellow until the sentence is finished. **Settings** has other colours. Between two sentences a small card stays on the screen and says what Lingua does: Listening, Paused, or waiting for the app to open.
- `Ctrl+Alt+E` lets you move, resize and change the subtitles, and click a word for its meaning and sound. Press it again to play on: clicks then go through to the app underneath.
- Right click the subtitles in that mode, or press the gear of a source, to pause, hide, lock, change or remove it, or to open its earlier subtitles.
- **Click without edit mode**, in the same menu, lets you click words at any time. Clicks on the subtitles then no longer reach the app underneath.
- Japanese and Chinese have a thin line below each word, once their dictionary is downloaded. **Mark words** in the same menu turns it off.
- `Ctrl+Alt+H` hides or shows the subtitles. Lingua keeps listening while they are hidden.
- **Languages**: another speech model, and a list of every downloaded model with its size. Press **Remove** to free the space of one you no longer use.
  - **Hear each sentence again** corrects the words and their translation once, a moment after each sentence. It makes [clearly fewer mistakes](docs/PERFORMANCE.md) and is off by default, because it costs memory and speed. It runs on the processor (English, German, Portuguese, Russian) or on a graphics card from NVIDIA, AMD or Intel (every language). With two cards, choose the one your game does not use.
  - **Advanced** sets how many threads of the processor Lingua may use.
- **Dictionaries**: download one per language. They work offline.
- **Pronunciation**: reads words aloud. English starts with Darian Clear, a small voice that comes with Lingua. Chotu-TTS (English) and Kitten TTS 2 Pico (English, German, Portuguese, Russian) are optional downloads of 5 to 12 MB, and every voice installed in Windows works too.
- **Layouts**: Gaming, Cinema, Communication and your own, with a shortcut or an app that switches to them.
- **History**: the last subtitles. Each one is forgotten after five minutes, and none is saved.
- **Performance**: what Lingua costs. [Measurements of the overlays](docs/PERFORMANCE.md).
- **Settings**: the colour of the words being said, text size, background, theme, shortcuts and Discord names. Press **Connect** and approve in Discord to see who is speaking. [More about Discord names](docs/DISCORD.md).

Games must run in windowed or borderless mode. Lingua brings the subtitles above other windows that are always on top. Exclusive full screen still hides every overlay, and Lingua never hooks into a game.

Uninstalling removes the language models and keeps your settings.

## What goes over the internet
Your audio and subtitles never leave your PC. Lingua only connects to:
- Hugging Face and GitHub, when you download a model or a dictionary.
- GitHub, once a day, to look for a new version, and when you press **Update**.
- A video website such as YouTube, once, for its icon when a source plays it.
- Discord, only if you connect it under **Settings**: for your permission and the pictures of the people who speak.

[Privacy](PRIVACY.md) says what Lingua keeps on your PC and how to delete it.

## Develop
Python 3.12:

```
pip install --require-hashes -r requirements.txt
python -m lingua
python -m pytest
```

`.github/workflows/windows.yml` builds the installer.

## License
Copyright (C) 2026 Marco Ferreira. Licensed under the [GNU General Public License v3.0](LICENSE). See [NOTICE.md](NOTICE.md) for credits.
