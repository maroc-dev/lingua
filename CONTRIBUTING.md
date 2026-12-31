# Contributing

Thank you for helping. Bug reports and ideas are as welcome as code.

## Report a problem

[Open an issue](https://github.com/maroc-dev/lingua/issues) and say what you did, what you expected and what happened. Helpful too:
the version of Lingua, the speech model, the languages, and your processor. Issues are public, so leave out private subtitles
and names. The logs are in `%LOCALAPPDATA%\Lingua`. They hold no subtitles but can name your apps.

## Run it

You need Windows 11 and Python 3.12.

```
git clone https://github.com/maroc-dev/lingua
cd lingua
pip install --require-hashes -r requirements.txt
python -m lingua
```

Two parts are made by scripts. Without them everything else works:

- `python installer/fetch_whisper.py` for hearing sentences again on the graphics card.
- `python installer/build_voices.py` for the voices Darian Clear and Chotu. It needs `g++`.

Set the environment variable `LINGUA_DATA` to an empty folder to keep your own settings out of it.

## Test it

```
ruff check .
python -m pytest
```

Most tests also run on Linux, where those that need Windows are skipped. GitHub runs all of them on Windows for every push, and then
builds and tries the installer, see [windows.yml](.github/workflows/windows.yml).

## Find your way

| Where | What |
|---|---|
| `lingua/app.py` | Puts everything together |
| `lingua/engine.py` | One session per source: sound, speech, translation, subtitle |
| `lingua/live.py`, `lingua/second.py` | Words while people talk, and hearing a sentence again |
| `lingua/translate.py`, `lingua/models.py` | Translation, and every download with its size and checksum |
| `lingua/overlay.py`, `lingua/layouts.py` | The subtitles on the screen and their places |
| `lingua/dictionary.py`, `lingua/word_popup.py` | Meanings, readings and the word window |
| `lingua/voices.py`, `lingua/speakers.py` | Reading aloud |
| `lingua/discord.py` | Who is speaking in Discord |
| `lingua/pages/` | The pages of the main window |
| `voxgo/` | The speech engine from VoxGo: recording the sound and Whisper |
| `installer/`, `tools/` | Building the installer, and measuring speed and accuracy |

## Before you open a pull request

- **Keep it light.** Lingua runs next to games. If a change touches sound, speech, translation or drawing, measure it with the
  scripts in `tools/` and add the numbers.
- **Keep it private.** No new connection to the internet without talking about it in an issue first.
- **Pin downloads.** Every model and dictionary has a fixed version, size and SHA-256 in `lingua/models.py`.
- Add a test for what you change, and keep a pull request to one topic.
- Name new models, data and libraries with their licence in [NOTICE.md](NOTICE.md).

Contributions are licensed under the [GNU General Public License v3.0](LICENSE), like Lingua.
