# What the subtitle overlays cost

Lingua must stay out of the way of a game. These numbers show what the floating subtitle overlays cost on their own,
without speech recognition or translation.

## How it was measured

`python tools/measure_overlays.py` runs six cases, each in its own new process, one after the other:
no overlay, 1, 2 and 4 overlays, 4 hidden overlays, and 4 overlays in Edit mode. Each case first shows one subtitle and
waits one second, so the first show and font loading are not counted (an empty overlay stays hidden), then adds a new subtitle (English with a Japanese translation) to every overlay every
2 seconds for 10 seconds, with the normal Qt event loop.

- **Processor**: processor time of the whole process during those 10 seconds, as a share of one core.
  Task Manager divides this by the number of logical processors.
- **Memory**: resident memory of the process at the end. Python, Qt and Lingua's modules alone take most of it,
  so compare each case with "No overlay".
- **Repaints** and **Time per repaint**: how often an overlay drew itself and how long one drawing took on average.

It takes about 70 seconds and uses a temporary data folder, never your settings.

## Linux, offscreen (not Windows)

Measured on the development computer under Linux with Qt's offscreen platform, so nothing is shown on a real screen
and the desktop compositor costs nothing. 16 logical processors, Python 3.14. Use these only to compare cases with each
other, not as Windows numbers.

| Case | Processor | Memory | Repaints | Time per repaint |
|---|---|---|---|---|
| No overlay | 0.0% | 118 MB | 0 | – |
| 1 overlay | 0.1% | 136 MB | 5 | 1.04 ms |
| 2 overlays | 0.1% | 136 MB | 10 | 0.62 ms |
| 4 overlays | 0.1% | 136 MB | 20 | 0.48 ms |
| 4 hidden | 0.0% | 121 MB | 0 | – |
| 4 in Edit mode | 0.1% | 138 MB | 20 | 0.46 ms |

Hidden overlays do not draw at all, as intended: hiding an overlay only hides it, its source keeps listening.

## Windows

Measured on GitHub's Windows test machine: Windows Server 2025, build 26100 like Windows 11 24H2, 4 logical processors, no graphics card, Python 3.12.
A gaming PC has more to spare. To measure yours, run `python tools/measure_overlays.py`.

| Case | Processor | Memory | Repaints | Time per repaint |
|---|---|---|---|---|
| No overlay | 0.0% | 89 MB | 0 | – |
| 1 overlay | 0.0% | 96 MB | 5 | 1.92 ms |
| 2 overlays | 0.2% | 96 MB | 10 | 1.19 ms |
| 4 overlays | 0.2% | 97 MB | 20 | 0.81 ms |
| 4 hidden | 0.0% | 91 MB | 0 | – |
| 4 in Edit mode | 0.2% | 98 MB | 20 | 0.75 ms |

Listening and translating cost far more than drawing. With one source of continuous English speech, the installed app used 0.88 of one
core and 336 MB on the same machine, and the first subtitle appeared 3.5 seconds after the sound started.
