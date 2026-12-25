# Sahayi (സഹായി)

A Windows assistant you can talk to or type to in English, Malayalam, or a mix of both.
It opens apps, controls windows, manages files, browses the web, changes settings and
carries out tasks with several steps, asking before risky actions.

## Start

You need Windows 10 or 11, Python 3.12, Microsoft Edge and an internet connection.

1. Double-click `start.bat`. The first start installs what the app needs.
2. Open **Settings**, choose an AI service and paste your API key.
   Gemini keys come from <https://aistudio.google.com/>.
3. Press **Save and test connection**, then save.

For services other than Gemini, also enter a model name. The model must support tool
calling, and image input if it should understand screenshots.

Speech recognition uses Gemini or OpenAI, chosen separately in Settings, and needs a
key for that service. Spoken replies use Microsoft's online voices and need no key.

## Use

| To do this | Do this |
| --- | --- |
| Speak | Press the microphone. It stops listening after you pause. |
| Keep talking | Turn on **Hands-free** to listen again after each reply. |
| Stop at once | Press **Stop**, or **Ctrl+Alt+Q** from anywhere. |
| Allow an action | Read the card, then choose **Allow once** or **Don't allow**. |

Things to try:

- Open Notepad and type a short greeting
- എന്റെ കമ്പ്യൂട്ടറിൽ എത്ര സ്ഥലം ബാക്കിയുണ്ട്?
- Volume 30% ആക്കൂ

## Privacy

Messages, recordings, screenshots and the content of files the assistant reads go to
the AI service you choose. On Gemini's free tier, Google may use this data to improve
its products, and human reviewers may read it. Do not use that tier for confidential
work. See [docs/SECURITY.md](docs/SECURITY.md).

## Limits

- Windows does not let a normal app control apps running as administrator, the lock
  screen or permission (UAC) prompts.
- Browser tasks use a separate Edge profile, so you sign in to websites there once.
- There is no wake word. Listening starts with the microphone button or Hands-free.
- AI models make mistakes. Check important results.

## Problems

- **Log:** `%LOCALAPPDATA%\Sahayi\sahayi.log`
- **Microphone:** allow desktop apps in Windows Settings > Privacy > Microphone.
- **Setup failed:** delete the `.venv` folder and run `start.bat` again.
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