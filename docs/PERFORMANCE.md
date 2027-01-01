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
and the desktop compositor costs nothing. 16 logical processors, Python 3.14, in a run of its own. Use these only to compare
cases with each other, not as Windows numbers.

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
This is a separate run, not the one of the tables with a game further down.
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

Measured with `python tools/measure_speech.py` on the same kind of Windows test machine, in a run of its own, with 2 threads. Only
the models run, without Lingua, a translation or a game. Nemotron Live hears one sentence five times, with a pause of 0.7 s
after each. Whisper Base calculates the first 5 s of that:

| Speech model | How it works | Calculating | Memory |
|---|---|---|---|
| Nemotron Live | 79 ms for every 0.56 s of sound, so words appear while people talk | 14% of the time | 1016 MB |
| Whisper Base | 462 ms for a piece of up to 5 s, after it was said | 9% of the time | 336 MB, the whole app |

TinyASR, the recommended model, was not part of that run. The whole installed app on such a machine, while
one app talks:

| Speech model | Processor | Memory | First subtitle |
|---|---|---|---|
| TinyASR | 0.17 cores | 288 MB | 1.6 s after the sound began |
| Nemotron Live | 0.46 cores | 1017 MB | 1.8 s |

Both calculate only while there is sound that could be a voice. All sources share one copy of the model, with TinyASR those of
one language. Since the first of these measurements each source calculates on one thread, and up to two sources at once.
The translation of a sentence is renewed at every third new word (eight characters in Chinese and Japanese) and at its end.
Each new translation words the start of a sentence a bit differently. With a new one for every word, 1.7 to 4.3 times the length
of a sentence was written anew on the screen. This way it is about once, and twice from Japanese.

# How many mistakes the speech models make

Share of words that are wrong, for Chinese, Japanese and Korean of characters, in 20 recordings of each language from the FLEURS
collection. "Joined" plays them without a pause between them, so Lingua has to find the sentences itself, as in a long talk.
Measured with `python tools/measure_accuracy.py en processor` (or `graphics`). It uses Lingua's own code to find the sentences
and to hear them again, but not the whole app: nothing is translated, no game runs, and the limit of 4 s is left out, after which
a sentence keeps its live words in the app. So the table does not say how many mistakes are left next to a game.

| Mistakes in percent | en | de | pt | ru | ja | zh | ko |
|---|---|---|---|---|---|---|---|
| One by one, TinyASR while people talk | 7.6 | 11.7 | 11.5 | 12.9 | 9.1 | 6.3 | 8.7 |
| One by one, TinyASR, finished sentences | 7.4 | 9.4 | 9.2 | 9.1 | 7.8 | 6.5 | 8.3 |
| One by one, Nemotron Live | 6.8 | 11.5 | 11.7 | 15.9 | 14.6 | 16.8 | 11.1 |
| One by one, again on the processor | 5.0 | 6.1 | 9.0 | 5.6 | – | – | – |
| One by one, again on the graphics card | 4.2 | 4.6 | 5.5 | 6.5 | 4.1 | 5.9 | 8.1 |
| Joined, TinyASR while people talk | 8.9 | 10.2 | 12.8 | 10.8 | 12.3 | 7.9 | 9.6 |
| Joined, TinyASR, finished sentences | 8.9 | 10.2 | 10.2 | 8.6 | 10.3 | 7.4 | 9.4 |
| Joined, Nemotron Live | 7.9 | 11.5 | 10.0 | 16.1 | 15.0 | 17.6 | 11.6 |
| Joined, again on the processor | 4.7 | 5.9 | 8.1 | 7.0 | – | – | – |
| Joined, again on the graphics card | 5.3 | 6.1 | 7.7 | 7.8 | 5.3 | 7.9 | 6.8 |

A number written with digits instead of words counts as a mistake or not as the recording's own text has it. 20 recordings are
few, so differences of one or two points say nothing.

**TinyASR can lose words**, now and then a part of a sentence. In 20 clips of each language 0.3 to 2% of the words were missing, in Korean 5.5%,
partly because names are written with other letters there. Of speech that began in the middle of a sentence it was 3 to 10%. Made as quiet as
2% of the usual level, the numbers were about the same.

## What hearing each sentence again brings

"Again" in the table above is the setting "Hear each sentence again". It works the same with both live models.

What it costs on top, on the development computer under Linux (16 threads, graphics built into the processor: Radeon 680M):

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
It downloads about 0.2 GB of models the first time, or 0.8 GB with `--model live`, which measures Nemotron Live instead of TinyASR. `python tools/measure_game.py D:\models` keeps them for the next time.
`--sources 4` measures up to four sources that talk at once. `--check processor` or `--check graphics` turns "Hear each
sentence again" on, and counts the processor time and memory of its own process too. It downloads one more model of 0.6
to 0.7 GB.

The tool prints what each number means below its tables. In turns of a few seconds "Words / translation after" counts only
what came during the turn. Words that take longer are missing, so with a game that needs the whole PC
[the minute further down](#when-a-game-needs-the-whole-pc) says more.

A loss that the game alone also shows against itself is marked as noise. Close other programs until that spread is well
below the budget, or the table says nothing.

**With TinyASR and one source that talks, the budget for the average frames is met on eight real cores:** the game lost 0.8 to 2.3% of
them. With two sources it lost 3.4 to 4.4%, a little too much. With Nemotron Live it lost 4.1 to 10.1% and 9.2 to 18.5%. **On two real cores
only Nemotron Live was measured so far**, and there it is not met: one source costs 3 to 18%.
"Noise" means that the game alone varies by as much. Bold is over the budget.

### Windows, two real cores

GitHub's test machine: Windows Server 2025, 4 logical processors on two real cores, no graphics card. This is the hardest
case. **Everything in this part was measured with Nemotron Live**, before TinyASR came. All rows of this table come from one run. Minus means frames lost. The noise was 1.3% and 2.1% for the first game,
3.4% and 30.4% for the second.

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
calculation of today. That is worked out from the 11.7% above, as if the loss shrinks in step with the calculation, and was not
measured.

Four separate runs on other machines of the same kind, with one source:

| Game | Average frames | Noise | Slowest 1% |
|---|---|---|---|
| 4 of 4 threads | -4.2, -2.7, -6.9, -4.9% | 4.3, 6.9, 3.9, 5.0% | noise in three runs, -47.2% in one (noise 24.0%) |
| 2 of 4 threads | -11.2, -17.7, -15.5, -14.2% | 0.7 to 2.0% | -3.2 to -8.1% |

#### When a game needs the whole PC

With "Game first", which is on from the start, Lingua only gets the time that such a game leaves free, so words come later. This
is one source for 60 seconds. The frames of the game were not counted in that minute:

| | Played | Found by the model | In the subtitle box | With a translation | Only in the history | Words / translation after | Window timer late by |
|---|---|---|---|---|---|---|---|
| without a pause, no game | 59 s | 50 s | 50 s | 49 s | 0 s | 0.68 s / 0.79 s | 1 ms |
| without a pause, game on 4 of 4 threads | 58 s | **14 s** | **14 s** | 13 s | 0 s | 5.87 s / 6.83 s | 5 ms |
| the same with "Subtitles first" | 59 s | 43 s | 43 s | 42 s | 0 s | 4.26 s / 4.49 s | 7 ms |
| 5 s of speech, 5 s of silence, no game | 29 s | 27 s | 27 s | 26 s | 0 s | 0.71 s / 0.82 s | 2 ms |
| the same, game on 4 of 4 threads | 29 s | 11 s | 10 s | 10 s | 1 s | 5.84 s / 7.04 s | 1 ms |

Each second of speech counts once, and only what came during that minute. A second machine of the same kind, with "Hear each
sentence again" on the processor, brought 52, 17, 41, 25 and 14 s into the box.

So with "Game first" on such a PC, most of what is said without a pause is missing. Lingua hears the newest speech and skips what it
has no time for.

- **Found by the model** goes from the first to the last word of each sentence. The gaps between sentences are missing, so it is
  less than what was played even when no word is lost. Compare each row with the one without a game.
- **In the subtitle box** and **With a translation**: the box took them. Whether somebody could read them in time was not
  measured.
- **Only in the history**: the history took the finished sentence, the box never did. A sentence that was still going on when the
  minute ended is in neither the history nor this number.
- **Words / translation after**: the median for what the box took, from the end of the speech.
- **Window timer late by**: the most by which a timer of the window, due every 100 ms, came too late. A shorter stall between
  two of them does not show.

**If subtitles come late or are missing on your PC, open Languages and choose "Subtitles first" next to "When your PC is fully
busy".** In the minute above, 43 s of speech then reached the box instead of 14 s, and words came after 4.3 s instead of 5.9 s.
The game pays for it: in the first table it lost 9.0% instead of 4.2% of its average frames, and 7.7% instead of 2.2% of its slowest
one percent. In a later run it lost 14.6%, but the game alone already varied by 12.9%. A frame limit in the game that leaves some
processor time free may help as well, but that was not measured.

### 16 logical processors, eight real cores

A laptop with a Ryzen 7 7735HS under Linux. Linux has other priorities than Windows, so the lowest one there stands in for
the one of Windows. Both speech models were measured one right after the other. In brackets is the noise of that game.

| Game | Lingua | TinyASR: average frames | Slowest 1% | Processor | Nemotron Live: average frames | Slowest 1% | Processor |
|---|---|---|---|---|---|---|---|
| 4 threads | 1 source that talks | -0.8%, noise (0.8) | noise (20.3) | 0.13 cores | **-4.1%** (0.4) | **-7.4%** (3.0) | 0.44 cores |
| | 2 sources that talk | **-3.8%** | noise | 0.28 cores | **-9.2%** | **-19.8%** | 0.95 cores |
| 8 threads | 1 source that talks | -2.3% (0.3) | noise (8.7) | 0.17 cores | **-7.9%** (0.8) | **-11.5%** (7.4) | 0.60 cores |
| | 2 sources that talk | **-4.4%** | **-10.0%** | 0.33 cores | **-16.2%** | **-23.9%** | 1.34 cores |
| 12 threads | 1 source that talks | -1.3% (1.0) | -1.4%, noise (3.3) | 0.25 cores | **-10.1%** (1.0) | **-23.6%** (3.5) | 0.95 cores |
| | 2 sources that talk | **-3.4%** | **-7.4%** | 0.55 cores | **-18.5%** | **-23.7%** | 2.08 cores |

With TinyASR words came 0.44 to 0.46 s after the voice in every row, with Nemotron Live after 0.66 to 0.98 s. The whole app took up to
469 MB of memory with TinyASR and 1280 MB with Nemotron Live.

One source for 60 seconds without a pause, on the same laptop. The columns mean the same as [above](#when-a-game-needs-the-whole-pc):

| | Speech model | Played | In the subtitle box | With a translation | Only in the history | Words / translation after | Window timer late by |
|---|---|---|---|---|---|---|---|
| no game | TinyASR | 60 s | 55 s | 54 s | 0 s | 0.44 s / 0.53 s | 1 ms |
| | Nemotron Live | 60 s | 49 s | 48 s | 0 s | 0.65 s / 0.74 s | 1 ms |
| game on 16 of 16 threads | TinyASR | 60 s | 54 s | 53 s | 0 s | 0.51 s / 0.76 s | 8 ms |
| | Nemotron Live | 60 s | **34 s** | 34 s | 0 s | 4.59 s / 5.35 s | 3 ms |
| the same with "Subtitles first" | TinyASR | 60 s | 53 s | 52 s | 0 s | 0.46 s / 0.65 s | 8 ms |
| | Nemotron Live | 60 s | 49 s | 47 s | 0 s | 1.03 s / 1.37 s | 5 ms |

So with TinyASR on such a PC hardly any words are missing next to a game that needs every thread, and "Subtitles first" changes little.
The frames of the game were not counted in that minute. In two earlier runs Nemotron Live brought 26 s next to that game.

### With "Hear each sentence again"

The same laptop with Nemotron Live, one source that talks without a pause, each of the three in a run of its own. "Off" was measured again right
before, so they can be compared. In brackets is the noise of that run. Below it a loss says nothing.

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

When a game needs every thread, hearing again hardly happens with "Game first". In one minute without a pause, each column from another run:

| | Processor: heard again / given up | Graphics card: heard again / given up |
|---|---|---|
| no game | 12 / 0 | 14 / 0 |
| game on 16 of 16 threads, "Game first" | 1 / 0 | 1 / 0 |
| the same with "Subtitles first" | 10 / 0 | 1 / 2 |

The other sentences keep their live words.

**On Windows with two real cores**, on the processor, in a run of its own: a game on 2 of 4 threads lost **28.2%** of its average
frames and **41.7%** of its slowest one percent, with one frame of 156 ms. That run was noisy (11.5% and 14.8%), but without hearing again such a
game lost 11 to 18% in other runs. A game on 4 of 4 threads lost 3.5%, and no sentence was heard again. Memory grew from 1.1 to
1.8 GB. On such a PC, leave it off while you play. The graphics card was not measured on Windows.

## What Lingua does about it

- With "Game first", speech and translation only get the processor time that everything else leaves free. The window, the
  subtitles and the recording keep their priority.
- Each step of the speech model stays on one thread. With a second one Lingua with Nemotron Live needed 0.79 instead of 0.45 cores
  without a game, measured in two separate runs.
- It does not choose processors itself. Keeping the model on one real core was measured on eight cores: with one source the
  game lost about the same, with two sources more in two of three games, and the words mostly came later.
- When the speech model is more than 6 seconds behind, it goes on with what is said now. The older sentences follow in a
  quiet moment and are only in the history. After a minute they are dropped.

## What this cannot show

- The graphics card. The game draws nothing, so what a real game loses on it is missing everywhere here, above all when
  sentences are heard again on that card.
- What the Windows desktop does when a transparent window lies above a game. That can cost frames of its own, above all
  when it takes the game out of its direct way to the screen.
- What real game engines do: their own thread priorities, frame limits, anti-cheat, exclusive full screen.
- The recording of the sound itself.
- Whether the words were read, or drawn in time. The minutes count what the subtitle box took.

## Measure it with your own game

You need [PresentMon](https://github.com/GameTechDev/PresentMon/releases), a free tool from Intel. It watches the frames from
outside and does not touch the game.

1. Download `PresentMon-...-x64.exe` from that page and rename it to `PresentMon.exe`. Open the Start menu, type PowerShell,
   and choose "Run as administrator". Go to the folder of the file with `cd`.
2. Turn off the frame limit and V-Sync in the game. Go to a place that looks the same every time, such as a replay, a
   benchmark or a spot where you stand still. Let it run for a minute first.
3. Without Lingua, start a video where somebody talks all the time, type this and go back to the game at once. It waits
   10 seconds and then records one minute. Replace `game.exe` with the name that Task Manager shows under Details.

   `.\PresentMon.exe --process_name game.exe --delay 10 --timed 60 --terminate_after_timed --output_file alone.csv`
4. Start Lingua and let it listen to the video. **Play the same video from the same place as before**, because the video costs
   the game frames too. Record again with `with.csv` as the name.
5. Do both once more as `alone2.csv` and `with2.csv`. If the two runs without Lingua differ as much as those with it, the
   difference is noise.
6. This shows the average frames and the slowest one percent of each file. A file can hold more than the game: a launcher with
   the same name, or a second picture of the game such as an overlay. Each of them has its own process and swap chain, and mixed
   together they give wrong numbers. So this takes only the one with the most frames and shows which one that was. The process
   (the first number) must be the one that Task Manager shows for the game under Details, and the same in all files unless you
   started the game again:

   ```powershell
   foreach ($file in "alone", "with", "alone2", "with2") {
     $game = Import-Csv "$file.csv" | Group-Object ProcessID, SwapChainAddress | Sort-Object Count | Select-Object -Last 1
     $ms = $game.Group | ForEach-Object { [double]::Parse($_.MsBetweenPresents, [cultureinfo]::InvariantCulture) } | Sort-Object
     $slow = $ms | Select-Object -Last ([math]::Max(1, [math]::Floor($ms.Count / 100)))
     "{0} ({1}): {2:N1} on average, slowest 1%: {3:N1}" -f $file, $game.Name, (1000 / ($ms | Measure-Object -Average).Average),
       (1000 / ($slow | Measure-Object -Average).Average)
   }
   ```

