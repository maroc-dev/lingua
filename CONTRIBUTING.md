# Contributing

Thank you for helping. Bug reports and ideas are as welcome as code. Please follow the [Code of Conduct](CODE_OF_CONDUCT.md).

Looking for something to do? Start with a
[good first issue](https://github.com/maroc-dev/lingua/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22).

## Report a problem

[Open an issue](https://github.com/maroc-dev/lingua/issues/new/choose). The form asks for what helps. Issues are public, so leave
out private subtitles and names. The logs are in `%LOCALAPPDATA%\Lingua`. They hold no subtitles but can name your apps.

Report a security problem [in private](SECURITY.md).

## Run it

You need Windows 11 and Python 3.12.

```
git clone https://github.com/maroc-dev/lingua
cd lingua
pip install --require-hashes -r requirements.txt
python -m lingua
```

Three parts are made by scripts. Without them everything else works:

- `python installer/build_tinyasr.py` for TinyASR, the speech model Lingua uses at first. It needs `git` and Rust.
- `python installer/fetch_whisper.py` for hearing sentences again on the graphics card.
- `python installer/build_voices.py` for the voices Darian Clear, Chotu and Chibi. It needs `g++` and [Rust](https://rustup.rs) 1.85 or
  newer.

`requirements.txt` brings the official CTranslate2. It contains parts of Intel and NVIDIA that are not free software, which is fine
on your own PC, but they must not be passed on with Lingua. So before you build an installer, put Lingua's own build in its
place. It needs `git`, `cmake` and Microsoft's C++ compiler:

```
python installer/build_ctranslate2.py
python -m pip install --no-index --no-deps --force-reinstall --find-links build/ctranslate2 ctranslate2
```

Set the environment variable `LINGUA_DATA` to an empty folder to keep your own settings out of it.

### Without Windows

Lingua itself needs Windows, but most of the code and its tests do not: dictionaries, translation, numbers, layouts, settings and
the documents. `requirements.txt` is only for Windows. On Linux, install the same libraries with [uv](https://docs.astral.sh/uv/):

```
uv venv --python 3.12
source .venv/bin/activate
uv pip install -r pyproject.toml --extra dev
QT_QPA_PLATFORM=offscreen python -m pytest
```

Tests that need Windows are skipped there. GitHub runs them for your pull request.

## Test it

```
ruff check .
python -m pytest
```

## From fork to merge

1. For anything bigger than a small fix, open an issue first, so nobody works for nothing.
2. Fork the repository, make a branch, and open a pull request to `main`.
3. GitHub runs three checks, see [windows.yml](.github/workflows/windows.yml). For your first pull request a maintainer has to
   start them. All three must be green:

   | Check | What it does | Takes about |
   |---|---|---|
   | Lint | `ruff check .` | 1 minute |
   | Tests and installer | All tests on Windows, then builds, installs, uses and removes Lingua | 16 minutes |
   | Graphics card | Hears sentences again on a graphics card made of software | 3 minutes |

   The second one takes much longer when it has to build CTranslate2: after a change of `installer/build_ctranslate2.py`, or when
   GitHub has thrown away the kept build, which it does after a week without use.

   If you change only text, such as the README or the pages and pictures in `docs`, the two long checks are skipped.

4. A maintainer reads it, may ask for changes, and merges it.

The page of the run has pictures of the installed app, and the installer to try. In a pull request from a fork it has no built-in
Discord ID, so use [your own](docs/DISCORD.md) there.

## Find your way

| Where | What |
|---|---|
| `lingua/app.py` | Puts everything together |
| `lingua/engine.py` | One session per source: sound, speech, translation, subtitle |
| `lingua/live.py`, `lingua/second.py` | Words while people talk, and hearing a sentence again |
| `lingua/tiny.py` | TinyASR, the small speech model with a pack for each language |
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

## Make a release

For maintainers. Merging into `main` is the release:

1. The three checks run again on `main`. When they are green, the job **Release** publishes `Lingua-Setup.exe` under
   [Releases](https://github.com/maroc-dev/lingua/releases). From then on Lingua offers it to everybody, and installs it by itself
   for people who allowed that. So try the installer of the pull request before you merge.
2. The version is `VERSION` in `lingua/__init__.py` and the number of the run, such as `0.1.0.61`. The checks add that number.
3. There is no release when only documents, tests, `tools/`, `.github/`, `pyproject.toml` or `.gitignore` changed.
4. The notes are the titles of the merged pull requests. Lingua shows their first 2,000 characters before an update, as plain text.
5. If somebody merges a change of a workflow while the checks of an earlier merge still run, that earlier release can fail. The next one
   contains both.

Raise `VERSION` in `lingua/__init__.py` and `pyproject.toml` through a pull request when people should notice the change:
the second number for something new, the first for a big step. It must only go up, and always has three numbers.

### After a bad release

1. On its page, choose **Edit** and **Set as a pre-release**. Lingua then offers it to nobody else, and the link in the README
   leads to the release before. Do not delete it: the next release is compared with it.
2. Take the change back with a pull request and merge it. That makes a new release with a higher number, which also reaches the
   people who have the bad one. Lingua never goes back to an older number.
