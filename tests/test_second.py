import multiprocessing
import os
import subprocess
import sys
import threading
import time
import weakref
from contextlib import nullcontext, suppress
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import psutil
import pytest

from lingua import models, second
from lingua.live import Line
from lingua.second import SecondEars, Unavailable, better

SOUND = np.zeros(second.RATE, np.float32)
# The clips in which the live text and the corrected one differ most, as both models wrote them.
PAIRS = {
    "en": [
        ("Then lack a sing to delete and singing them",
         "Then Laka Singh took the lead in singing the Pashans."),
        ("Eventually, wooden wheels were replaced by iron wheels in seventeen sixty seven the first full iron rai"
         "ls were introduced",
         "Eventually wooden wheels were replaced by iron wheels. In 1767 the first full iron rails were introduce"
         "d."),
        ("Dung distance from the continent, animals were unable to make the journey making the giant tortoise the"
         " primary grazing animal in the goppelos",
         "Due to the long distance from the continent, mammals were unable to make the journey making the giant t"
         "ortoise the primary grazing animal in the Gopalos."),
    ],
    "zh": [
        ("因为远离大陆瀑乳ออออออออออ动物无法长度发射而来, 使得聚归成为克龙群岛主主要的石草动物",
         "因为远离大陆,哺乳动物无法长途跋涉而来,使得巨龟成为克隆群岛主要的食草动物。"),
        ("最终木ออออออออออ, 1767 年第一条全铁轨道问世",
         "最终木轮被铁轮所取代1767年第一条全铁轨道问世"),
        ("家没有打圣灵, 所以木材非常昂贵",
         "迦南没有大森林所以木材非常昂贵"),
    ],
    "ja": [
        ("nsとしてカーターを細し千九百七十八年のキャンプデイビッドゴーリ千九百七十年代後の米中関係の正常化千九百七"
         "十九年のイラン一件につながったイラン革命千九百七十九年のソビエトのアフガニスタン振興など世界問題を外交的"
         "に処理した",
         "NSAとしてカーターを補佐し1978年のキャンプ・デイビッド合意1970年代後半の米中関係の正常化1979年のイラン一"
         "一事件につながったイラン革命1979年のソビエトのアフガニスタン侵攻など世界問題を外交的に処理した"),
        ("右の構造から飛行の目的ではなく、体温調節や資格的効果に使用されていたと推測されます。  研究者らはこれが若"
         "い恐竜のであるにもかかわらず、情報は大人の示しており、日怒る運ではないことを示唆しました。",
         "羽毛の構造から飛行の目的ではなく体温調節や視覚的効果に使用されていたと推測されます研究者らはこれが若い恐"
         "竜の尾であるにも関わらず標本は大人の羽毛を示しておりひよこの羽毛ではないことを示唆しました"),
        ("イスラエルはこの協定が結われれば、十年間にわたる教国での中流継続を有給するとしていますが、その一方でパレ"
         "スティフが同意している駐在機関は五年間のみです",
         "イスラエルはこの協定が結ばれれば10年間にわたる強国での駐留継続を有給するとしていますがその一方でパレスナ"
         "自治政府が同意している駐在期間は5年間のみです"),
    ],
    "ko": [
        ("이것은 젊은 공룡의 꼴이지만 샘플을 보면 어린 개체의 숨털이 아닌 성체 기털임을 알 수 있다고 연구지는 말합"
         "니다.",
         "이것은 젊은 공룡의 꼬리이지만 샘플을 보면 어린 개체의 솜털이 아닌 성체의 깃털임을 알 수 있다고 연구진은"
         " 말합니다."),
        ("가난안에는 큰 숲이 없었기 때문에 나뭇가 비쌌다.",
         "가나 안에는 큰 숲이 없었기 때문에 나뭇가 부쩍 비쌌다."),
        ("그녀의 첫번째 경기는 활강 경기였는데 일회전에서 결승전을 통과하지 못했습니다.  백십육명의 선수중 삼십육"
         "명이 그 경기에서 같은 결과를 얻었습니다.",
         "그녀의 첫 번째 경기는 활강 경기였는데 1회전에서 결승전을 통과하지 못했습니다. 116명의 선수 중 36명이 그"
         " 경기에서 같은 결과를 얻었습니다."),
    ],
    "ru": [
        ("Робин от Ха набрал рекордное количество очков вынинге семьдесят ранов за всего сорок одну подачу отбил "
         "одиннадцать четверок и две шестерки",
         "Робби набрал рекордное количество очков в Вининге, 70 рану за всего 41 подачу, отбил 11 четверо и две ш"
         "естерки."),
        ("В Северной части, то есть на хребте Сантинел, находится самый высокий горы Антарктида.  Массив Винсон, "
         "самая высшая точка которого достигает четыре тысячи восемьсот девяносто два метра и называется пик Винс"
         "он.",
         "В северной части, т.е. на хребте Сантинял, находятся самые высокие горы Антарктиды массив Винсен, самая"
         " высшая точка которого достигает 4892 метра и называется пик Винсон."),
        ("Он сказал, что создал дверной звонок, работающий от Wi-Fi",
         "Он сказал, что создал дверной звонок, работающий от вай-фай."),
    ],
    "pt": [
        ("Robing Utapá fez a pontuação mais alta do Innings.  Setenta corridas em apenas quarenta e uma bolas, ac"
         "ertando onze quatro e dois seis",
         "Robin Guta fez a pontuação mais alta do Inins, 70 corridas em apenas 41 bolas, acertando 11426."),
        ("Cento e oito pratos de Champan Bog isto é cinquenta e seis comidas diferentes como doces, frutas, nozes"
         ", pratos, etc, que no hinduísmo são oferecidos à divindade, foram servidos para Baba Shian.",
         "108 pratos de Xampanig, isto é, 56 comidas diferentes, como doces, frutas, noz, pratos ec, que no hindu"
         "ísmo são oferecidos à divindade, foram servidos para Baba Xhan."),
        ("O placar final foi uma vitória por um ponto, vinte e um a vinte, encerrando a sequência de quinze vitór"
         "ias consecutivas dos All Blacks",
         "O placar final foi uma vitória por um ponto, 21 a 20, encerrando a sequência de 15 vitórias consecutiva"
         "s dos All Blacks."),
    ],
    "de": [
        ("Schließlich wurden die Holzräder durch Eisenräder ersetzt.  Siebzehnhundertsieben und sechzig wurden di"
         "e ersten vollständig eisernen Schienen angeführt.",
         "Schließlich wurden die Holzräder durch Eisenräder ersetzt. 1767 wurden die ersten vollständig eisernen "
         "Schienen eingeführt."),
        ("Ihr erstes war der Slalom, bei dem sie in Ihrem ersten Lauf ein Didnat Finnisch erhielt.  Sechs und dre"
         "ißig der hundertsechzehn Teilnehmer erzielten in diesem Rennen das gleiche Ergebnis",
         "Ihr erstes war der Slalom, bei dem sie in ihrem ersten Lauf ein Did Not Finish erhielt. 36 der 116 Teil"
         "nehmer erzielten in diesem Rennen das gleiche Ergebnis."),
        ("Der nördliche Teil unter die Sentinel Range hat die höchsten Berge der Antarktis, dass Vincent Massiv, "
         "dessen höchste Gipfel mit neunzig Meter Höhe der Mount Vincent ist",
         "Der ndliche Teil unter die Sentinel Range hat die höchsten Berge der Antarktis, das Winson Massiv, dess"
         "en höchste Gipfel mit 4892 m Höhe der Mount Vinson ist."),
    ],
}
# What the model on the graphics card wrote for silence, noise and music.
INVENTED = {
    "en": [
        "you",
        "so",
        "I don't know.",
        "Bye.",
        "I'm a fan of the people who are in the world.",
    ],
    "zh": [
        "请不吝点赞 订阅 转发 打赏支持明镜与点点栏目",
        "好",
        "他在那裡",
        "优优独播剧场——YoYo Television Series Exclusive",
        "字幕志愿者 杨茜茜",
        "他在那裡的一切",
    ],
    "ja": [
        "ご視聴ありがとうございました",
        "2分間",
        "お疲れ様でした",
        "音声",
    ],
}


def fake(line, cancelled, kind):
    """Stands in for the other process. The "model" says what the test wants, the language of a sentence says how."""
    threading.Thread(target=second._end_with_lingua, daemon=True).start()
    count = 0
    while True:
        number, (what, *rest) = line.recv()
        name = os.environ.get("FAKE", "")
        if what == "hear":
            count += 1
            deaf = rest[0][0] == 1
            if name == "crash" and deaf:
                os._exit(3)
            if name == "silent" and deaf:
                time.sleep(60)
            if name == "nonsense" and deaf:
                line.send({"text": 5})
                continue
            if name == "garbage" and deaf:
                line.send_bytes(b"\x00garbage")
                continue
            if name == "late" and deaf:
                began = time.monotonic()
                while cancelled.value < number and time.monotonic() < began + 1:
                    time.sleep(0.01)
                line.send("too late")
                continue
            line.send(f"{rest[1]} {len(rest[0])} {count}")
        elif name == f"no {what}":
            line.send(Unavailable("No card."))
        elif name == f"crash {what}" or name == "crash again" and os.path.exists(os.environ["FAKE_SEEN"]):
            os._exit(3)
        elif name == "slow load":
            time.sleep(60)
        else:
            open(os.environ["FAKE_SEEN"], "a").close()
            line.send(["Fast", "Built in"] if what == "cards" else "")


@pytest.fixture
def start(monkeypatch, tmp_path):
    """start(name) gives loaded ears that behave as fake() says for that name."""
    ears = []
    monkeypatch.setattr(second, "_work", fake)
    monkeypatch.setattr(models, "installed", lambda key: True)
    monkeypatch.setattr(models, "damaged", lambda key: False)
    monkeypatch.setenv("FAKE_SEEN", str(tmp_path / "seen"))

    def make(name, load=True):
        monkeypatch.setenv("FAKE", name)
        ears.append(SecondEars("graphics"))
        if load:
            ears[-1].load()
        return ears[-1]
    yield make
    for one in ears:
        one.close()
    deadline = time.monotonic() + 5
    while multiprocessing.active_children() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not multiprocessing.active_children()


def until(true, seconds=20):
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end
        time.sleep(0.01)
    return True


DEAF = np.ones(second.RATE * 30, np.float32)


def test_hears_one_sentence_after_the_other(start):
    ears = start("")
    assert ears.hear(SOUND, "ja") == "ja 16000 1"
    assert ears.hear(SOUND.astype(np.float64)[::2], "ko") == "ko 8000 2"
    assert ears.hear(SOUND[:0], "ko") == ears.hear(SOUND[:1500], "ko") == ""


def test_threads_take_turns(start):
    ears, heard = start(""), []
    threads = [threading.Thread(target=lambda: heard.append(ears.hear(SOUND, "en"))) for _ in range(8)]
    [one.start() for one in threads]
    [one.join() for one in threads]
    assert sorted(heard) == [f"en 16000 {number}" for number in range(1, 9)]


def test_hears_nothing_before_it_is_ready_or_in_a_language_the_model_does_not_know(start):
    assert start("", load=False).hear(SOUND, "en") == ""
    ears = SecondEars("processor")
    ears._ready, ears._helper = True, object()
    assert ears.hear(SOUND, "ja") == ""


@pytest.mark.parametrize("name", ["crash", "nonsense", "garbage"])
def test_a_failure_costs_one_sentence_and_the_second_one_ends_it(start, name):
    ears = start(name)
    first = ears._helper._process
    assert ears.hear(DEAF, "en") == "" and not ears.problem
    until(lambda: ears._ready)
    assert not first.is_alive()
    assert ears.hear(SOUND, "en") == "en 16000 1"
    assert ears.hear(DEAF, "en") == ""
    assert ears.problem == second.STOPPED["graphics"]
    assert ears.hear(SOUND, "en") == "" and not ears._helper


def test_a_crash_between_two_sentences_is_noticed(start):
    ears = start("")
    ears._helper._process.kill()
    assert ears.hear(SOUND, "en") == ""
    until(lambda: ears._ready)
    assert ears.hear(SOUND, "en") == "en 16000 1"


def test_a_process_that_cannot_start_again_says_so(start):
    ears = start("crash again")
    ears._helper._process.kill()
    assert ears.hear(SOUND, "en") == ""
    until(lambda: ears.problem)
    assert ears.problem == second.STOPPED["graphics"] and ears.hear(SOUND, "en") == ""


def test_a_process_that_went_silent_is_ended_at_the_limit(start, monkeypatch):
    ears = start("silent")
    monkeypatch.setattr(second, "LIMIT", 0.3)
    for sentence in range(second.LATE):
        until(lambda: ears._ready)
        process, began = ears._helper._process, time.monotonic()
        assert not ears.problem and ears.hear(DEAF, "en") == ""
        assert time.monotonic() - began < 1
        until(lambda: not process.is_alive())
    assert ears.problem == second.SLOW["graphics"]


def test_slow_sentences_now_and_then_do_not_end_it(start, monkeypatch):
    ears = start("silent")
    for sentence in range(second.LATE):
        monkeypatch.setattr(second, "LIMIT", 0.1)
        assert ears.hear(DEAF, "en") == ""
        until(lambda: ears._ready)
        monkeypatch.setattr(second, "LIMIT", 10)
        assert ears.hear(SOUND, "en") == "en 16000 1"
    assert not ears.problem


@pytest.mark.skipif(not hasattr(psutil.Process, "suspend"), reason="cannot freeze a process here")
def test_nobody_waits_for_a_frozen_process_and_it_is_ended_also_after_a_cancel(start, monkeypatch):
    """It does not even read, so whoever writes to the pipe is stuck."""
    for wait, limit in ((False, 0.5), (True, 0.5), (True, 60)):
        ears, heard = start(""), []
        process = ears._helper._process
        monkeypatch.setattr(second, "LIMIT", limit)
        psutil.Process(process.pid).suspend()
        waiting = threading.Thread(target=lambda: heard.append(ears.hear(DEAF, "en")))
        waiting.start()
        if wait:
            time.sleep(0.2)
            began = time.monotonic()
            for _ in range(1000):
                ears.cancel()
            if limit == 60:
                ears.close()
            assert time.monotonic() - began < 0.2
        waiting.join(2)
        assert heard == [""]
        until(lambda: not process.is_alive(), 5)


def test_close_does_not_wait_until_the_process_has_started(start, monkeypatch):
    ears, go, said = start("", load=False), threading.Event(), []
    begin = multiprocessing.context.SpawnProcess.start
    monkeypatch.setattr(multiprocessing.context.SpawnProcess, "start", lambda self: (go.wait(5), begin(self)))

    def load():
        try:
            ears.load()
        except Unavailable as problem:
            said.append(str(problem))
    loading = threading.Thread(target=load)
    loading.start()
    time.sleep(0.1)
    began = time.monotonic()
    ears.close()
    assert time.monotonic() - began < 0.5
    go.set()
    loading.join(10)
    assert said == [second.OFF] and not ears._helper


@pytest.mark.parametrize("name", ["silent", "late"])
def test_cancel_returns_at_once(start, name):
    ears, heard = start(name), []
    waiting = threading.Thread(target=lambda: heard.append((ears.hear(DEAF, "en"), time.monotonic())))
    waiting.start()
    time.sleep(0.3)
    began = time.monotonic()
    ears.cancel()
    waiting.join(5)
    assert heard[0][0] == "" and heard[0][1] - began < 0.2 and not ears.problem
    if name == "late":  # the answer to the cancelled sentence never shows up as the next one, and nobody keeps it
        assert ears.hear(SOUND, "en") == "en 16000 2"
        assert not ears._helper._answers


def test_cancelled_sentences_do_not_wait_for_the_model(start):
    """While it still works on the first one, none of the others is kept or sent."""
    ears, sounds = start("silent"), []

    def hear():
        sound = DEAF.copy()
        sounds.append(weakref.ref(sound))
        ears.hear(sound, "en")
    threads = threading.active_count()
    for _ in range(20):
        asked, one = ears._helper._last, threading.Thread(target=hear)
        one.start()
        until(lambda: ears._helper._last > asked)
        ears.cancel()
        one.join(2)
    until(lambda: not any(sound() is not None for sound in sounds), 2)
    assert not ears._helper._questions and threading.active_count() <= threads + 1  # the alarm of the first one


def test_a_cancel_never_means_a_later_question(start):
    ears = start("late")
    [ears.cancel() for _ in range(3)]
    helper = ears._helper
    assert helper._cancelled.value == helper._last
    assert ears.hear(SOUND, "en") == "en 16000 1" and helper._cancelled.value == helper._last - 1


def test_a_cancel_that_comes_too_late_does_not_touch_the_next_sentence(start):
    ears = start("late")
    ears.cancel()
    ears.cancel()
    assert ears.hear(SOUND, "en") == "en 16000 1"
    assert ears.hear(SOUND, "de") == "de 16000 2"


@pytest.mark.parametrize("name", ["silent", "late", ""])
@pytest.mark.parametrize("wait", [0, 0.01, 0.2])
def test_close_at_any_moment(start, name, wait):
    ears, heard = start(name), []
    process = ears._helper._process
    waiting = threading.Thread(target=lambda: heard.append(ears.hear(DEAF, "en")))
    waiting.start()
    time.sleep(wait)
    began = time.monotonic()
    ears.close()
    waiting.join(5)
    assert time.monotonic() - began < 1 and len(heard) == 1 and not ears.problem
    until(lambda: not process.is_alive())
    ears.close()
    assert ears.hear(SOUND, "en") == "" and not ears.problem
    with pytest.raises(Unavailable):
        ears.load()


def test_close_while_it_loads(start):
    ears, said = start("slow load", load=False), []

    def load():
        try:
            ears.load()
        except Unavailable as problem:
            said.append(str(problem))
    loading = threading.Thread(target=load)
    loading.start()
    until(lambda: ears._helper)
    ears.close()
    loading.join(5)
    assert said == [second.OFF] and not ears._ready


@pytest.mark.parametrize("name, sentence", [
    ("no graphics", "No card."), ("crash graphics", second.STOPPED["graphics"]),
    ("slow load", second.SLOW["graphics"])])
def test_load_says_what_is_wrong(start, monkeypatch, name, sentence):
    monkeypatch.setattr(second, "LOAD", 0.5 if name == "slow load" else 20)
    ears = start(name, load=False)
    with pytest.raises(Unavailable, match=sentence.replace(".", r"\.")):
        ears.load()
    assert not ears._helper


def test_a_damaged_model_is_deleted_and_says_what_to_do(start, monkeypatch):
    """Its size is right, so without this it would count as downloaded for ever."""
    ears = start("no graphics", load=False)
    monkeypatch.undo()
    file = models.CHECK["graphics"].files[0]
    path = models.folder("graphics") / file.name
    path.parent.mkdir(parents=True)
    with open(path, "wb") as empty:
        empty.truncate(file.size)
    assert models.installed("graphics")
    monkeypatch.setattr(second, "_Helper", lambda kind: SimpleNamespace(ask=fail, end=lambda problem: None))

    def fail(*_):
        raise Unavailable(reason)
    reason = second.FULL
    with pytest.raises(Unavailable, match="too little free memory"):
        ears.load()
    assert models.installed("graphics")
    reason = second.STOPPED["graphics"]
    with pytest.raises(Unavailable) as problem:
        ears.load()
    assert str(problem.value) == second.DAMAGED and not models.installed("graphics")


def test_load_needs_the_download():
    with pytest.raises(Unavailable, match="Parakeet is not downloaded yet."):
        SecondEars("processor").load()


def test_cards(start, monkeypatch):
    start("", load=False)
    assert second.cards() == ["Fast", "Built in"]
    for name, sentence in (("no cards", "No card."), ("crash cards", second.STOPPED["graphics"])):
        monkeypatch.setenv("FAKE", name)
        with pytest.raises(Unavailable) as problem:
            second.cards()
        assert str(problem.value) == sentence


def test_without_the_files_for_the_card(monkeypatch, tmp_path):
    """The real other process, up to the point where it needs a card."""
    monkeypatch.setattr(second, "LIBRARY", tmp_path / "whisper.dll")
    with pytest.raises(Unavailable, match="Install Lingua again"):
        second.cards()


APP = """
import multiprocessing, runpy, sys, time
from lingua import app, second
def main(arguments):
    print("window", flush=True)
    helper = second._Helper("graphics")
    print(helper._process.pid, flush=True)
    try:
        helper.ask(("cards", "missing.dll"), 30, list)
    except second.Unavailable as problem:
        print(problem, flush=True)
    time.sleep(60)
app.main = main
runpy.run_module("lingua", run_name="__main__", alter_sys=True)
"""


def test_lingua_opens_once_and_takes_the_other_process_with_it(tmp_path):
    """Started like `python -m lingua`, and ended by force."""
    environment = os.environ | {"LINGUA_DATA": str(tmp_path), "QT_QPA_PLATFORM": "offscreen"}
    app = subprocess.Popen([sys.executable, "-c", APP], stdout=subprocess.PIPE, text=True, env=environment,
                           cwd=Path(__file__).parents[1])
    try:
        assert app.stdout.readline() == "window\n"
        helper = psutil.Process(int(app.stdout.readline()))
        assert app.stdout.readline() == second.NO_FILES + "\n"
        assert helper.is_running()
    finally:
        app.kill()
    with suppress(psutil.NoSuchProcess):
        until(lambda: helper.status() == psutil.STATUS_ZOMBIE)
    assert app.stdout.read() == ""  # no second window


@pytest.mark.parametrize("language", sorted(models.LANGUAGES))
def test_better_takes_the_corrected_sentence(language):
    kept = [checked for live, checked in PAIRS[language] if better(live, checked, language) != checked]
    # Said were 11, 4, 2 and 6. And the live model wrote ninety for 4892, which is another number.
    assert kept == [checked for _, checked in PAIRS[language] if "11426" in checked or "4892 m Höhe" in checked]


@pytest.mark.parametrize("language", ["en", "ja", "zh"])
def test_better_never_shows_an_invented_sentence(language):
    lives = [live for live, _ in PAIRS[language]]
    for live in lives + [""]:
        for invented in INVENTED[language]:
            assert better(live, invented, language) == live


def test_better_never_shows_another_or_a_repeated_sentence():
    for language, pairs in PAIRS.items():
        for number, (live, _) in enumerate(pairs):
            assert better(live, "", language) == live
            assert better("", live, language) == ""
            assert better(live, pairs[number - 1][1], language) == live
            assert better(live, f"{live} {live}", language) == live


def test_better_never_shows_a_corrected_sentence_twice():
    """Real corrections are often shorter than the live text, so half of the letters can still be the same."""
    for language, pairs in PAIRS.items():
        for live, checked in pairs:
            assert better(live, f"{checked} {checked}", language) == live
    assert better("No no", "No, no!", "en") == "No, no!"


@pytest.mark.parametrize("live, checked, language", [
    ("I know", "I don't know.", "en"), ("I don't know", "I know.", "en"), ("we can", "We can't.", "en"),
    ("acertando onze quatro e dois seis", "acertando 11426.", "pt"),
    ("Yes", "5", "en"), ("...", "", "en")])
def test_when_in_doubt_the_live_words_stay(live, checked, language):
    assert better(live, checked, language) == live


@pytest.mark.parametrize("live, checked, language", [
    ("In seventeen sixty seven it began", "In 1767, it began.", "en"), ("I am twenty five", "I am 25.", "en"),
    ("seventeen sixty seven", "1767", "en"), ("twenty five", "25", "en"), ("Yes", "Yes.", "en"), ("据警方城", "据警方称", "zh"),
    ("siebzehnhundertsieben und sechzig wurden die ersten", "1767 wurden die ersten", "de"),
    ("one hundred thousand people", "100,000 people", "en"), ("12345 Stimmen", "12345 Stimmen!", "de"),
    ("vinte e um a vinte", "21 a 20", "pt"), ("日本には約七千の島があり", "日本には約7000の島があり、", "ja")])
def test_numbers_and_short_sentences_are_still_corrected(live, checked, language):
    assert better(live, checked, language) == checked


@pytest.mark.parametrize("live, checked, shown, language", [
    ("Alex is here", "Alex is here. Bye.", "Alex is here.", "en"),
    ("他在那里说话", "他在那里说话。好", "他在那里说话。", "zh"),
    ("ein Didnat Finnish erhielt.", "ein Did Not Finish erhielt. 36.", "ein Did Not Finish erhielt.", "de"),
    ("He came, she left", "He came. She left.", "He came. She left.", "en")])
def test_a_last_sentence_that_nobody_said_is_cut_off(live, checked, shown, language):
    assert better(live, checked, language) == shown


def whisper(tmp_path, monkeypatch, devices):
    """whisper.cpp with these cards: (name, sort, address)."""
    lib = SimpleNamespace(ggml_log_set=lambda *_: None, whisper_log_set=lambda *_: None,
                          ggml_backend_dev_count=lambda: len(devices), ggml_backend_dev_get=lambda at: devices[at])
    monkeypatch.setattr(second.ctypes, "CDLL", lambda name: lib)
    monkeypatch.setattr(second._Whisper, "_declare", lambda self, devices, base: setattr(self, "_base", base))
    monkeypatch.setattr(second._Whisper, "_look", lambda self, device: second._Card(
        description=device[0].encode(), type=device[1], device_id=device[2]))
    (tmp_path / "whisper.dll").touch()
    return second._Whisper(tmp_path / "whisper.dll")


def test_the_name_of_a_card_never_means_another_one(monkeypatch, tmp_path):
    one, other, small = ("Twin", 1, b"0000:01:00.0"), ("Twin", 1, b"0000:02:00.0"), ("Small", 2, b"0000:05:00.0")

    def found(*devices):
        return {name: device for name, _, device in whisper(tmp_path, monkeypatch, devices).cards}
    both = {"Twin (0000:01:00.0)": one, "Twin (0000:02:00.0)": other, "Small": small}
    assert found(small, one, other) == found(other, one, small) == both
    assert list(found(small, one)) == ["Twin", "Small"]  # the dedicated one first
    assert found(small, other) == {"Twin": other, "Small": small}
    assert len(found(("Twin", 1, None), ("Twin", 1, None))) == 2


@pytest.mark.parametrize("failed, over, error", [(0, False, ""), (-6, True, ""), (-6, False, "stopped"), (0, None, "")])
def test_whisper_keeps_nothing_of_a_sentence(monkeypatch, tmp_path, failed, over, error):
    ears, states = whisper(tmp_path, monkeypatch, [("Card", 1, None)]), []

    def full(model, state, how, sound, length):
        assert states == [state] and how.no_context and how.language == b"en"
        if over is None:
            raise OSError
        return failed
    ears._model = 1
    ears._lib = SimpleNamespace(  # no function that works without a state of its own or gives settings to be freed
        whisper_full_default_params=lambda strategy: second._Full(),
        whisper_init_state=lambda model: states.append(7) or 7, whisper_free_state=states.remove,
        whisper_full_with_state=full, whisper_full_n_segments_from_state=lambda state: 1,
        whisper_full_get_segment_text_from_state=lambda state, at: b" Hello. ")
    with suppress(OSError), pytest.raises(Unavailable, match=error) if error else nullcontext():
        assert ears.hear(SOUND, "en", lambda: bool(over)) == ("" if over else "Hello.")
    assert not states


def test_too_little_memory_is_only_said_when_that_is_it(monkeypatch, tmp_path):
    ears = whisper(tmp_path, monkeypatch, [("Card", 1, None)])
    ears._base.ggml_backend_dev_init, ears._base.ggml_backend_free = lambda *_: 1, lambda card: None
    ears._lib = SimpleNamespace(whisper_context_default_params=second._Context,
                                whisper_init_from_file_with_params_no_state=lambda *_: None)
    for free, reason in (([5, 5], second.STOPPED["graphics"]), ([5, 1], second.FULL), ([1], second.FULL)):
        monkeypatch.setattr(ears, "_look", lambda device: second._Card(memory_free=free.pop(0)))
        with pytest.raises(Unavailable) as problem:
            ears.open("model.bin", 0, None, 5)
        assert str(problem.value) == reason and not free


def test_a_sentence_the_model_skipped_is_heard_once_more_without_the_next_one():
    def line(after, tail=1.0):
        sound = np.zeros(second.RATE * 5, np.float32)
        return Line(1, "They build a bridge over the river.", 0, 3, True, sound, "", after, tail)

    def hear(line, *answers):
        heard = []
        ears = SimpleNamespace(hear=lambda sound, language, over: heard.append(len(sound) / second.RATE) or answers[len(heard) - 1])
        return second.hear_again(ears, line, "en"), heard
    right = "They built a bridge over the river."
    assert hear(line(" In spring"), right) == (right, [5])
    assert hear(line(" In spring"), "In spring", right) == (right, [5, 4.2])
    assert hear(line(" In spring"), "In spring", "Bye.") == (line("").text, [5, 4.2])
    assert hear(line(" In spring"), "In spring", "") == ("", [5, 4.2])  # cancelled
    assert hear(line(" In spring"), "") == ("", [5])
    assert hear(line(""), "Thank you.") == (line("").text, [5])  # noise, or music at the end
    assert hear(line(" In spring"), line("").text) == (line("").text, [5])


@pytest.mark.parametrize("language, said, numbers, others", [
    ("en", "seventeen sixty seven", "17 67 1767", "84 7 1700"), ("en", "Attack from behind", "", "123"),
    ("en", "one hundred and five dogs, two million", "105 2 2000000", "100 5 1002"), ("en", "It costs 100 dollars", "100", "1 00"),
    ("en", "the twenty first of often nine", "21 9", "20 1 10"), ("en", "two point five", "2 5", "25"),
    ("en", "eleven fours and two sixes", "2", "26 1126"), ("en", "one two three", "123 12 1", "6"),
    ("en", "the fourth, the fifth, the sixth, the seventh", "4 5 6 7", "40 50 60 70"),
    ("en", "in the forties, sixties and eighties, the seventieth", "40 60 80 70", "4 6 8 7"),
    ("de", "siebzehnhundertsieben und sechzig", "1767", "1707 60"), ("de", "im achtzehnten Jahrhundert", "18", "8 10 100"),
    ("de", "viertausendachthundertzweiundneunzig Meter", "4892 4", "92"), ("de", "Tor einundzwanzig", "21", "12 20"),
    ("de", "sechs und dreißig hundertsechzehn Teilnehmer, fünfzehnhundert", "36 116 1500", "3616 3600"),
    ("pt", "vinte e um a vinte", "21 20", "1 2120"), ("pt", "cento e oito pratos", "108", "100 8"),
    ("pt", "o sexto, a sétima, o oitavo, a nona", "6 7 8 9", ""), ("ru", "двадцать четвёртый, сороковой", "24 40", "20 4"),
    ("ru", "четыре тысячи восемьсот девяносто два метра", "4892", "92 800"), ("ru", "семьдесят ранов", "70", "7 10"),
    ("ja", "千九百七十八年の約七千、三十分", "1978 7000 30", "78 3"), ("zh", "二 十 一 比 二 十", "21 20", "2 1"),
    ("ko", "이백만년 백십육명의 십팔세기", "2000000 116 18", "16 8")])
def test_a_number_only_stands_for_the_words_that_mean_it(language, said, numbers, others):
    found = second._numbers(said, language)
    assert set(numbers.split()) <= found and not found & set(others.split()), found


@pytest.mark.parametrize("live, checked, shown", [
    ("The cost is 100 dollars.", "The cost is 1.00 dollars.", False), ("Attack from behind.", "Attack 123.", False),
    ("We will all attack them from behind now", "We will all attack them 123 now", False), ("Gate twelve", "Gate 21", False),
    ("The cost is five thousand dollars", "The cost is 5,000 dollars.", True), ("Gate twenty one", "Gate 21", True)])
def test_no_digits_show_that_nobody_said(live, checked, shown):
    assert (better(live, checked, "en") == checked) == shown


@pytest.mark.parametrize("language, live, checked, more", [
    ("en", "Move to the bridge.", "Move to the bridge, stop.", True), ("en", "Move to the bridge", "No, move to the bridge", True),
    ("en", "Move to the brid", "Move to the bridge.", False), ("en", "take the bird gate", "Take the third gate.", False),
    ("en", "run nao", "Run now!", False), ("en", "Go in", "Go in no", True), ("ja", "橋で待って", "橋で待ってる", True),
    ("ja", "端で待ってる。", "橋で待ってる。", False), ("en", "go", "...", False)])
def test_new_words_at_the_edge_of_a_sentence_are_found(language, live, checked, more):
    assert second.added(live, checked, language) == more


def test_a_question_that_nobody_wants_any_more_is_never_asked(start):
    ears = start("silent")
    asked = ears._helper._last
    assert ears.hear(SOUND, "en", lambda: True) == "" and ears._helper._last == asked


def test_better_takes_digits_for_number_words():
    live, checked = "Seventy runs in just forty one balls, hitting eleven", "70 runs in just 41 balls, hitting 11 fours."
    assert better(live, checked, "en") == checked
    assert better("Seventy runs in just forty one balls", "The year 2000 was 100% better", "en").startswith("Seventy")


@pytest.mark.parametrize("language, heard, before, line, after, own", [
    ("en", "Archipelago, Japanese cuisines feature dishes, the main flavorings the Japanese food.", "throughout the Archipelago,",
     "Japanese cuisine features dishes, the main flavorings,", " the Japane", "Japanese cuisines feature dishes, the main flavorings"),
    ("en", "Then Laka Singh took the lead in singing", "", "Lock a sing to delete and singing", "",
     "Then Laka Singh took the lead in singing"),
    ("en", "comments and encouragement sent to her.", "positive comments", "and encouragements sent to her", "",
     "and encouragement sent to her."),
    ("zh", "木轮在1767年第一条全铁轨道问世,然后", "最终木轮在", "1767 年第一条全铁轨道问世，", "然后", "1767年第一条全铁轨道问世,"),
    ("ja", "着く。橋の近くで待ってる。急いで", "もうすぐ着く。", "橋の近くで待ってる。", "急い", "橋の近くで待ってる。"),
    ("ja", "協定が結ばれれば10年間にわたる", "協定が結われれば", "十年間にわたる", "", "10年間にわたる"),
    ("de", "", "Komm", "Lauf weg!", "", ""), ("ru", "!", "", "Беги!", "", "")])
def test_only_the_words_of_the_sentence_itself_are_taken(language, heard, before, line, after, own):
    assert second.own_part(heard, before, line, after, language) == own


def test_the_models_are_in_the_catalogue():
    assert models.CHECK_LANGUAGES["graphics"] == set(models.LANGUAGES)
    assert set(models.CHECK) == set(models.CHECK_LANGUAGES) == {"processor", "graphics"}
    for key, model in models.CHECK.items():
        assert models.describe(key) == (model.title, models.size_text(model.size), model.note + ".")
        assert models.size(key) == model.size and not models.installed(key)
