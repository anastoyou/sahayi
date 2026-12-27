# Sahayi (സഹായി)

A Windows assistant you can talk to or type to in English, Malayalam, or a mix of both.
It opens apps, controls windows, manages files, browses the web, changes settings and
carries out tasks with several steps. It acts without asking; to get approval cards
first, change **Ask before** in Settings.

## Start

You need Windows 10 or 11, Microsoft Edge and an internet connection. Python is included.

1. Double-click `start.bat`. The first start downloads what the app needs.
2. Type a message. Sahayi uses your personal AI gateway at `http://127.0.0.1:8787`, with
   `GATEWAY_FIXED_API_KEY` from `%USERPROFILE%\ai-gateway\.env`, so there is no key to
   enter. The gateway must be running (`python run.py` in `ai-gateway`).

The gateway model is `opus`; choose `sonnet` or `haiku` in **Settings** for faster
replies.

### Phone

Control the PC from anywhere, on Wi-Fi or mobile data. No account, domain or router setup is
needed.

1. Open Sahayi on the PC. A QR code appears on the first page and under **Connect phone**.
2. In the Sahayi phone app, tap **Scan the QR code**. The phone's camera and browser work too.
3. Use **Chat** to type or speak, and **Screen** to see and tap the PC's screen.

The address is new each time Sahayi starts, so scan again after a restart. Closing the window
keeps Sahayi running behind its icon near the clock; choose **Quit** there to end it. The PC
must be on, awake and unlocked. To build the app, open `mobile` in Android Studio, or run
`gradle assembleRelease` there. The file is `mobile/app/build/outputs/apk/release/app-release.apk`.

### Other PCs

Clone this repository, or download it as a zip, and double-click `start.bat`. There is
nothing to enter: `gateway-link.json` tells Sahayi where to find the gateway.

The other PC looks up the gateway's current address and key in the gateway's Neon
database, so the main PC must be on with the gateway and its tunnel running. Anyone
who has `gateway-link.json` can use the gateway.

**Updates:** the other PCs look for a new version when Sahayi starts and every six hours, and
offer **Update now**. To offer one, raise `__version__` in `sahayi/__init__.py` and run
`.venv\Scripts\python -m sahayi.share` on the main PC. A folder made with Git pulls the new
version from GitHub instead, so push it there too. PCs with a version before 0.2.0 need the
new zip or a `git pull` once.

After changing the gateway's key, run `.venv\Scripts\python -m sahayi.share` on the main
PC. It also creates `Sahayi-for-other-PCs.zip`, for copying without Git.

Voice needs no key either. Speech recognition uses Google's free web speech service, which
is unofficial, so it could be limited or stop working one day; typing always works. Spoken
replies use Microsoft's online voices.

## Use

| To do this | Do this |
| --- | --- |
| Speak | Press the microphone. It stops listening after you pause. |
| Keep the window on top | Press the pin at the top. Press it again to let go. |
| Keep talking | Turn on **Hands-free**. Sahayi becomes a small window above every other app, and listens again after each reply. |
| Move the small window | Drag it. **Double-click** it for the full window. **Mini window** makes it small again. |
| Change the voice | **Settings > Voice**, then **Hear this voice**. |
| Stop at once | Press **Stop**, or **Ctrl+Alt+Q** from anywhere. |
| Allow an action (if asking is on) | Read the card, then choose **Allow once** or **Don't allow**. |

Under each answer Sahayi shows how many AI requests and tokens the task used. "About" means
an estimate, because the AI service did not report the real number. Start a **New chat** for
a new job: a short chat costs less.

- **Waiting:** ask it to wait for a download or another change. The AI is not used until it
  happens.
- **Scheduled tasks:** "Remind me every day at 9 to call the bank". They run only while Sahayi
  is open. One that is over 15 minutes late is reported as missed, not run. See or cancel them
  in **Settings**.
- **Skills:** after a job that worked, say "save this as a skill". Sahayi then reads those
  steps when the same job comes again.

Things to try:

- Open Notepad and type a short greeting
- എന്റെ കമ്പ്യൂട്ടറിൽ എത്ര സ്ഥലം ബാക്കിയുണ്ട്?
- Volume 30% ആക്കൂ

## Privacy

Messages, screenshots and the content of files the assistant reads go through your gateway
to Claude. Voice recordings go to Google's free speech service, and replies read aloud to
Microsoft. See [docs/SECURITY.md](docs/SECURITY.md).

## Limits

- Windows does not let a normal app control apps running as administrator, the lock
  screen or permission (UAC) prompts.
- Browser tasks use a separate Edge profile, so you sign in to websites there once.
- There is no wake word. Listening starts with the microphone button or Hands-free.
- AI models make mistakes. Check important results.

## Problems

- **Log:** `%LOCALAPPDATA%\Sahayi\sahayi.log`
- **Microphone:** allow desktop apps in Windows Settings > Privacy > Microphone.
- **Setup failed:** run `start.bat` again. If that fails too, delete `.venv` and `.tools`.
- **Usage limit reached:** wait, or check the quota with your AI service.

## Development

```
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m tests.try_interface
.venv\Scripts\python -m sahayi --debug
```

The tests briefly open a small window and type into it. The second command opens the
interface with scripted replies, so it needs no API key.

- [Architecture](docs/ARCHITECTURE.md)
- [Writing plugins](docs/PLUGINS.md)
- [Security](docs/SECURITY.md)