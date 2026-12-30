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
| OPUS-MT | Helsinki-NLP, University of Helsinki | Apache 2.0, Russian to English CC BY 4.0 |
| M2M100, M2M100 Large | Meta AI | MIT |

The exact repositories and versions are in `lingua/models.py`.

**Icons.** `lingua/assets/icons` is from [Lucide](https://lucide.dev) 1.96.0, ISC License, Copyright (c) 2026 Lucide Icons and
Contributors. Some are derived from Feather, MIT License, Copyright (c) 2013-present Cole Bemis.

**Test recording.** `tests/data/en.wav` is from [FLEURS](https://huggingface.co/datasets/google/fleurs) by Google, CC BY 4.0.
