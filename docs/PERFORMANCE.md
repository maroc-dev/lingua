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

Nemotron Live calculates only while there is sound that could be a voice. All sources share one copy and take turns.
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
then waits 20 s before it tries again. It never starts while a translation is still waiting. The loss of frames in a game has
not been measured with this turned on.
