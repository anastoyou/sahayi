# Security

## Protections

- **Approval:** deleting, overwriting, PowerShell, ending processes, power actions,
  reading the clipboard and similar actions always ask. "Every change" mode asks more.
- **Own window:** the input tools refuse to click or type in Sahayi's window, so the
  assistant cannot press its own approval buttons with them.
- **Stop:** Ctrl+Alt+Q or the Stop button abandons the task. An action already in
  progress may still finish.
- **Local server:** it listens on 127.0.0.1 only and needs a random token that changes
  at every start.
- **API keys:** stored in Windows Credential Manager, not in the settings file.
- **Files:** deleting uses the Recycle Bin. Copying and moving never overwrite.

## What leaves this PC

| Data | Goes to |
| --- | --- |
| Messages, tool results, screenshots, saved facts | Your chosen AI service |
| Voice recordings | Your chosen speech service |
| Replies read aloud | Microsoft's online voice service |

Chats and saved facts are stored unencrypted in `%LOCALAPPDATA%\Sahayi\memory.db`.
Chats include tool results, such as the text of files that were read.

## Remaining risks

- Web pages and documents can contain text meant to trick an AI model. The assistant is
  told to ignore such instructions, but this is not a guarantee. Read approval cards.
- The risk of a click is judged from its label. For clicks on a screenshot, the model
  supplies that label, so it can be wrong. Use "Every change" mode for important work.
- An approved PowerShell command has all of your Windows permissions.
- Do not run Sahayi as administrator.