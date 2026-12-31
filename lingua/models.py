"""The downloadable models: what each one covers, how big it is, and a verified download.

Every file is pinned to a revision, a size and a SHA-256, so a changed or damaged
download is rejected instead of loaded.
"""
import hashlib
import http.client
import os
import shutil
import tempfile
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from lingua.paths import models_dir

LANGUAGES = {"en": "English", "zh": "Chinese", "ja": "Japanese", "ko": "Korean", "ru": "Russian",
             "pt": "Portuguese", "de": "German"}
ALL_PAIRS = frozenset((a, b) for a in LANGUAGES for b in LANGUAGES if a != b)


@dataclass(frozen=True)
class File:
    name: str
    size: int
    sha256: str
    url: str = ""  # for one that is not in the repository of its model under this name


@dataclass(frozen=True)
class Model:
    title: str
    note: str
    pairs: frozenset  # translation directions; empty for speech models
    repository: str
    revision: str
    license: str
    files: tuple

    @property
    def size(self):
        return sum(f.size for f in self.files)


def _pair(text):
    return frozenset({tuple(text.split("-"))})


# Order matters: the first model that covers a direction is the recommended one.
TRANSLATION = {
    "opus-en-zh": Model("OPUS-MT", "Fast", _pair("en-zh"),
        "gaudi/opus-mt-en-zh-ctranslate2", "dcd22168f08b99dd34c62bc2195e31dc2f04e90b", "Apache-2.0", (
        File("config.json", 215, "ce02c0c0d02f285d2ff34c80b0867ccb5c4a3b250a275e6d1d2884f5499a6e46"),
        File("model.bin", 155502615, "f24c2bb82368f7de0196882de1d8b644d2aa54ae2439c3142f263de8a64ea2a9"),
        File("shared_vocabulary.json", 1303887, "37314a6abb25ed8f8497498aeeb31fcea98de892bf00ff7c2e8c966b26fe0b82"),
        File("source.spm", 806435, "5775ddc9e3ff2fae91554da56468ad35ff56edaba870fea74447bc7234bfdaa8"),
        File("target.spm", 804600, "81dc94efa84e4025ef38d25d5d07429fe41e3eb29d44003f1db6fe98487b0052"),
    )),
    "opus-zh-en": Model("OPUS-MT", "Fast", _pair("zh-en"),
        "gaudi/opus-mt-zh-en-ctranslate2", "05d8fc158397bae0c65b8d46c858b6c18e094c12", "Apache-2.0", (
        File("config.json", 215, "ce02c0c0d02f285d2ff34c80b0867ccb5c4a3b250a275e6d1d2884f5499a6e46"),
        File("model.bin", 155502615, "a188bc45bce24635a1eb0cc42ad0b43afdad806b86af9beb3065bba11f3b212c"),
        File("shared_vocabulary.json", 1303998, "acbf13516c56af2bb78ebdb770c2e4648fd8232ddd17af75298119cbfa7ee33d"),
        File("source.spm", 804677, "e27a3a1b539f4959ec72ea60e453f49156289f95d4e6000b29332efc45616203"),
        File("target.spm", 806530, "6a881f4717cd7265f53fea54fd3dc689c767c05338fac7a4590f3088cb2d7855"),
    )),
    "fugumt-en-ja": Model("FuguMT", "Fast", _pair("en-ja"),
        "jkawamoto/fugumt-en-ja-ct2", "5bdad25200fcf251bbf019a6ee613002df52869b", "CC-BY-SA-4.0", (
        File("config.json", 223, "8f6496adfc930cbfecbe8281112197705c488fab47d34b4829b06d7f478909af"),
        File("model.bin", 121644654, "4c05943b9c91597e52600e4dbd8ece8388ee804da97a782bd1ea91aef93e2104"),
        File("shared_vocabulary.json", 578183, "a884fccf9738a2989fbd873757970ab46c4ab9a642d0e0c52ca589bfc6a6e164"),
        File("source.spm", 768297, "92fcbf6449e47457866ec98891dab09ef625e57d9637fe3fdbbe44fc1a365b6d"),
        File("target.spm", 768297, "92fcbf6449e47457866ec98891dab09ef625e57d9637fe3fdbbe44fc1a365b6d"),
    )),
    "fugumt-ja-en": Model("FuguMT", "Fast", _pair("ja-en"),
        "pankotaro/fugumt-ja-en-ct2-int8", "791ad4b3304250f06c1da4fb92258dfaf1483df4", "CC-BY-SA-4.0", (
        File("config.json", 233, "72901fbd8abd89fb5cf4a388f26fc681f5c4c58a1e1a88b30b879f107270e7ee"),
        File("model.bin", 61622739, "d024a5c05ee549c08032b8c7aec5950b3e6da28514d153f56ceb705e49199e56"),
        File("shared_vocabulary.json", 680245, "8ec24c01d9ef082bc8d1d888b42aee197b1d48589ee43b22d8884fc86a2d8bc9"),
        File("source.spm", 796876, "2b75a55d81ba5be08d5cc971eecbb03d8efaf66382f2a4f9f0a5fe2fca2b6741"),
        File("target.spm", 796876, "2b75a55d81ba5be08d5cc971eecbb03d8efaf66382f2a4f9f0a5fe2fca2b6741"),
    )),
    "opus-ko-en": Model("OPUS-MT", "Fast", _pair("ko-en"),
        "ooeoeo/opus-mt-ko-en-ct2-float16", "e4f095af7ac15d3540bf07aa820559eec376f44d", "Apache-2.0", (
        File("config.json", 223, "8f6496adfc930cbfecbe8281112197705c488fab47d34b4829b06d7f478909af"),
        File("model.bin", 155502615, "51fbb28b5dcb5788178e2d105d8985d8e7ef915068678381077f19871dfa69f2"),
        File("shared_vocabulary.json", 1405962, "598510ee69f4cbdaeed42f5a583f0a1260b175199a277ef79b2504ffac1565de"),
        File("source.spm", 841805, "c9496f7c2be9aecb84c751ae9f35a875915dde8e3892f652a5c76811ab2a0f49"),
        File("target.spm", 813126, "f1531ac8576fe64267dfca0dc33950a6e9a2d3fd9e05346558ad7ea5ee0e65bf"),
    )),
    "opus-en-ru": Model("OPUS-MT", "Fast", _pair("en-ru"),
        "ooeoeo/opus-mt-en-ru-ct2-float16", "4b044627da66689ee0e3d28f092c5a56f46af902", "Apache-2.0", (
        File("config.json", 223, "8f6496adfc930cbfecbe8281112197705c488fab47d34b4829b06d7f478909af"),
        File("model.bin", 152955057, "8a395f62f51d01f9fb78f6bd317267111e114462caf4144c255ca9624a4d135b"),
        File("shared_vocabulary.json", 2300269, "bf1812383ed402163a2ed1b553e175e7db96a54ed68b6c15566018fdf945ed99"),
        File("source.spm", 802781, "16bebef1389a0b8ab452772c4e35b9e605e5713f8ac7baa71ca701394eaa086d"),
        File("target.spm", 1080169, "745998e51ba5b058e38b7ac7765c25c43ed5c1c39cc92b27163b9b2e323c9d7c"),
    )),
    "opus-ru-en": Model("OPUS-MT", "Fast", _pair("ru-en"),
        "ooeoeo/opus-mt-ru-en-ct2-float16", "ca72906869055efb29fffe846fdc6be82d5c07f1", "CC-BY-4.0", (
        File("config.json", 223, "8f6496adfc930cbfecbe8281112197705c488fab47d34b4829b06d7f478909af"),
        File("model.bin", 152955057, "40e9ac681e5acba38d376d0c38e546e1a55c56714cdb0111f07a8842dad3680f"),
        File("shared_vocabulary.json", 2300269, "bf1812383ed402163a2ed1b553e175e7db96a54ed68b6c15566018fdf945ed99"),
        File("source.spm", 1080169, "745998e51ba5b058e38b7ac7765c25c43ed5c1c39cc92b27163b9b2e323c9d7c"),
        File("target.spm", 802781, "16bebef1389a0b8ab452772c4e35b9e605e5713f8ac7baa71ca701394eaa086d"),
    )),
    "opus-en-pt": Model("OPUS-MT", "Fast", _pair("en-pt"),
        "sankity/opus-mt-en-pt-ct2-int8", "4613df9cba0c1c8e84d8713ffead9b7465fe3d58", "Apache-2.0", (
        File("config.json", 287, "8aea4e5df7a25e824bdeb73b97f969c56ef13e1cd6ff74cd64f886311099daa8"),
        File("model.bin", 79567635, "3a9e867591ef1b801028dd0692e29cd94a689b32738b5556be2e741e2d700211"),
        File("shared_vocabulary.json", 1143456, "b8878cc17df957b360ad7c7970ac34479cafb1e9bf03b3bb0c9f7de82ec674f5"),
        File("source.spm", 779155, "b1f89e7b05828846baf19109a61029a36838f1c4f3defc218e6aee0ee2787864"),
        File("target.spm", 799001, "5e54632fe5ce5ef4108a827daccc121b7cd4ea589fbb4bd856b8dd06086166b2"),
    )),
    "opus-pt-en": Model("OPUS-MT", "Fast", _pair("pt-en"),
        "sankity/opus-mt-pt-en-ct2-int8", "e01a16fec3005ffe783b4753669608aa2e9c68ac", "Apache-2.0", (
        File("config.json", 287, "8aea4e5df7a25e824bdeb73b97f969c56ef13e1cd6ff74cd64f886311099daa8"),
        File("model.bin", 79567635, "a272e9946142e12dc7eb52050977bd480b19e47381f6024eee995f3df05b0412"),
        File("shared_vocabulary.json", 1146400, "c48177ccac49fd66ede777976c372d5c0cbae351c5b6676c5ae7957f59e9d646"),
        File("source.spm", 800087, "baeab21ec00d0b490382b82499ef0348235c5a8e75de28aec8290adf62b007c4"),
        File("target.spm", 779494, "121d4e0a20cda2052945d790d335f421f7bea7fa6b0ff7fbc9112eed5f12036f"),
    )),
    "opus-en-de": Model("OPUS-MT", "Fast", _pair("en-de"),
        "sankity/opus-mt-en-de-ct2-int8", "624affa065979893e8bbc2e6dab0356e00e727e4", "CC-BY-4.0", (
        File("config.json", 287, "8aea4e5df7a25e824bdeb73b97f969c56ef13e1cd6ff74cd64f886311099daa8"),
        File("model.bin", 75979635, "3cad348e65aa400a0fce83b2b89a876030092e108ebc5a824ac1def6c76957b2"),
        File("shared_vocabulary.json", 993828, "fa4c8d666c582ad39892a2ae5d4ded1b0ddde4b49dc784a7fcbd73940f9fa13e"),
        File("source.spm", 768489, "678f2a1177d8389f67b66299762dcc4fc567e89b07e212ba91b0c56daecf47ce"),
        File("target.spm", 796845, "bbd1f495eea99c8e21ae086d9146e0fa7b096c3dfdd9ba07ab8b631889df5c9b"),
    )),
    "opus-de-en": Model("OPUS-MT", "Fast", _pair("de-en"),
        "sankity/opus-mt-de-en-ct2-int8", "158b1aaa26f306fdc1764ec2e57ed979be29f89e", "Apache-2.0", (
        File("config.json", 287, "8aea4e5df7a25e824bdeb73b97f969c56ef13e1cd6ff74cd64f886311099daa8"),
        File("model.bin", 75979635, "399ce16d36b721cd166fe973b31c1f1195b92af200665eccd9a7fc62263e02ec"),
        File("shared_vocabulary.json", 993828, "fa4c8d666c582ad39892a2ae5d4ded1b0ddde4b49dc784a7fcbd73940f9fa13e"),
        File("source.spm", 796845, "bbd1f495eea99c8e21ae086d9146e0fa7b096c3dfdd9ba07ab8b631889df5c9b"),
        File("target.spm", 768489, "678f2a1177d8389f67b66299762dcc4fc567e89b07e212ba91b0c56daecf47ce"),
    )),
    "m2m100": Model("M2M100", "Slower, one model for every language", ALL_PAIRS,
        "jncraton/m2m100_418M-ct2-int8", "7c1b2620a4e58dacecbd8bf89cfd6da7eb9eb7b0", "MIT", (
        File("config.json", 189, "4244772990e30069563e3ddfb4ad6dc95bdfd2ac3de667ea8858c9b0a8433fa8"),
        File("model.bin", 490667713, "d6703dd9f920ff896e45c3d97b490761bed5944937b90bbe6a7245f5652542d4"),
        File("sentencepiece.bpe.model", 2423393, "d8f7c76ed2a5e0822be39f0a4f95a55eb19c78f4593ce609e2edbc2aea4d380a"),
        File("shared_vocabulary.json", 2796509, "7eb5d0ff184c6095c7c10f9911c0aea492250abd12854f9c3d787c64b1c6397e"),
    )),
    "m2m100-large": Model("M2M100 Large", "Slowest, usually reads more naturally", ALL_PAIRS,
        "jncraton/m2m100_1.2B-ct2-int8", "e50078df6be13a88592b70ea42f4d74c2082e448", "MIT", (
        File("config.json", 189, "4244772990e30069563e3ddfb4ad6dc95bdfd2ac3de667ea8858c9b0a8433fa8"),
        File("model.bin", 1249655149, "c97df052a558895317312470e1ff7cb8eae5416f7ae16214a2983c6853dd3ce5"),
        File("sentencepiece.bpe.model", 2423393, "d8f7c76ed2a5e0822be39f0a4f95a55eb19c78f4593ce609e2edbc2aea4d380a"),
        File("shared_vocabulary.json", 2796509, "7eb5d0ff184c6095c7c10f9911c0aea492250abd12854f9c3d787c64b1c6397e"),
    )),
}

_TINY = "TelegramMessenger/TinyASR", "0b8ad96c026b90e3d47e20fa2b3d7b0c87a68239", "Apache-2.0"
_PACKS = f"https://huggingface.co/{_TINY[0]}/resolve/{_TINY[1]}/models"

# Order matters here too: the first one is recommended.
SPEECH = {
    # without files, because the program comes with Lingua and each language is a pack of its own, see PACKS
    "tiny": Model("TinyASR", "Shows words while people talk, 32 to 39 MB for each language", frozenset(), *_TINY, ()),
    "live": Model("Nemotron Live", "Shows words while people talk, needs 1 GB of memory", frozenset(),
        "csukuangfj2/sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-560ms-int8-2026-06-11",
        "ab43d895f5985b1bbab8b6eac8607fcdc05343f3", "OpenMDW-1.1", (
        File("encoder.int8.onnx", 657601403, "012e9321373af99021415e0b0eb3ec827b4be3153be6f30d9b448fe65e896e68"),
        File("decoder.int8.onnx", 14978075, "19f9c98fc6d0a2c33a65a43b36fdb2e914c26c0aa9764be3aebc502a1e982fb0"),
        File("joiner.int8.onnx", 9504438, "4101c7c679a0bc30483794b27a059e34e79232aa2068d78d51231a22c8b0d7ce"),
        File("tokens.txt", 131440, "729cc103155bafa785f9cd45746cd41cabe97eab7182fc04d594129587958f8a"),
    )),
    "base": Model("Whisper Base", "Shows each sentence after it was said", frozenset(),
        "Systran/faster-whisper-base", "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66", "MIT", (
        File("config.json", 2309, "56a6d8110d311f19c8f0471e562832c7527f146b567275bfca59fcf7c184da9a"),
        File("model.bin", 145217532, "d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9"),
        File("tokenizer.json", 2203239, "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab"),
        File("vocabulary.txt", 459861, "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913"),
    )),
    "small": Model("Whisper Small", "Shows each sentence after it was said, best with one app", frozenset(),
        "Systran/faster-whisper-small", "536b0662742c02347bc0e980a01041f333bce120", "MIT", (
        File("config.json", 2370, "b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828"),
        File("model.bin", 483546902, "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671"),
        File("tokenizer.json", 2203239, "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab"),
        File("vocabulary.txt", 459861, "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913"),
    )),
}

# The language packs of TinyASR. The note says which languages.
PACKS = {
    "tiny-en-ru": Model("TinyASR", "English and Russian", frozenset(), *_TINY, (
        File("en-ru-uk.tzf.gz", 33400935, "5215d4e6c90b9c119f1267862d83833ba5b6ea9c28c5df4ebefe4265e26f2f53",
             f"{_PACKS}/en-ru-uk.tzf.gz"),
    )),
    "tiny-pt": Model("TinyASR", "Portuguese", frozenset(), *_TINY, (
        File("en-es-it-pt.tzf.gz", 32201841, "7f2dcfcf16abd076769291aff538afa48ae08697c1ec69b90c7b9896f28b2e20",
             f"{_PACKS}/en-es-it-pt.tzf.gz"),
    )),
    "tiny-de": Model("TinyASR", "German", frozenset(), *_TINY, (
        File("fr-de.tzf.gz", 32274593, "bad824503ae2250abab9004e36e863746e540209e01200a2294314e185a6b226",
             f"{_PACKS}/fr-de.tzf.gz"),
    )),
    "tiny-zh": Model("TinyASR", "Chinese", frozenset(), *_TINY, (
        File("zh.tzf.gz", 37248428, "533cd1ccf30fc6f4e0308dfa81f80f0323bacc51a927c1850a24e7a8e176bb59",
             f"{_PACKS}/zh.tzf.gz"),
    )),
    "tiny-ja": Model("TinyASR", "Japanese", frozenset(), *_TINY, (
        File("ja.tzf.gz", 38764152, "a45ae9ceefd835f445129186d305162ee40a2c7603b2c8bd762e4a51cbb303d7",
             f"{_PACKS}/ja.tzf.gz"),
    )),
    "tiny-ko": Model("TinyASR", "Korean", frozenset(), *_TINY, (
        File("ko.tzf.gz", 37771646, "90628502ceb88b0d06f7d47a0d01f2a2c5be7ff5df940050c8a58837396a24f0",
             f"{_PACKS}/ko.tzf.gz"),
    )),
}
PACK = {"en": "tiny-en-ru", "ru": "tiny-en-ru", **{code: f"tiny-{code}" for code in ("pt", "de", "zh", "ja", "ko")}}
LIVE = "tiny", "live"  # these show words while people talk

# These hear a finished sentence a second time. The key says what they run on.
CHECK = {
    "processor": Model("Parakeet", "Corrects English, German, Portuguese and Russian, the others need the graphics card. "
        "Takes 1.7 GB of memory and more of the processor", frozenset(),
        "csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8", "1b9656b62082e659d631466eedad15e7fa75b2e0",
        "CC-BY-4.0", (
        File("encoder.int8.onnx", 653312901, "75746d7d8c3c386eb12e4a853f97bc821c577f2635aba078777ed3466c5dfd2f"),
        File("decoder.int8.onnx", 11845274, "0222a86147299d4dee90edf95b6d13827edb42ad8b7c9cf0b2582f030937c0b5"),
        File("joiner.int8.onnx", 6355277, "cbd02f3696e9944970111fb439d9c3fd365a80374565f13f2b9c7007d253fc98"),
        File("tokens.txt", 93939, "d58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d"),
    )),
    "graphics": Model("Whisper Large Turbo", "Corrects every language. Takes 1 GB of the card's memory and slows your game",
        frozenset(), "ggerganov/whisper.cpp", "5359861c739e955e79d9a303bcbc70fb988958b1", "MIT", (
        File("ggml-large-v3-turbo-q5_0.bin", 574041195,
             "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2"),
    )),
}
CHECK_LANGUAGES = {"processor": {"en", "de", "pt", "ru"}, "graphics": set(LANGUAGES)}

_CHOTU = "https://huggingface.co/KingNish/Chotu-TTS-v0.3/resolve/662392cb74844d8e829ca5a0a444a9cab77346ee"
_KITTEN = "https://huggingface.co/KittenML/kitten-tts-2-pico/resolve/a5632deac7d92f6178db814d933eba746a97f2dc"
_WORDS = "https://github.com/cB-Sigma/uccharan/releases/download/v1.4.2"  # how words are said
_CHIBI = "https://huggingface.co/simulacra-inc/chibi-tts/resolve/f1d97065f3bd87586e2af41aef24e9acc8569c95/chibi-runtime"
_YOMI = "https://huggingface.co/simulacra-inc/chibi-yomi/resolve/d76d99c3c193db5bdd3086cb1723e80fb70749fd"

# These read aloud. Darian is not here, because it comes with Lingua.
VOICE = {
    "chotu": Model("Chotu-TTS", "English, six voices. Always speaks at normal speed", frozenset(),
        "KingNish/Chotu-TTS-v0.3", "662392cb74844d8e829ca5a0a444a9cab77346ee", "Apache-2.0", (
        File("model.ctts", 2970944, "c3d2d386bd1bbb673aac05533652fe9dd554ab32fb9278cb091b87eb7d31188e",
             f"{_CHOTU}/chotu_v0_3_fp32.ctts"),
        File("vocab.json", 1144, "5a648d3e7d4e2a961671c5e01b1a183341fd73859d160ad5b4d6efb9e4624835",
             f"{_CHOTU}/vocab.json"),
        File("af_heart.bin", 4992, "6d8274c3e22e2cbae7a528e676c000deb4ddc582e08af593f5710f17395505ec",
             f"{_CHOTU}/voices_ctts/af_heart.bin"),
        File("af_bella.bin", 4992, "9365a43e66a48f155b981036dfecb0a55b9cedb93118d28c5b814c155b873086",
             f"{_CHOTU}/voices_ctts/af_bella.bin"),
        File("af_nicole.bin", 4992, "274c59156a7ca65b363f52450d963a12ec90886390c8145ef42280a2d5a28557",
             f"{_CHOTU}/voices_ctts/af_nicole.bin"),
        File("am_adam.bin", 4992, "b01e2441eed67d8a2b3e756c8bcceaef7555be1c6cfb6937655bdf3ff71b4eb9",
             f"{_CHOTU}/voices_ctts/am_adam.bin"),
        File("am_fenrir.bin", 4992, "90bff87d3c60f4ffe290121de47222e66743474eddace5a777e178029342ba6f",
             f"{_CHOTU}/voices_ctts/am_fenrir.bin"),
        File("am_michael.bin", 4992, "fa9d622bbc760256bc108646852dbd5336b2d10320b52786bf2045dd93a0b555",
             f"{_CHOTU}/voices_ctts/am_michael.bin"),
        File("kokoro-en-us.ucd", 1914413, "05a70e6f2314c04fcfc7b0a50387025a4919436551cb69a6074417df0641aa76",
             f"{_WORDS}/kokoro-en-us.ucd"),
    )),
    "kitten-en": Model("Kitten TTS 2 Pico", "English, four voices. Slower to start", frozenset(),
        "KittenML/kitten-tts-2-pico", "a5632deac7d92f6178db814d933eba746a97f2dc", "Apache-2.0", (
        File("model.onnx", 7953526, "1968e082b71154a1e0e64ebea01d659b75683729b23869d021e183364dcd338a",
             f"{_KITTEN}/kitten_tts_2_pico_en.onnx"),
        File("voices.npz", 2089952, "48496124eef320b70ccf741d871e401889597d5e14e15e6b2116bdc6100f1a0c",
             f"{_KITTEN}/voices_en.npz"),
        File("vocab.json", 1313, "f96ba7baac25095152c28d9d23bca33685cd7411aad802f9fb1c9a3d2b06d046",
             f"{_KITTEN}/vocab.json"),
        File("kokoro-en-us.ucd", 1914413, "05a70e6f2314c04fcfc7b0a50387025a4919436551cb69a6074417df0641aa76",
             f"{_WORDS}/kokoro-en-us.ucd"),
    )),
    "kitten-de": Model("Kitten TTS 2 Pico", "German, four voices. Slower to start", frozenset(),
        "KittenML/kitten-tts-2-pico", "a5632deac7d92f6178db814d933eba746a97f2dc", "Apache-2.0", (
        File("model.onnx", 7953526, "882d9b2bb7605751841398a5cc098973ac3c7b062929c22197ba80dbe1c96c51",
             f"{_KITTEN}/kitten_tts_2_pico_de.onnx"),
        File("voices.npz", 2089942, "fc4c7a8548f54e0378aa0d5e1b134a4d13ae9142b095edb2340248dc99a0398f",
             f"{_KITTEN}/voices_de.npz"),
        File("vocab.json", 1313, "f96ba7baac25095152c28d9d23bca33685cd7411aad802f9fb1c9a3d2b06d046",
             f"{_KITTEN}/vocab.json"),
        File("de.ucd", 372646, "5a604a6503873a2d7f1e53c647e39a463b7696d8a8b20baf6be4ad5c610ea9cf",
             f"{_WORDS}/de.ucd"),
    )),
    "kitten-pt": Model("Kitten TTS 2 Pico", "Brazilian Portuguese, four voices. Slower to start", frozenset(),
        "KittenML/kitten-tts-2-pico", "a5632deac7d92f6178db814d933eba746a97f2dc", "Apache-2.0", (
        File("model.onnx", 7953526, "868599329a26a906c2c77f2a5c1e7e3ebef9be7a2f22c95e5c2d272592c13feb",
             f"{_KITTEN}/kitten_tts_2_pico_pt.onnx"),
        File("voices.npz", 2089960, "8fcc5244c6e9a6ba48e7c80bf2de490203b75729f2e905abaabce95d74f36ad7",
             f"{_KITTEN}/voices_pt.npz"),
        File("vocab.json", 1313, "f96ba7baac25095152c28d9d23bca33685cd7411aad802f9fb1c9a3d2b06d046",
             f"{_KITTEN}/vocab.json"),
        File("pt-br.ucd", 170933, "181a522f2df06ed6897ed67b2f0235f4162390ab215d15d72182caa863fb199c",
             f"{_WORDS}/pt-br.ucd"),
    )),
    "kitten-ru": Model("Kitten TTS 2 Pico", "Russian, four voices. Slower to start", frozenset(),
        "KittenML/kitten-tts-2-pico", "a5632deac7d92f6178db814d933eba746a97f2dc", "Apache-2.0", (
        File("model.onnx", 7953526, "14ce38c483fcf234b707422158446d545c9cd07d51d95195297045617d30f41a",
             f"{_KITTEN}/kitten_tts_2_pico_ru.onnx"),
        File("voices.npz", 2089956, "76f67e934c4400dbc0f10efb135e8c9011781d0f23286bd45a0a9d29a6c43c3d",
             f"{_KITTEN}/voices_ru.npz"),
        File("vocab.json", 1313, "f96ba7baac25095152c28d9d23bca33685cd7411aad802f9fb1c9a3d2b06d046",
             f"{_KITTEN}/vocab.json"),
    )),
    "chibi-ja": Model("Chibi-TTS", "Japanese, two voices", frozenset(),
        "simulacra-inc/chibi-tts", "f1d97065f3bd87586e2af41aef24e9acc8569c95", "Apache-2.0", (
        File("speech.gguf", 5050656, "38b778d93e4defa6567f4ecf976be129b7e39ae456b16996d4a2fe670a248b66",
             f"{_CHIBI}/chibi-tts-int8.gguf"),
        File("reader.gguf", 11232544, "340682bf27f951d72f36e963c93589c1267a05eaee698f82f9c539dc345feebc",
             f"{_YOMI}/chibi-runtime/chibi-yomi-int8.gguf"),
        File("words.tsv", 193974, "81fe65501b38d1428b8b23b721163d4cd80a2add9789f30fa1b66f799c0e5c3e", f"{_YOMI}/words.tsv"),
    )),
}


@dataclass(frozen=True)
class DictionaryModel:
    title: str
    source: str
    source_url: str
    license: str
    license_url: str
    url: str
    file: File

    @property
    def size(self):
        return self.file.size


_JMDICT = "https://github.com/scriptin/jmdict-simplified/releases"
_WORDNET = "https://github.com/globalwordnet/english-wordnet"
_WIKTIONARY = "https://github.com/yomidevs/wiktionary-to-yomitan/releases"
_WIKTIONARY_TAG = "v2025-04-08-10-54-36-00-00"

DICTIONARY = {
    "en": DictionaryModel(
        "English dictionary",
        "Open English WordNet and Princeton WordNet", f"{_WORDNET}/releases/tag/2024-edition",
        "CC BY 4.0 and WordNet License", f"{_WORDNET}/blob/2024-edition/WNDB_License.txt",
        f"{_WORDNET}/releases/download/2024-edition/english-wordnet-2024.zip",
        File("wordnet.zip", 11457906, "12ce54dd051b9420353f6c4ea74b34c736e23c8233d6d0bbd75407526f1fc732"),
    ),
    "zh": DictionaryModel(
        "Chinese dictionary",
        "CC-CEDICT contributors and MDBG", "https://www.mdbg.net/chinese/dictionary?page=cc-cedict",
        "CC BY-SA 4.0", "https://github.com/rhcarvalho/cedict#license",
        "https://raw.githubusercontent.com/rhcarvalho/cedict/dd1a5b9f82a9df107b79888c9f30a9933ec696f1/"
        "cedict_1_0_ts_utf-8_mdbg.txt",
        File("cedict.txt", 9901523, "5c3a87bda29f9bfe7e8a271739df578e4f130b029b2ba1da9560ec74087466b8"),
    ),
    "ja": DictionaryModel(
        "Japanese dictionary",
        "JMdict by EDRDG, via jmdict-simplified",
        "https://www.edrdg.org/wiki/index.php/JMdict-EDICT_Dictionary_Project",
        "CC BY-SA 4.0", "https://www.edrdg.org/edrdg/licence.html",
        f"{_JMDICT}/download/3.6.2%2B20261228215504/jmdict-eng-3.6.2%2B20261228215504.json.zip",
        File("jmdict.zip", 11605241, "774e75019d483ae92bd1eb8b1065c33b862566bb12c7bc336fec05560dd3f4e4"),
    ),
    "ko": DictionaryModel(
        "Korean dictionary",
        "English Wiktionary, via Kaikki and Kaikki-to-Yomitan", f"{_WIKTIONARY}/tag/{_WIKTIONARY_TAG}",
        "CC BY-SA 4.0 and GFDL", "https://kaikki.org/dictionary/#copyright-and-license",
        f"{_WIKTIONARY}/download/{_WIKTIONARY_TAG}/kty-ko-en.zip",
        File("wiktionary.zip", 7953946, "6a075a3c62bef8715767c5b625236b025757d2d2d64652071435b1528f88fa1c"),
    ),
    "ru": DictionaryModel(
        "Russian dictionary",
        "English Wiktionary, via Kaikki and Kaikki-to-Yomitan", f"{_WIKTIONARY}/tag/{_WIKTIONARY_TAG}",
        "CC BY-SA 4.0 and GFDL", "https://kaikki.org/dictionary/#copyright-and-license",
        f"{_WIKTIONARY}/download/{_WIKTIONARY_TAG}/kty-ru-en.zip",
        File("wiktionary.zip", 25124046, "100621dd56834806da2fe40282e6a0a478732a3b486ad9e2fc2aa444ad85ab29"),
    ),
    "pt": DictionaryModel(
        "Portuguese dictionary",
        "English Wiktionary, via Kaikki and Kaikki-to-Yomitan", f"{_WIKTIONARY}/tag/{_WIKTIONARY_TAG}",
        "CC BY-SA 4.0 and GFDL", "https://kaikki.org/dictionary/#copyright-and-license",
        f"{_WIKTIONARY}/download/{_WIKTIONARY_TAG}/kty-pt-en.zip",
        File("wiktionary.zip", 12413246, "b9da0c8ec706eab4cc8a2ad3e753bbfb9ae93a803f1b28f547556c67e51574ad"),
    ),
    "de": DictionaryModel(
        "German dictionary",
        "English Wiktionary, via Kaikki and Kaikki-to-Yomitan", f"{_WIKTIONARY}/tag/{_WIKTIONARY_TAG}",
        "CC BY-SA 4.0 and GFDL", "https://kaikki.org/dictionary/#copyright-and-license",
        f"{_WIKTIONARY}/download/{_WIKTIONARY_TAG}/kty-de-en.zip",
        File("wiktionary.zip", 24290617, "787c7062e7f58223cbbf18510d8f83e4f8c11b2321ff10db030fb39d6badae16"),
    ),
}

_lock = threading.Lock()  # one download at a time
_now = ""  # the title of the one that has the lock
_CANNOT_SAVE = "Free some disk space or let Lingua write to its folder, then try again."
_NOT_ON_SERVER = "The file is not on the server, so try again later or update Lingua."
_NO_CONNECTION = "The download stopped, so check your internet connection and try again."


class Cancelled(Exception):
    pass


def options(source, target):
    """Translation models for one direction, recommended first."""
    return [key for key, model in TRANSLATION.items() if (source, target) in model.pairs]


def translation(source):
    """The key of the model that translates for a source. One it cannot use any more counts as the recommended one."""
    keys = options(source.listen, source.learn)
    return source.model if source.model in keys else keys[0]


def speech(key, language):
    """What a speech model needs for a language: one of its packs, or itself."""
    return PACK[language] if key == "tiny" else key


def missing(settings, language, translation):
    """What has to be downloaded before a source can start that listens to this language."""
    keys = [speech(settings.speech_model, language), translation]
    if settings.speech_model in LIVE and language in CHECK_LANGUAGES.get(settings.check, ()):
        keys.append(settings.check)
    return [key for key in keys if not installed(key)]


def other_languages(key, source, target):
    """What else this download is good for, as shown next to its size."""
    model = TRANSLATION[key]
    return [name for code, name in LANGUAGES.items()
            if code not in (source, target) and (source, code) in model.pairs]


def size_text(size):
    return f"{size / 1e9:.1f} GB" if size >= 1e9 else f"{size / 1e6:.0f} MB"


def describe(key, source="", target=""):
    """Title, size and what it is good for, as shown when choosing a model."""
    model = _model(key)
    if key in SPEECH or key in CHECK:
        return (model.title + (" (recommended)" if key == next(iter(SPEECH)) else ""),
                size_text(model.size) if model.size else "", f"{model.note}.")
    if isinstance(model, DictionaryModel):
        return model.title, size_text(model.size), model.source
    others = other_languages(key, source, target)
    covers = f"Also supports {', '.join(others)}." if others else f"{LANGUAGES[source]} to {LANGUAGES[target]} only."
    best = " (recommended)" if key == options(source, target)[0] else ""
    return model.title + best, size_text(model.size), f"{model.note}.\n{covers}"


def _model(key):
    if key.startswith("dictionary-"):
        return DICTIONARY[key.removeprefix("dictionary-")]
    return SPEECH.get(key) or PACKS.get(key) or CHECK.get(key) or VOICE.get(key) or TRANSLATION[key]


def dictionary_key(language):
    return f"dictionary-{language}"


def size(key):
    return _model(key).size


def folder(key) -> Path:
    return models_dir() / key


def installed(key):
    """Check the installed shape. The download hashes were checked before publication."""
    model = _model(key)
    if isinstance(model, DictionaryModel):
        from lingua.dictionary import usable

        return usable(folder(key), model.file.sha256)
    return all((folder(key) / f.name).is_file() and (folder(key) / f.name).stat().st_size == f.size
               for f in model.files)


def damaged(key):
    """Whether a file is not what was downloaded any more. Reads all of it, so only ask when the model fails."""
    try:
        for item in _model(key).files:
            with open(folder(key) / item.name, "rb") as file:
                if hashlib.file_digest(file, "sha256").hexdigest() != item.sha256:
                    return True
    except OSError:
        return True
    return False


def remove(key):
    """All of it, or nothing while Windows still has one of its files open."""
    _model(key)  # refuse anything that is not in the catalogue
    if not folder(key).exists():
        return
    try:
        gone = tempfile.mkdtemp(prefix=".download-", dir=models_dir())  # the next download clears what stays in it
        try:
            os.rename(folder(key), Path(gone) / key)
        finally:
            shutil.rmtree(gone, ignore_errors=True)
    except OSError:
        pass  # installed() still says yes


def download(key, progress=lambda done, total: None, cancelled=lambda: False, waiting=lambda title: None) -> Path:
    """Blocking. The finished folder appears in one rename, so a partial download never counts.
    waiting: told the title of the download that has to end first."""
    global _now
    model, target, told = _model(key), folder(key), None
    while not _lock.acquire(timeout=0.1):
        if cancelled():
            raise Cancelled
        if told != _now:
            told = _now
            waiting(told)
    try:
        _now = model.title
        if installed(key):
            return target
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            for old in target.parent.glob(".download-*"):  # left behind if the PC was switched off halfway
                shutil.rmtree(old, ignore_errors=True)
            free = shutil.disk_usage(target.parent).free
            staging, done = Path(tempfile.mkdtemp(prefix=".download-", dir=target.parent)), 0
        except OSError as exc:
            raise OSError(_CANNOT_SAVE) from exc
        try:
            if free < model.size + 200_000_000:
                raise OSError(f"Not enough free disk space: {model.title} needs {size_text(model.size)}.")
            is_dictionary = isinstance(model, DictionaryModel)
            for item in (model.file,) if is_dictionary else model.files:
                url = (model.url if is_dictionary else item.url or
                       f"https://huggingface.co/{model.repository}/resolve/{model.revision}/{item.name}")
                request = urllib.request.Request(url, headers={"User-Agent": "Lingua"})
                digest, got = hashlib.sha256(), 0
                if cancelled():
                    raise Cancelled
                problem = _NO_CONNECTION
                try:
                    with urllib.request.urlopen(request, timeout=30) as response:
                        problem = _CANNOT_SAVE
                        with open(staging / item.name, "wb") as out:
                            while True:
                                problem = _NO_CONNECTION
                                chunk = response.read(1 << 20)
                                problem = _CANNOT_SAVE
                                if not chunk:
                                    break
                                if cancelled():
                                    raise Cancelled
                                got += len(chunk)
                                if got > item.size:
                                    break
                                digest.update(chunk)
                                out.write(chunk)
                                progress(min(done + got, model.size - 1) if is_dictionary else done + got, model.size)
                # urllib raises ValueError for a redirect to a malformed address.
                except (OSError, http.client.HTTPException, ValueError) as exc:
                    if isinstance(exc, urllib.error.HTTPError) and exc.code in (401, 403, 404, 410):
                        problem = _NOT_ON_SERVER
                    raise OSError(problem) from exc
                if got != item.size or digest.hexdigest() != item.sha256:
                    raise OSError(f"{model.title} did not download correctly. Please try again.")
                done += got
            if is_dictionary:
                from lingua.dictionary import convert

                if cancelled():
                    raise Cancelled
                convert(staging, key.removeprefix("dictionary-"), model, cancelled)
                if cancelled():
                    raise Cancelled
            try:
                if is_dictionary:
                    (staging / model.file.name).unlink()
                shutil.rmtree(target, ignore_errors=True)  # only ever an incomplete copy, see installed()
                os.replace(staging, target)
            except OSError as exc:
                raise OSError(_CANNOT_SAVE) from exc
            if is_dictionary:
                progress(model.size, model.size)
            return target
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    finally:
        _lock.release()
