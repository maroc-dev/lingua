# Credits

Lingua is licensed under the GNU GPL v3.0. Its source is at https://github.com/maroc-dev/lingua.

**Speech engine.** The `voxgo` folder and `tests/engine` come from [VoxGo](https://github.com/zxbb1190/VoxGo_game_voice_trans)
0.7.3 (commit `29d0132eb6f2b559765b13b8b7f164e89a7035b3`), licensed under the GNU GPL v3.0. Changed for Lingua in
December 2026: the interface, usage reporting, updater, phone server, graphics card downloads and microphone code were
removed, and recording everything except Lingua itself was added.

**Language models.** Not included. Lingua downloads the ones you choose from Hugging Face:

| Model | By | Licence |
|---|---|---|
| Whisper Base, Whisper Small | OpenAI, converted by Systran | MIT |
| FuguMT | [staka](https://huggingface.co/staka) | CC BY-SA 4.0 |
| OPUS-MT | Helsinki-NLP, University of Helsinki. Portuguese and German converted to CTranslate2 int8 by sankity | Apache 2.0, Russian to English and English to German CC BY 4.0 |
| M2M100, M2M100 Large | Meta AI | MIT |

The exact repositories and versions are in `lingua/models.py`.

**Dictionaries.** Not included. Lingua downloads the ones you choose and turns them into a search file on your PC, keeping
the words, readings and meanings:

| Dictionary | By | Licence |
|---|---|---|
| English | [Open English WordNet](https://github.com/globalwordnet/english-wordnet) 2024, from Princeton WordNet | CC BY 4.0 and WordNet License |
| Japanese | [JMdict](https://www.edrdg.org/edrdg/licence.html) by the Electronic Dictionary Research and Development Group, through [jmdict-simplified](https://github.com/scriptin/jmdict-simplified) | CC BY-SA 4.0 |
| Chinese | [CC-CEDICT](https://www.mdbg.net/chinese/dictionary?page=cc-cedict) contributors and MDBG | CC BY-SA 4.0 |
| Korean, Russian, Portuguese, German | [Wiktionary](https://en.wiktionary.org) contributors, through [Kaikki](https://kaikki.org) and [wiktionary-to-yomitan](https://github.com/yomidevs/wiktionary-to-yomitan) | CC BY-SA 4.0 and GFDL |

**Icons.** `lingua/assets/icons` is from [Lucide](https://lucide.dev) 1.96.0, ISC License, Copyright (c) 2026 Lucide Icons and
Contributors. Some are derived from Feather, MIT License, Copyright (c) 2013-present Cole Bemis.

**Test recording.** `tests/data/en.wav` is from [FLEURS](https://huggingface.co/datasets/google/fleurs) by Google, CC BY 4.0.
