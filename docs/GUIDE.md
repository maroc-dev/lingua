# Guide

How to use every part of Lingua. New here? Start with the [quick start](../README.md#quick-start).

- [Reading the subtitles](#reading-the-subtitles)
- [Your own voice](#your-own-voice)
- [Moving and changing them](#moving-and-changing-them)
- [Looking up words](#looking-up-words)
- [Languages: the speech and translation models](#languages)
- [Dictionaries and pronunciation](#dictionaries-and-pronunciation)
- [Layouts](#layouts)
- [History](#history)
- [Settings and Discord names](#settings)
- [Updating and removing Lingua](#updating-and-removing-lingua)

## Reading the subtitles

The words appear while people are still talking, in yellow until the sentence is finished. **Settings** has other colours.
Between two sentences a small card stays on the screen and says what Lingua does: Listening, Paused, or waiting for the app to
open.

`Ctrl+Alt+H` hides or shows the subtitles. Lingua keeps listening while they are hidden.

Games must run in windowed or borderless mode. Lingua brings the subtitles above other windows that are always on top.
Exclusive full screen still hides every overlay, and Lingua never hooks into a game.

## Your own voice

To see what you say yourself and its translation, add a source and choose **My microphone** under **Listen to**. **I speak** is the
language you speak. It has its own subtitles, next to those of your game or call.

- Use headphones, or the microphone also hears the game, the call and what Lingua reads aloud.
- Lingua records the microphone that Windows uses by default, and follows when you change it in the settings of Windows.
- It records only while this source runs. **Pause** and **Stop** close the microphone.
- If Lingua says that Windows blocks the microphone, open the settings of Windows, **Privacy & security**, **Microphone**, and turn
  on **Let desktop apps access your microphone**.

## Moving and changing them

- `Ctrl+Alt+E` lets you move, resize and change the subtitles. Press it again to play on: clicks then go through to the app
  underneath.
- Right click the subtitles in that mode, or press the gear of a source on the Dashboard, to pause, hide, lock, change or remove
  it, or to open its earlier subtitles.

## Looking up words

Click a word in the subtitles for its meaning and sound. This works after `Ctrl+Alt+E`, or at any time with **Click without edit
mode** in the right click menu. Clicks on the subtitles then no longer reach the app underneath.

The window shows the translation and the original below each other. Point at a word, or click it, and the words that mean the same
in the other sentence light up with it. Words without a partner are a little greyer: small words and idioms often have none. Lingua
calculates the pairs on your PC, so they can be wrong. They need a dictionary only for Japanese and Chinese.

**Japanese word order**, or that of the language you are learning, puts the words of the original in the order of the translation, so
both are easier to follow. It only changes how the words stand there.

On the keyboard, the left and right arrows go from word to word, and up and down to the other sentence.

**Furigana above kanji** (Japanese) and **Pinyin above words** (Chinese) show how to say each word, like はし above 橋. Press
`Ctrl+Alt+E` and open the quick settings of the subtitles to turn them on. They need the dictionary of the language.

Japanese and Chinese have a thin line below each word, once their dictionary is downloaded. **Mark words** in the same menu turns
it off.

## Languages

<img src="images/languages.png" alt="The Languages page with the speech models and the downloads for each language">

- **Speech recognition**: which model hears the speech. TinyASR and Nemotron Live show words while people talk. TinyASR is
  smaller and faster. The Whisper models show each sentence after it was said.
- **Languages for TinyASR**: it has a small download for each language. A source brings its own, and here you can download
  others ahead or remove them.
- **Show subtitles**, with TinyASR or Nemotron Live: **Word by word** while people talk, or **Whole sentences** that
  appear once, together with their translation. Whole sentences come later but read more calmly.
- **Hear each sentence again** corrects the words and their translation once, a moment after each sentence. It makes [clearly fewer
  mistakes](PERFORMANCE.md#what-hearing-each-sentence-again-brings) and is off by default, because it costs memory and speed. It runs
  on the processor (English, German, Portuguese, Russian) or on a graphics card from NVIDIA, AMD or Intel (every language). With
  two cards, choose the one your game does not use.
- **Downloaded models** lists the speech and translation models on your PC. Press **Remove** to free the
  space. Lingua asks first if you are using the model right now.
- **Advanced** sets how many threads of the processor Lingua may use, and whether your game or the subtitles go first when the PC
  is fully busy.

You choose the translation model for each source, when you add or change it.

## Dictionaries and pronunciation

**Dictionaries**: download one per language. They work offline.

**Pronunciation**: reads words and sentences aloud.

<img src="images/pronunciation.png" alt="The Pronunciation page with the speed and a voice for each language">

| Voice | Languages | Size | Good to know |
|---|---|---|---|
| Darian Clear (recommended) | English | Included | The lightest, and it starts at once |
| Chotu-TTS | English | 5 MB | Six voices, always at normal speed |
| Kitten TTS 2 Pico | English, German, Brazilian Portuguese, Russian | 10 to 12 MB each | Four voices each, slower to start |
| Chibi-TTS | Japanese | 16 MB | Two voices |
| Voices of Windows | The ones you installed | | For the other languages, choose **Open Speech settings** and add one |

## Layouts

A layout keeps the place and look of all your subtitles. **Gaming**, **Cinema** and **Communication** are ready to use, and you
can make your own. Give a layout a shortcut, or an app that switches to it when it comes to the front. New installations start
with Communication.

## History

The last subtitles, with the names of the speakers. Each one is forgotten five minutes after it was said, and none is saved.
**Clear** forgets them at once.

## Settings

The colour of the words being said, text size, background, theme, updates and shortcuts.

**Discord names**: press **Connect** and approve in Discord to see who said each line. When you add Discord as a source,
Lingua asks whether to show who is speaking. Press **Connect** and approve in Discord, or **Not now** and connect later in
**Settings**. When another person takes over, a new line begins. When people talk at once, the line names all of them, and only the
subtitle box shortens that to the first three and how many more there were. It says **Unknown speaker** when Lingua cannot
tell. In a small box older words go first, so two people never stand below each other without their names. [More about Discord names](DISCORD.md).

## Performance

The **Performance** page shows what Lingua costs right now. [Performance](PERFORMANCE.md) has the measurements and how to repeat
them.

## Updating and removing Lingua

Lingua looks for a new version when it starts and every six hours. When there is one, an **Update** button appears on the left.
Press it and confirm: Lingua downloads the new version, closes for a moment and opens again. **Check for updates** in **Settings**
looks at once.

**Update automatically** in **Settings** is off until you turn it on. Then Lingua downloads a new version while no source listens,
and installs it the next time you start Lingua. It never closes by itself and never downloads while a source listens. The button
on the left says **Restart to update** when the new version is ready, and installs it at once. If that goes wrong, Lingua opens as
always and does not try the same version by itself again.

If an update stops halfway, run
[Lingua-Setup.exe](https://github.com/maroc-dev/lingua/releases/latest/download/Lingua-Setup.exe) again. That repairs Lingua and
keeps your settings.

Uninstalling removes the language models and keeps your settings. [Privacy](../PRIVACY.md#how-to-delete-it) says how to delete
everything.
