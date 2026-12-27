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
- **Updates:** nothing is installed until you choose **Update now**. The package has to match
  the checksum in the Neon database. Only the owner's login of the main PC can write there, so
  protect it: whoever has it could put another program on all PCs.
- **Files:** deleting uses the Recycle Bin. Copying and moving never overwrite.

- **Phone:** a connected phone can do everything the PC's user can, so treat the QR code
  like a password. Each code works once. A phone keeps access until Sahayi closes or you
  choose **Disconnect all phones**. Settings, keys and saved facts are not reachable. The
  traffic passes through Cloudflare, which could technically read it. Turn it off in
  **Settings > Phone**.
- **Hands-free:** the microphone stays on until you pause it or turn Hands-free off. Speech
  it hears, also from other people or a video, is sent to Google and can become a command.
- **Pinned window:** while a task runs, it is left out of screenshots and screen sharing. It
  goes behind the other windows when the assistant has to click under it, until the task ends.
- **Small window:** it is left out of screenshots and screen sharing, and moves away when the
  assistant has to click under it. A question always opens the full window.
- **Scheduled tasks:** they run with the permission mode in Settings, so with full control
  they act while nobody is watching. Late tasks are not run.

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
- A summary of a long chat can leave out details.
- Skills are followed like instructions. Add only skills you have read.
- An approved PowerShell command has all of your Windows permissions.
- Do not run Sahayi as administrator.