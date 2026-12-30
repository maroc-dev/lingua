# Discord speaker names

Lingua can put a name and avatar beside subtitles from the official Discord desktop app. Turn on speaker names for the
Discord source and connect Discord in Lingua Settings. If Lingua cannot identify one speaker confidently, the subtitle
appears without a name.

## Set up

Until Discord approves Lingua, use a free Discord application that you own. Discord limits unapproved RPC apps to
development users, with up to 50 permitted testers. Use your application with the Discord account that owns it, or an
account on its tester list. [Discord RPC restrictions](https://docs.discord.com/developers/topics/rpc#restrictions)

1. Open the [Discord Developer Portal](https://discord.com/developers/applications) and choose **New Application**.
2. In **OAuth2**, turn on **Public Client** and save. This lets Lingua renew authorization on your PC.
3. Copy the **Application ID** from **General Information**. Open the official Discord desktop app and sign in.
4. In Lingua, paste the ID in **Settings**, choose **Connect**, then approve the voice access request in Discord.

If Discord declines access, check the account, Application ID and Public Client setting, then try **Connect** again.
Discord controls which apps and accounts can use local voice RPC.
[Discord OAuth2](https://docs.discord.com/developers/topics/oauth2)

## What Lingua keeps

- Your application ID in Lingua settings.
- An access token and renewal token encrypted for your Windows user in Lingua's data folder. Lingua refreshes them as
  needed. **Disconnect** removes the saved tokens and stops the connection. While enabled, Lingua reconnects after a
  restart with a pause between attempts.
- Names and voice activity in memory while the channel is current. Lingua keeps up to 60 seconds of speech history.
- Small, checked 64-pixel PNG avatars in the Lingua data folder's `avatars` cache. The cache uses Discord avatar hashes.
  Avatars are requested from Discord's CDN when a participant speaks and a hash is available.

## When a name is missing

Discord's voice events and Lingua's audio capture can reach Lingua at slightly different times. Lingua allows 120 ms on
each edge of the audio segment and ignores completed speaking bursts under 200 ms. It leaves out your own speaking
events because your microphone is outside the captured playback. It also leaves out names when more than one speaker
matches, a matching name is unknown, or the segment crosses a channel or connection boundary. A person who was already
speaking when Lingua connected may have no name until Discord sends their next speaking start.

Browser Discord does not provide the desktop IPC connection. Modified clients are unsupported because their local
voice events and authorization behavior cannot be relied on. Start the official desktop app and capture it as a
dedicated Discord source.
