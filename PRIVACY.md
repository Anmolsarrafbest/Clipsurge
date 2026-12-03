# Privacy Policy

**Clipsurge** · made by unlimitedera · contact: [unlimitederaa@proton.me](mailto:unlimitederaa@proton.me)

Last updated: December 3, 2026

Clipsurge is a desktop app. It runs on your own computer and opens in your web browser at a local address
(127.0.0.1). There is no Clipsurge account and no Clipsurge server that receives your videos or your data.
unlimitedera does not collect, see, store or sell anything you do in the app.

## What stays on your computer

Everything Clipsurge makes or keeps is saved as files in the Clipsurge folder on your computer:

- the videos you add, their sound, transcripts and the clips you make
- your projects, settings and the choices the app learns from (which clips you liked or deleted)
- the sign-ins for YouTube and TikTok, if you connect them
- keys you type in for optional services (an AI provider, Pexels, a web search service)

These files are not encrypted by Clipsurge. Anyone who can open your computer's files can read them, so treat the
`secrets` folder and `data/settings.json` like passwords. [Where your data and secrets live](docs/USAGE.md#23-where-your-data-and-secrets-live)
lists every file.

## YouTube (Google) data

If you connect a YouTube channel, Clipsurge signs in with Google and asks for two permissions:

| Permission | What Clipsurge does with it |
|---|---|
| `youtube.upload` | Uploads the clips you choose to upload, with the title, description, tags and privacy you set, at the time you set |
| `youtube.readonly` | Reads your channel's name and totals, and the view, like and comment counts of the videos it uploaded for you, to show your results and to learn which clips do well. It does not read the text of comments through your account |

Clipsurge uses this data only inside the app on your computer, only to give you those features. It does not send
your Google data to unlimitedera or to anyone else, does not use it for advertising, does not sell it, and does
not use it to train AI models. People do not read it; only the app on your computer does.

**Clipsurge's use and transfer of information received from Google APIs to any other app will adhere to the
[Google API Services User Data Policy](https://developers.google.com/terms/api-services-user-data-policy),
including the Limited Use requirements.**

YouTube's own terms also apply: [YouTube Terms of Service](https://www.youtube.com/t/terms) and the
[Google Privacy Policy](https://policies.google.com/privacy).

## TikTok data

If you connect TikTok, Clipsurge asks for `user.info.basic` (your display name and picture, to show which account
is connected) and `video.publish` (to post the clips you choose, with the caption and settings you pick before
each post). The sign-in stays on your computer and is used only for that. See the
[TikTok Privacy Policy](https://www.tiktok.com/legal/privacy-policy).

## When something leaves your computer

Only in these cases, and only to the service named:

| When | Sent to | What is sent |
|---|---|---|
| You add a video link | The video's site (for example YouTube, Twitch, Kick) | Requests for the video, its sound, chat replay and public comments, the same as a browser |
| You upload or post a clip | YouTube or TikTok | The clip and the text you wrote for it |
| You use a cloud AI provider you set up (instead of a local model) | That provider (for example OpenAI or Anthropic) | Transcript text of the moments being rated or edited, and your chat messages to SurgeAI |
| You turn on narration | Microsoft's online voice service | The narration text |
| You use stock video (B-roll) or web search | Pexels, Brave, Bing or Google News | The search words |
| The update check runs, or a model is downloaded the first time | GitHub, Hugging Face, Google storage | A request for the newest version or the model file |
| You turn on the community model and choose to share | The community server address you entered | Anonymous numbers only (clip scores, a liked or disliked flag, language, video type and a random ID). You can preview exactly what would be sent first. No video, sound, text, titles, links or names are sent |

Each of those services handles what it receives under its own privacy policy.

## Keeping and deleting your data

- Delete a video or a project in the app to remove its files. Delete the Clipsurge folder to remove everything.
- **Disconnect** YouTube or TikTok in Settings: Clipsurge asks Google or TikTok to cancel its access and deletes the
  sign-in from your computer. You can also remove access yourself at any time at
  [Google Account permissions](https://myaccount.google.com/permissions) or in TikTok's app settings.
- Clipsurge keeps uploaded-video statistics on your computer until you delete them or disconnect. Nothing is kept
  anywhere else, so there is nothing for unlimitedera to delete on your behalf.

## Children

Clipsurge is not made for children under 13 and does not knowingly handle their data.

## Changes

If this policy changes, the new version is published here with a new date. The current version is always the one
in this repository.

## Contact

Questions about this policy or your data: **[unlimitederaa@proton.me](mailto:unlimitederaa@proton.me)**
