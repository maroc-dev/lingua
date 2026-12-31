# Discord speaker names

Lingua can put a name and avatar beside subtitles from the official Discord desktop app. If Lingua cannot identify one
speaker confidently, the subtitle appears without a name.

## Connect

1. Open the official Discord desktop app and sign in.
2. In Lingua, open **Settings** and choose **Connect**.
3. Approve the voice access request in Discord. Discord may ask a second time, see below.
4. Start a source that listens to Discord. Names appear while it runs. Hidden subtitles still count, paused ones do not.

With Lingua's own Discord application this works only for up to 50 people who were invited as App Testers and accepted.
[Discord RPC restrictions](https://docs.discord.com/developers/topics/rpc#restrictions)
Everybody else can use an application of their own. If Discord gives no permission, Lingua says so and opens that part.
The words in brackets are Discord's own error code. `invalid_scope` means that Discord refused the permission Lingua asked
for. It does not say why, and the owner of an application can get it too.

Lingua asks for permission to read voice activity and nothing else. If Discord refuses that on its own, Lingua asks once
more together with Discord's general `rpc` permission, which would also allow controlling the Discord app. Lingua only
uses it to read who is in your voice channel and who speaks.

One press on **Connect** leads to these two questions at most. If anything fails before you are signed in, Lingua says
what to do and waits until you choose **Connect** again. A saved sign-in reconnects by itself, without a question.

## Use your own ID

A Lingua you build yourself has no built-in ID, so it always needs this.

1. Open the [Discord Developer Portal](https://discord.com/developers/applications) with the account you use in Discord and
   choose **New Application**. Keep it under your own name: if a team owns it, you must also be invited in **App Testers**.
2. In **OAuth2**, turn on **Public Client**, add `http://localhost` under **Redirects** and save. Discord wants an
   address there, but nothing is opened: the answer comes through the local connection.
3. Copy the **Application ID** from **General Information**.
4. In Lingua's **Settings**, choose **Use my own ID** if you see it, paste the ID, choose **Connect** and approve in Discord.

Use the Discord account that owns the application, or one on its tester list. Your own ID wins over the built-in one.
**Disconnect** first to change between them. If Discord declines access, check the account, Application ID and Public Client
and redirect settings, then try **Connect** again. [Discord OAuth2](https://docs.discord.com/developers/topics/oauth2)

## What Lingua keeps

- Your own application ID in Lingua's settings, if you typed one.
- An access token and renewal token encrypted for your Windows user in Lingua's data folder. Lingua refreshes them as
  needed. While connected, Lingua reconnects after a restart with a pause between attempts.
- Names and voice activity in memory while the channel is current. Lingua keeps up to 60 seconds of speech history.
  Names also stand beside the subtitles on the History page, which are forgotten after five minutes and never saved.
- Small, checked 64-pixel PNG avatars in the `avatars` folder of Lingua's data folder, named after Discord's avatar hashes.
  Avatars are requested from Discord's CDN when a participant speaks and a hash is available.

**Disconnect** stops the connection and deletes the saved tokens and avatars. If they belong to another application ID than
the one in use, Lingua deletes them when it starts. See also [Privacy](../PRIVACY.md).

## When a name is missing

Discord's voice events and Lingua's audio capture can reach Lingua at slightly different times. Lingua allows 120 ms on
each edge of the audio segment and ignores completed speaking bursts under 200 ms. It leaves out your own speaking
events because your microphone is outside the captured playback. It also leaves out names when a matching name is unknown,
when somebody spoke so close to the edge of a segment that it is uncertain who said it, when people took turns within one
segment, or when the segment crosses a channel or connection boundary. A person who was already speaking when Lingua connected may have
no name until Discord sends their next speaking start.

People who talk at the same time share one subtitle, because Lingua hears the call as one sound. It then names the first
three and how many more there were, such as "Alex + Sam + Mia + 4 more". Some of their words can be missing.

Lingua connects only to `Discord.exe`, `DiscordPTB.exe` or `DiscordCanary.exe`, and only a source that listens to the
connected one gets names. With two of them open, that is the one Discord's local connection offers first, usually the one
opened first. Close the other one if names are missing.

Browser Discord does not provide the desktop IPC connection. Modified clients are unsupported because their local
voice events and authorization behavior cannot be relied on. Start the official desktop app and capture it as a
dedicated Discord source.

## For the maintainer

Discord's Developer Terms do not allow credentials in open source projects, so Lingua's application ID is not in the code.
The build takes it from a repository secret and puts it into the installer.

1. Create the application in the [Discord Developer Portal](https://discord.com/developers/applications).
2. In **OAuth2**, turn on **Public Client**, add `http://localhost` under **Redirects** and save. Lingua never needs the
   client secret.
3. In **General Information**, set the privacy policy link to `https://github.com/maroc-dev/lingua/blob/main/PRIVACY.md`.
4. In **App Testers**, invite everybody who should use this ID. As the owner you need no invitation, unless a team owns the
   application. Discord allows 50 people, and each has to accept. Do not count on more: Discord support told
   [another project](https://github.com/ver-1000000/discord-rpc-mcp/issues/1) that it does not normally give out these
   permissions. Others use their own ID.
5. On GitHub, open the repository's **Settings**, **Secrets and variables**, **Actions**, and save the Application ID as the
   secret `DISCORD_APP_ID`. The next build uses it. Without the secret the installer has no ID, and a wrong value stops the build.
