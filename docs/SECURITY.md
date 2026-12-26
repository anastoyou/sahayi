# Security

## Protections

- **Approval:** off by default ("Never: full control"), so every action, including
  deleting, PowerShell and power actions, runs at once. "Risky actions" asks before
  those, and "Every change" asks more.
- **Own window:** the input tools refuse to click or type in Sahayi's window, so the
  assistant cannot press its own approval buttons with them.
- **Stop:** Ctrl+Alt+Q or the Stop button abandons the task. An action already in
  progress may still finish.
- **Local server:** it listens on 127.0.0.1 only and needs a random token that changes
  at every start.
- **API keys:** stored in Windows Credential Manager, not in the settings file.
  The AI gateway key is read from `%USERPROFILE%\ai-gateway\.env`.
- **Other PCs:** `python -m sahayi.share` stores that key, readable, in the gateway's Neon
  database. `gateway-link.json` holds a login that can only read the gateway's address
  and key. The file is in the repository, so everyone who can see the
  repository can use the gateway. To cut everyone off, change
  `GATEWAY_FIXED_API_KEY`, delete `gateway-link.json` and run the command again.
- **Files:** deleting uses the Recycle Bin. Copying and moving never overwrite.

## What leaves this PC

| Data | Goes to |
| --- | --- |
| Messages, tool results, screenshots, saved facts | Your chosen AI service |
| Voice recordings | Google's free web speech service, without an account |
| Replies read aloud | Microsoft's online voice service |

Chats and saved facts are stored unencrypted in `%LOCALAPPDATA%\Sahayi\memory.db`.
Chats include tool results, such as the text of files that were read.

## Remaining risks

- Web pages and documents can contain text meant to trick an AI model. The assistant is
  told to ignore such instructions, but this is not a guarantee. With full control
  nothing stops an action it was tricked into, except Ctrl+Alt+Q.
- The risk of a click is judged from its label. For clicks on a screenshot, the model
  supplies that label, so it can be wrong. Use "Every change" mode for important work.
- An approved PowerShell command has all of your Windows permissions.
- Do not run Sahayi as administrator.