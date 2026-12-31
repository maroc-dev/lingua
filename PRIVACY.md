# Privacy

Lingua works on your PC. There is no Lingua server, no Lingua account and no tracking, so nobody but you gets what it keeps.

## What Lingua keeps on your PC

These files are in `%LOCALAPPDATA%\Lingua`. Only the Discord sign-in is encrypted.

- **Settings**: your sources with their app paths, languages, looks, layouts, and your own Discord application ID if you typed one.
- **Discord sign-in**: encrypted for your Windows user.
- **Discord pictures**: small profile pictures of people who spoke.
- **Icons** of your apps and of video websites, downloaded models and dictionaries.
- **Updates**: the setup file of a new version until it is installed, with its version, size and SHA-256.
- **Logs** for finding errors. They can name your apps, but hold no subtitles.

Your microphone is recorded only while a source with **My microphone** runs, not while it is paused or stopped. That sound is never
saved and never leaves your PC.

Sound is turned into text on your PC, also when each sentence is heard again. Neither is saved. Subtitles stay in memory for
five minutes, with the names of Discord speakers, so you can look back at them. **Clear** on the History page forgets them all
at once, also those in the boxes and in an open sentence window. Without **Clear**, a sentence that you opened there can stay
longer: until you close that window, or until five minutes after your last click in it. Then it closes by itself.
Text that you copy goes to the Windows clipboard, which Lingua does not clear. If an earlier version saved a history file,
Lingua deletes it when it starts.

Lingua reads browser window titles to recognize a video website, and does not save them.

## What goes over the internet

- **Hugging Face and GitHub**, when you download a model, a voice or a dictionary.
- **GitHub**, when Lingua starts, every six hours while it runs and when you press **Check for updates**, to look for a new
  version. Also to download it, when you press **Update** or allowed automatic updates. Nothing about you is sent.
- **A video website** such as YouTube, for its icon, when a source plays it and the icon is not on your PC yet.
- **Discord**, only if you connect it: the application ID and sign-in codes, and requests for the pictures of people who speak
  while Lingua listens to Discord.

Each of them sees your IP address, as with every connection. Your sound and subtitles are never sent.

## What Lingua reads from Discord

Only if you connect it, and only to show who is speaking. Connecting reads your user ID. While one of your sources listens to
Discord with speaker names on, Lingua also reads the voice channel you are in, who is in it with their names and pictures, and
when they speak. Lingua asks for no messages. Names stay in memory and are never saved.

## How to delete it

- **Subtitles**: they go by themselves after five minutes. **Clear** on the History page forgets them all at once.
- **Discord sign-in and pictures**: **Disconnect** in Settings. To take back the permission too, open **User Settings**,
  **Authorized Apps** in Discord and remove Lingua, or your own application if you connected with its ID.
- **Models and dictionaries**: **Remove** on the Languages, Pronunciation and Dictionaries pages. Uninstalling removes them all.
- **Everything else**: quit Lingua and delete the folder `%LOCALAPPDATA%\Lingua`.

Questions: [open an issue on GitHub](https://github.com/maroc-dev/lingua/issues). Issues are public.
