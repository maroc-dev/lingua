# lingua
A lightweight, open-source language immersion tool for Windows 11. Learn languages while gaming, chatting, or watching videos through real-time translated subtitles, customizable multi-source overlays, offline dictionaries, and local pronunciation. CPU-first, privacy-focused, and completely free.

> Early version. Working today: translated subtitles for up to four apps, with movable overlays. Still to come: dictionaries, pronunciation, layout profiles and Discord names.

## Install
1. Run `Lingua-Setup.exe`. It needs Windows 11 and no administrator rights. Windows may warn about an unknown publisher, because the installer is not signed: choose **More info**, then **Run anyway**.
2. Choose the app to listen to, the language being spoken and the language you want to read.
3. Pick a translation model. Each one shows its download size and the other languages it supports. After the download everything runs on your PC, without internet.

Text size, background and theme are under **Settings**. Under **Languages** you can switch speech recognition to a more accurate model and remove models you no longer need.

`Ctrl+Alt+E` lets you move and resize the subtitles. `Ctrl+Alt+H` hides or shows them. Clicks always go through to the app underneath.

Games must run in windowed or borderless mode. Exclusive full screen hides every overlay, and Lingua never hooks into a game.

Uninstalling removes the language models and keeps your settings.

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
