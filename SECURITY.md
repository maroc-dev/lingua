# Security

## Report a problem

[Report it in private](https://github.com/maroc-dev/lingua/security/advisories/new), not in an issue, because issues are public.
Say which version you used, how to repeat it and what somebody could do with it. Leave out your own Discord sign-in.

Lingua is made in free time, so there is no promise how fast an answer or a fix comes, and there is no reward.

## Which version gets fixes

Only the newest [release](https://github.com/maroc-dev/lingua/releases/latest). Each change to the app on `main` becomes one.

## What matters most

- **Updates**: anything that makes Lingua install a file that is not from its own releases, or install one by itself although
  the user did not allow it. Size and SHA-256 are checked after the download and again before a prepared update starts.
- **Downloads**: a model, voice or dictionary that is used although its size or SHA-256 is wrong, or that can write outside its folder.
- **The Discord sign-in**: anything that lets another Windows user, a website or a log get it.
- **Files in the data folder**, `%LOCALAPPDATA%\Lingua`: a file there that makes Lingua run code, or that keeps what
  [Privacy](PRIVACY.md) says is never saved.

A program that already runs as the same Windows user can change Lingua itself, its settings and a prepared update. The checks do
not protect against that.

Windows warns about the installer because it is not signed. That is known.
