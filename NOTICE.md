# Credits

Lingua is licensed under the GNU GPL v3.0. Its source is at https://github.com/maroc-dev/lingua. The licences of everything
the installer contains are in the folder `_internal/licenses` of the installed app.

**Speech engine.** The `voxgo` folder and `tests/engine` come from [VoxGo](https://github.com/zxbb1190/VoxGo_game_voice_trans)
0.7.3 (commit `29d0132eb6f2b559765b13b8b7f164e89a7035b3`), licensed under the GNU GPL v3.0. Changed for Lingua in
December 2026: the interface, usage reporting, updater, phone server, graphics card downloads and microphone code were
removed, and recording everything except Lingua itself or the default microphone was added.

**Language models.** Not included. Lingua downloads the ones you choose from Hugging Face:

| Model | By | Licence |
|---|---|---|
| Nemotron 3.5 ASR Streaming 0.6B, shown as Nemotron Live | [NVIDIA](https://huggingface.co/nvidia/nemotron-3.5-asr-streaming-0.6b), converted to ONNX int8 by csukuangfj2 | [OpenMDW-1.1](https://openmdw.ai/license/1-1/) |
| TinyASR | [Telegram Messenger](https://huggingface.co/TelegramMessenger/TinyASR), trained mainly on [YODAS v3](https://huggingface.co/datasets/espnet/yodas3) by ESPnet, CC BY 3.0 | Apache 2.0 |
| Whisper Base, Whisper Small | OpenAI, converted by Systran | MIT |
| Parakeet TDT 0.6B v3, shown as Parakeet | [NVIDIA](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3), converted to ONNX int8 by csukuangfj | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| Whisper Large v3 Turbo, shown as Whisper Large Turbo | OpenAI, converted by ggerganov | MIT |
| Chotu-TTS v0.3 | [KingNish](https://huggingface.co/KingNish/Chotu-TTS-v0.3) | Apache 2.0 |
| Kitten TTS 2 Pico | [KittenML](https://huggingface.co/KittenML/kitten-tts-2-pico) | Apache 2.0 |
| Chibi-TTS with its reader chibi-yomi | [simulacra-inc](https://huggingface.co/simulacra-inc/chibi-tts) | Apache 2.0 |
| FuguMT | [staka](https://huggingface.co/staka) | CC BY-SA 4.0 |
| OPUS-MT | Helsinki-NLP, University of Helsinki. Portuguese and German converted to CTranslate2 int8 by sankity | Apache 2.0, Russian to English and English to German CC BY 4.0 |
| M2M100, M2M100 Large | Meta AI | MIT |

The exact repositories and versions are in `lingua/models.py`. OpenMDW-1.1 allows any use and sets no terms for the
subtitles made with the model. Whoever passes the model on must include a copy of that license and all copyright and
origin notices, and whoever sues over patents or copyright in the model loses the right to use it.

**Live speech.** The installer includes [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) 2.0.4, Apache License 2.0, with
[ONNX Runtime](https://github.com/microsoft/onnxruntime), MIT License, which run Nemotron Live. The
libraries inside sherpa-onnx are named with their licences in `licenses/sherpa-onnx-core`.

**TinyASR.** The installer includes the engine of [TinyASR](https://github.com/dkaraush/tinyasr), Apache License 2.0, changed for
Lingua in December 2026: streams that keep what they heard for Japanese and Korean, and functions for Lingua. The changes are in
`installer/tinyasr.patch`. The standard library of [Rust](https://www.rust-lang.org) is inside, MIT or Apache License 2.0. The
licences are in `licenses/tinyasr` and `licenses/rust`.

**Graphics card.** The installer includes [whisper.cpp](https://github.com/ggml-org/whisper.cpp), MIT License, Copyright (c)
2023-2026 The ggml authors, as built by [Whisper.net](https://github.com/sandrohanea/whisper.net) 1.9.6, MIT License,
Copyright (c) 2024 sandrohanea. Two parts of whisper.cpp have authors of their own, also under the MIT License: YaRN,
Copyright (c) 2023 Jeffrey Quesnelle and Bowen Peng, and tinyBLAS from llamafile, Copyright 2024 Mozilla Foundation. It runs
Whisper Large Turbo. The texts are in `licenses/whisper`.

**Voices.** The installer includes [Darian](https://github.com/AustinAWay/Darian-Voice) with its voice Clear, MIT License, Copyright
(c) Austin Way, with words from the CMU Pronouncing Dictionary; the engine of [Chotu-TTS](https://github.com/KingNish24/chotu-tts),
Apache License 2.0; and [uccharan](https://github.com/cB-Sigma/uccharan) 1.4.2, Apache License 2.0, which turns text into sounds. Its
word lists come with the voices you download. Darian and the engine of Chotu-TTS contain runtime libraries of
[GCC](https://gcc.gnu.org), GNU GPL v3.0 with the GCC Runtime Library Exception, and [MinGW-w64](https://www.mingw-w64.org), whose
licences are in `licenses/mingw-w64`. The engine of Chibi-TTS is [chibi-runtime](https://github.com/simulacra-inc/chibi-runtime), Apache
License 2.0. It contains the [Rust](https://www.rust-lang.org) standard library, `itoa`, `serde_core` and `serde_json`, MIT or Apache
License 2.0, and `memchr` and `zmij`, MIT License.

**Libraries.** The installer includes these, unchanged:

| Library | Licence |
|---|---|
| [Qt](https://www.qt.io) 5.15.2 (`pyqt5-qt5`), Copyright (C) 2020 The Qt Company Ltd. and others | GNU LGPL v3.0, [source](https://download.qt.io/archive/qt/5.15/5.15.2/single/qt-everywhere-src-5.15.2.tar.xz) |
| [PyQt5](https://www.riverbankcomputing.com/software/pyqt/) 5.15.13 with `pyqt5-sip` 12.20.2, Copyright (c) Riverbank Computing Limited | GNU GPL v3.0 and BSD 2-Clause, source of [PyQt5](https://pypi.org/project/PyQt5/5.15.13/#files) and [sip](https://pypi.org/project/PyQt5-sip/12.20.2/#files) |
| [CTranslate2](https://github.com/OpenNMT/CTranslate2) 4.9.5, with [oneDNN](https://github.com/uxlfoundation/oneDNN) 3.5.3, built from their unchanged source by `installer/build_ctranslate2.py` | MIT, Apache 2.0 |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | MIT |
| [tokenizers](https://github.com/huggingface/tokenizers) | Apache 2.0 |
| [SentencePiece](https://github.com/google/sentencepiece) | Apache 2.0 |
| [Python-SoXR](https://github.com/dofuuz/python-soxr) (`soxr`) 1.2.0, with [libsoxr](https://sourceforge.net/projects/soxr/) | GNU LGPL v2.1 or later, [source](https://pypi.org/project/soxr/1.2.0/#files) |
| [webrtcvad-wheels](https://github.com/daanzu/py-webrtcvad-wheels), with parts of [WebRTC](https://webrtc.org) | MIT, BSD 3-Clause |
| [NumPy](https://numpy.org), with [OpenBLAS](https://www.openblas.net) | BSD 3-Clause |
| [aiohttp](https://github.com/aio-libs/aiohttp), [aiosignal](https://github.com/aio-libs/aiosignal), [frozenlist](https://github.com/aio-libs/frozenlist), [multidict](https://github.com/aio-libs/multidict), [propcache](https://github.com/aio-libs/propcache), [yarl](https://github.com/aio-libs/yarl) | Apache 2.0, aiohttp also MIT |
| [aiohappyeyeballs](https://github.com/aio-libs/aiohappyeyeballs), [typing-extensions](https://github.com/python/typing_extensions) | PSF License |
| [attrs](https://github.com/python-attrs/attrs), [loguru](https://github.com/Delgan/loguru), [win32-setctime](https://github.com/Delgan/win32-setctime) | MIT |
| [colorama](https://github.com/tartley/colorama), [idna](https://github.com/kjd/idna), [psutil](https://github.com/giampaolo/psutil) | BSD 3-Clause |
| [tqdm](https://github.com/tqdm/tqdm) | MPL 2.0 and MIT |
| [Python](https://www.python.org) 3.12, with OpenSSL, SQLite, libffi, bzip2, XZ and others | PSF License, and those in `licenses/python` |
| [PyInstaller](https://pyinstaller.org), the start program | GNU GPL v2.0 or later with an exception for programs made with it |
| Microsoft Visual C++ runtime with OpenMP, and `d3dcompiler_47.dll` | Microsoft's terms for files that programs may pass on |

**Dictionaries.** Not included. Lingua downloads the ones you choose and turns them into a search file on your PC, keeping
the words, readings and meanings:

| Dictionary | By | Licence |
|---|---|---|
| English | [Open English WordNet](https://github.com/globalwordnet/english-wordnet) 2024, from Princeton WordNet | CC BY 4.0 and WordNet License |
| Japanese | [JMdict](https://www.edrdg.org/edrdg/licence.html) by the Electronic Dictionary Research and Development Group, through [jmdict-simplified](https://github.com/scriptin/jmdict-simplified) | CC BY-SA 4.0 |
| Chinese | [CC-CEDICT](https://www.mdbg.net/chinese/dictionary?page=cc-cedict) contributors and MDBG | CC BY-SA 4.0 |
| Korean, Russian, Portuguese, German | [Wiktionary](https://en.wiktionary.org) contributors, through [Kaikki](https://kaikki.org) and [wiktionary-to-yomitan](https://github.com/yomidevs/wiktionary-to-yomitan) | CC BY-SA 4.0 and GFDL |

**Icons.** `lingua/assets/icons` is from [Lucide](https://lucide.dev) 1.96.0, ISC License, Copyright (c) 2026 Lucide Icons and
Contributors. Some are derived from Feather, MIT License, Copyright (c) 2013-present Cole Bemis. The texts are in
`licenses/lucide`.

**Test recording.** `tests/data/en.wav` is from [FLEURS](https://huggingface.co/datasets/google/fleurs) by Google, CC BY 4.0.
