# What the subtitle overlays cost

Lingua must stay out of the way of a game. These numbers show what the floating subtitle overlays cost on their own,
without speech recognition or translation.

## How it was measured

`python tools/measure_overlays.py` runs nine cases, each in its own new process, three at a time:
no overlay, 1, 2 and 4 overlays, 1 and 4 overlays whose words appear while people talk, 4 that wait for speech, 4 hidden
ones, and 4 in Edit mode. Each case first shows one subtitle and waits one second, so the first show and font loading are not
counted, then adds a new subtitle (English with a Japanese translation) to every overlay every 2 seconds for 10 seconds, with
the normal Qt event loop.

- **Processor**: processor time of the whole process during those 10 seconds, as a share of one core.
  Task Manager divides this by the number of logical processors.
- **Memory**: resident memory of the process at the end. Python, Qt and Lingua's modules alone take most of it,
  so compare each case with "No overlay".
- **Repaints** and **Time per repaint**: how often an overlay drew itself and how long one drawing took on average.

It takes about 40 seconds and uses a temporary data folder, never your settings.

## Linux, offscreen (not Windows)

Measured on the development computer under Linux with Qt's offscreen platform, so nothing is shown on a real screen
and the desktop compositor costs nothing. 16 logical processors, Python 3.14. Use these only to compare cases with each
other, not as Windows numbers.

| Case | Processor | Memory | Repaints | Time per repaint |
|---|---|---|---|---|
| No overlay | 0.0% | 112 MB | 0 | – |
| 1 overlay | 0.3% | 129 MB | 6 | 1.18 ms |
| 2 overlays | 0.6% | 129 MB | 12 | 0.88 ms |
| 4 overlays | 0.7% | 131 MB | 24 | 0.34 ms |
| 1 with live words | 1.6% | 134 MB | 30 | 1.04 ms |
| 4 with live words | 2.5% | 134 MB | 132 | 0.37 ms |
| 4 waiting for speech | 0.0% | 131 MB | 0 | – |
| 4 hidden | 0.1% | 115 MB | 0 | – |
| 4 in Edit mode | 0.6% | 133 MB | 24 | 0.34 ms |

Hidden overlays and those that wait for speech do not draw at all, as intended. Hiding an overlay only hides it, its source keeps listening.

## Windows

Measured on GitHub's Windows test machine: Windows Server 2025, build 26100 like Windows 11 24H2, 4 logical processors, no graphics card, Python 3.12.
A gaming PC has more to spare. To measure yours, run `python tools/measure_overlays.py`.

| Case | Processor | Memory | Repaints | Time per repaint |
|---|---|---|---|---|
| No overlay | 0.0% | 89 MB | 0 | – |
| 1 overlay | 0.2% | 97 MB | 5 | 1.18 ms |
| 2 overlays | 0.3% | 97 MB | 10 | 0.43 ms |
| 4 overlays | 0.0% | 98 MB | 20 | 0.28 ms |
| 1 with live words | 0.6% | 97 MB | 30 | 0.60 ms |
| 4 with live words | 0.5% | 98 MB | 116 | 0.16 ms |
| 4 waiting for speech | 0.0% | 98 MB | 0 | – |
| 4 hidden | 0.0% | 91 MB | 0 | – |
| 4 in Edit mode | 0.5% | 99 MB | 20 | 0.28 ms |

# What live speech recognition costs

Measured with `python tools/measure_speech.py` on the same Windows test machine, one source that never stops talking, 2 threads:

| Speech model | How it works | Calculating | Memory |
|---|---|---|---|
| Nemotron Live | 79 ms for every 0.56 s of sound, so words appear while people talk | 14% of the time | 1016 MB |
| Whisper Base | 462 ms for a piece of up to 5 s, after it was said | 9% of the time | 336 MB, the whole app |

Nemotron Live calculates only while there is sound that could be a voice. All sources share one copy of the model. Since
this measurement each source calculates on one thread, and up to two sources at once.
The translation of a sentence is renewed at every third new word (eight characters in Chinese and Japanese) and at its end.
Each new translation words the start of a sentence a bit differently. With a new one for every word, 1.7 to 4.3 times the length
of a sentence was written anew on the screen. This way it is about once, and twice from Japanese.

# What hearing each sentence again brings

Share of words that are wrong, for Chinese, Japanese and Korean of characters, in 20 recordings of each language from the FLEURS
collection. "Joined" plays them without a pause between them, so Lingua has to find the sentences itself, as in a long talk.
Measured with `python tools/measure_accuracy.py en processor` (or `graphics`), which runs Lingua's own code.

| Mistakes in percent | en | de | pt | ru | ja | zh | ko |
|---|---|---|---|---|---|---|---|
| One by one, live words | 6.8 | 11.5 | 11.7 | 15.9 | 14.6 | 16.8 | 11.1 |
| One by one, again on the processor | 5.0 | 6.1 | 8.7 | 5.9 | – | – | – |
| One by one, again on the graphics card | 4.2 | 5.3 | 6.0 | 7.3 | 4.1 | 5.7 | 8.1 |
| Joined, live words | 7.9 | 11.5 | 10.0 | 16.1 | 15.0 | 17.6 | 11.6 |
| Joined, again on the processor | 4.7 | 6.1 | 7.9 | 8.6 | – | – | – |
| Joined, again on the graphics card | 5.3 | 6.6 | 7.5 | 8.3 | 5.3 | 7.7 | 6.8 |

A number written with digits instead of words counts as a mistake or not as the recording's own text has it. 20 recordings are
few, so differences of one or two points between the processor and the graphics card say nothing.

What it costs, on the development computer under Linux (16 threads, graphics built into the processor: Radeon 680M):

| | Usual time for a sentence | Slowest | Memory |
|---|---|---|---|
| Processor, 2 threads | 0.4 to 0.6 s | 1.3 s | 1.7 GB |
| Graphics card | 1.4 to 1.7 s | 4.2 s | 135 MB, and about 0.9 GB on the card |

On a busy computer the graphics card needed up to 8 s. A sentence that is not ready after 4 s keeps its live words, and Lingua
then waits 20 s before it tries again. It never starts while a translation is still waiting. What a game loses with this
turned on is [further down](#with-hear-each-sentence-again).

# What a game loses

The budget: while one source talks without a pause, a game loses at most 3% of its average frames and at most 5% of its
slowest one percent. While nobody talks Lingua does nothing.

`python tools/measure_game.py` plays a game and runs the real Lingua next to it, in turns: alone, with, alone, with. The game
is a process of its own. Each frame is the same work, a little on one thread and then a load spread over several threads, as fast
as they go and with normal priority. One game uses every thread of the PC, the other half of them, or as many as
`--game 6,12` says. Lingua runs with its real models, translation, dictionary and subtitle box. Only the recording is
replaced, by people who talk without a pause.
It downloads about 0.8 GB of models the first time. `python tools/measure_game.py D:\models` keeps them for the next time.
`--sources 4` measures up to four sources that talk at once. `--check processor` or `--check graphics` turns "Hear each
sentence again" on, and counts the processor time and memory of its own process too. It downloads one more model of 0.6
to 0.7 GB.

A loss that the game alone also shows against itself is marked as noise. Close other programs until that spread is well
below the budget, or the table says nothing.

**The budget for the average frames is not met on the PCs measured here.** One source that talks costs 3 to 7% of them on
eight real cores and 3 to 18% on two, instead of at most 3%. The slowest one percent stayed within
its 5% in the quietest run on two real cores, but not in every other one. On eight it lost up to 19%. "Noise" means that the
game alone varies by as much. Bold is over the budget.

### Windows, two real cores

GitHub's test machine: Windows Server 2025, 4 logical processors on two real cores, no graphics card. This is the hardest
case. Minus means frames lost. The noise was 1.3% and 2.1% for the first game, 3.4% and 30.4% for the second.

| Game | Lingua | Average frames | Slowest 1% | Processor | Words / translation after |
|---|---|---|---|---|---|
| 4 of 4 threads | 1 source, silent | +0.2%, noise | +0.9%, noise | 0.00 cores | nothing said |
| | 1 source that talks | **-4.2%** | -2.2% | 0.18 cores | 4.29 s / 4.72 s |
| | the same with "Subtitles first" | **-9.0%** | **-7.7%** | 0.33 cores | 0.71 s / 0.78 s |
| | 2 sources that talk | **-4.8%** | -2.1%, noise | 0.21 cores | 4.82 s / 5.16 s |
| | 3 sources that talk | **-6.4%** | -3.6% | 0.27 cores | 6.34 s / none in 6 s |
| | 4 sources that talk | **-5.3%** | -3.4% | 0.22 cores | none in 6 s |
| 2 of 4 threads | 1 source that talks | **-11.7%** | +7.2%, noise | 0.38 cores | 0.62 s / 0.69 s |
| | 2 sources that talk | **-20.8%** | -21.5%, noise | 0.72 cores | 0.65 s / 0.72 s |
| no game | 1 source that talks | | | 0.29 cores | 0.54 s / 0.62 s |
| | 2 sources that talk | | | 0.58 cores | 0.65 s / 0.80 s |
| | 3 sources that talk | | | 0.96 cores | 0.57 s / 0.58 s |
| | 4 sources that talk | | | 1.17 cores | 0.67 s / 0.72 s |

A silent source costs nothing that can be measured. A game on two threads fills both real cores. Whatever Lingua calculates
then shares a core with the game, also at the lowest priority. Staying below 3% there would take about a quarter of the
calculation of today, so a much smaller speech model or a processor with more real cores.

Four more runs on other machines of the same kind, with one source:

| Game | Average frames | Noise | Slowest 1% |
|---|---|---|---|
| 4 of 4 threads | -4.2, -2.7, -6.9, -4.9% | 4.3, 6.9, 3.9, 5.0% | noise in three runs, -47.2% in one (noise 24.0%) |
| 2 of 4 threads | -11.2, -17.7, -15.5, -14.2% | 0.7 to 2.0% | -3.2 to -8.1% |

#### Most subtitles are missing when a game needs the whole PC

With "Game first", which is on from the start, Lingua gets too little time on such a PC to follow. This is one source for
60 seconds:

| | Speech with words on the screen | with a translation | Words / translation after |
|---|---|---|---|
| without a pause, no game | all | all | 0.57 s / 0.64 s |
| without a pause, game on 4 of 4 threads | **8 of 60 s** | 8 s | 6.77 s / 8.19 s |
| the same in two other runs | **8 and 3 of 60 s** | 6 and 2 s | 6.82 and 7.43 s / 8.54 and 9.11 s |
| the same two with "Subtitles first" | 60 and **45 of 60 s** | all and 48 s | 1.69 and 5.46 s / 1.94 and 5.56 s |
| 5 s of speech, 5 s of silence, no game | all, 31 s | 31 s | 0.59 s / 0.66 s |
| the same, game on 4 of 4 threads | **18 of about 31 s** | 16 s | 5.89 s / 7.35 s |

Nothing of what was missing had reached the history by the end of that minute. After a minute Lingua drops it.

**If that happens on your PC, open Languages and choose "Subtitles first" next to "When your PC is fully busy".** In a
whole minute that brought back all words on one machine and three quarters of them on a slower one. On
[eight real cores](#16-logical-processors-eight-real-cores) it brought back almost all. In turns of 6 seconds it cost the game
9.0% instead of 4.2% of its average frames and 7.7% instead of 2.2% of its slowest one percent. A frame limit in the
game that leaves some processor time free should help as well, but that was not measured.

### 16 logical processors, eight real cores

A laptop with a Ryzen 7 7735HS under Linux. Linux has other priorities than Windows, so the lowest one there stands in for
the one of Windows. Other programs ran at the same time. The rows come from two runs. The slowest one percent varied by
5 to 33% without Lingua, so it is left out.

| Game | Lingua | Average frames | Noise | Processor | Words / translation after |
|---|---|---|---|---|---|
| 4 threads | 1 source that talks | **-3.3%** | 1.6% | 0.44 cores | 0.65 s / 0.83 s |
| | 2 sources that talk | **-7.4%** | 1.6% | 1.00 cores | 0.67 s / 0.72 s |
| 6 threads | 1 source that talks | **-3.7%** | 0.9% | 0.50 cores | 0.67 s / 0.84 s |
| | 2 sources that talk | **-9.5%** | 0.9% | 1.10 cores | 0.71 s / 0.81 s |
| 8 threads | 1 source that talks | **-6.3%** | 1.0% | 0.61 cores | 0.73 s / 0.87 s |
| | 2 sources that talk | **-12.1%** | 1.0% | 1.24 cores | 0.73 s / 0.83 s |
| 12 threads | 1 source, silent | +0.5%, noise | 2.9% | 0.01 cores | nothing said |
| | 1 source that talks | **-5.2%** | 2.9% | 0.83 cores | 0.84 s / 1.07 s |
| | 2 sources that talk | **-15.2%** | 2.9% | 1.93 cores | 0.95 s / 1.20 s |

One source for 60 seconds without a pause, on the same laptop in another run:

| | Speech with words on the screen | with a translation | Words / translation after | Processor |
|---|---|---|---|---|
| no game | all | all | 0.65 s / 0.75 s | 0.37 cores |
| game on 16 of 16 threads | **22 of about 60 s** | 22 s | 5.65 s / 6.60 s | 0.61 cores |
| the same with "Subtitles first" | 59 s | 60 s | 0.98 s / 1.23 s | 1.05 cores |

The frames of the game were not counted in that minute.

### With "Hear each sentence again"

The same laptop, one source that talks without a pause. "Off" was measured again right before, so the three can be compared.
In brackets is the noise of that run. Below it a loss says nothing.

| Game | Hear each sentence again | Average frames | Slowest 1% | Processor | Heard again / given up |
|---|---|---|---|---|---|
| 4 threads | off | **-4.2%** (0.8) | -4.6%, noise (9.6) | 0.45 cores | |
| | processor | **-5.2%** (1.1) | **-17.1%** (7.8) | 0.69 cores | 12 / 0 |
| | graphics card | **-26.5%** (1.0) | **-62.8%** (1.1) | 0.73 cores | 16 / 0 |
| 8 threads | off | **-7.3%** (1.1) | **-18.7%** (6.9) | 0.59 cores | |
| | processor | **-10.1%** (1.8) | **-17.4%** (5.8) | 0.93 cores | 11 / 0 |
| | graphics card | **-21.0%** (1.3) | **-43.0%** (3.1) | 0.78 cores | 10 / 2 |
| 12 threads | off | **-7.2%** (0.4) | **-17.7%** (1.9) | 0.88 cores | |
| | processor | **-9.5%** (2.3) | **-20.8%** (7.6) | 1.30 cores | 14 / 0 |
| | graphics card | **-17.8%** (1.3) | **-34.3%** (10.0) | 1.08 cores | 7 / 2 |

**On the processor** it costs 1 to 3 percent of the average frames on top, not much more than the noise, and memory grows
from 1.2 to 2.5 GB. With a game on 4 threads the slowest one percent got worse too, with the larger games it did not.

**On a graphics card that is built into the processor, leave it off while you play.** This game draws nothing and still
lost 18 to 27%. The card (Radeon 680M) shares the memory, power and cooling of the processor, which is the likely reason,
but that was not tested. **What a real game loses on the graphics card is not in these numbers.** It needs the card for
itself, so expect it to lose more on a card like this one. A card of its own was not measured at all.

When a game needs every thread, hearing again hardly happens with "Game first". In one minute without a pause:

| | Processor: heard again / given up | Graphics card: heard again / given up |
|---|---|---|
| no game | 12 / 0 | 14 / 0 |
| game on 16 of 16 threads, "Game first" | 1 / 0 | 1 / 0 |
| the same with "Subtitles first" | 10 / 0 | 1 / 2 |

The other sentences keep their live words.

**On Windows with two real cores**, on the processor: a game on 2 of 4 threads lost **28.2%** of its average frames and **41.7%** of
its slowest one percent, with one frame of 156 ms. That run was noisy (11.5% and 14.8%), but without hearing again the same
game lost 11 to 18%. A game on 4 of 4 threads lost 3.5%, because no sentence was heard again at all. Memory grew from 1.1 to
1.8 GB. On such a PC, leave it off while you play. The graphics card was not measured on Windows.

## What Lingua does about it

- With "Game first", speech and translation only get the processor time that everything else leaves free. The window, the
  subtitles and the recording keep their priority. The window was held up for 10 ms at most, and for 24 ms while sentences
  were heard again.
- Each step of the speech model stays on one thread. With a second one Lingua needed 0.79 instead of 0.45 cores
  without a game, measured in two separate runs.
- It does not choose processors itself. Keeping the model on one real core was measured on eight cores: with one source the
  game lost about the same, with two sources more, and the words came later.
- When the speech model is more than 6 seconds behind, it goes on with what is said now. The older sentences follow in a
  quiet moment and are only in the history. After a minute they are dropped.

## What this cannot show

- The graphics card. The game draws nothing, so what a real game loses on it is missing everywhere here, above all when
  sentences are heard again on that card.
- What the Windows desktop does when a transparent window lies above a game. That can cost frames of its own, above all
  when it takes the game out of its direct way to the screen.
- What real game engines do: their own thread priorities, frame limits, anti-cheat, exclusive full screen.
- The recording of the sound itself.

## Measure it with your own game

You need [PresentMon](https://github.com/GameTechDev/PresentMon/releases), a free tool from Intel. It watches the frames from
outside and does not touch the game.

1. Download `PresentMon-...-x64.exe` from that page and rename it to `PresentMon.exe`. Open the Start menu, type PowerShell,
   and choose "Run as administrator". Go to the folder of the file with `cd`.
2. Turn off the frame limit and V-Sync in the game. Go to a place that looks the same every time, such as a replay, a
   benchmark or a spot where you stand still. Let it run for a minute first.
3. Without Lingua, type this and go back to the game at once. It waits 10 seconds and then records one minute. Replace
   `game.exe` with the name that Task Manager shows under Details.

   `.\PresentMon.exe --process_name game.exe --delay 10 --timed 60 --terminate_after_timed --output_file alone.csv`
4. Start Lingua, let it listen to a video where somebody talks all the time, and record again with `with.csv` as the name.
5. Do both once more as `alone2.csv` and `with2.csv`. If the two runs without Lingua differ as much as those with it, the
   difference is noise.
6. This shows the average frames and the slowest one percent of each file:

   ```powershell
   foreach ($file in "alone", "with", "alone2", "with2") {
     $ms = Import-Csv "$file.csv" | ForEach-Object { [double]::Parse($_.MsBetweenPresents, [cultureinfo]::InvariantCulture) } | Sort-Object
     $slow = $ms | Select-Object -Last ([math]::Max(1, [math]::Floor($ms.Count / 100)))
     "{0}: {1:N1} on average, slowest 1%: {2:N1}" -f $file, (1000 / ($ms | Measure-Object -Average).Average),
       (1000 / ($slow | Measure-Object -Average).Average)
   }
   ```
