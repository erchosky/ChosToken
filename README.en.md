[Español](README.md) | **English**

# ChosToken

**See all your AI usage in one local dashboard.**

I built ChosToken because I use Codex, Claude, and Gemini for my projects and kept checking each tool to see how much quota I had left. Now I can open one dashboard to check what's left, when it resets, and which projects have used the most tokens. I can also see what that usage would have cost at API rates.

[**Download ChosToken for macOS and Windows**](../../releases/latest)

## Screenshots

**Quota and usage overview**

![ChosToken overview with quotas, the monthly usage chart and today's activity](assets/screenshots/resumen.webp)

**Projects**

![Projects sorted by tokens with their API value and accounts](assets/screenshots/proyectos.webp)

**Accounts**

![Account cards with quota, usage and models](assets/screenshots/cuentas.webp)

**My profile and usage by model**

![My profile showing tokens, cache and API value by model](assets/screenshots/consumo.webp)

**Preferences**

![ChosToken preferences for theme, language, currency, and formats](assets/screenshots/preferencias.webp)

*Version 1.7 with sample data.*

<details>
<summary>See an exported profile card</summary>

<img src="assets/screenshots/perfil-exportado.webp" alt="Profile card exported from ChosToken on Mac" width="460">

</details>

## What you can do

- **Overview.** Check how much quota is left and when each window resets. Once it has enough readings, ChosToken estimates when you could run out or how much you'll have left at reset, and tells you when quota is about to go to waste. You can rename cards and hide the ones you don't need.
- **Usage and projects.** View tokens for the last 7, 30, or 90 days or all time, and select a day to see its projects, models, and sessions. In **Projects**, search and sort your folders by tokens or API value over the period you choose.
- **My profile.** Filter by tool, account, and period. See streaks, active sessions, your most-used tools and MCP servers, compactions, cache usage, and models, depending on what each tool records. Enter your monthly plan cost to compare it with the estimated API value. You can also export your card as a PNG.
- **Accounts.** Link multiple Codex, Claude Code, or Gemini CLI sessions and use names like “Work” and “Personal.” You can open a linked profile from within the dashboard.
- **Preferences.** Choose English or Spanish and a light, dark, or system theme. On Mac and Windows, you can get native alerts when quota is low or recovers after a reset.
- **OBS overlay.** In **Preferences → Overlay for OBS → Configure**, choose tools and metrics and copy the link into a Browser Source in OBS on the same computer. It shows real aggregate quotas, today's token usage and API value, the model in use, and a countdown when you hit the limit, while ChosToken is running. The overlay displays new readings about a second after the app publishes them, without additional provider requests. The local read-only link is restricted to the selected tools and metrics. Keep it private. When upgrading from the old preview, copy it into OBS once again. It survives restarts on the same port; regenerating links revokes all previous ones. Closing the configurator stops its activity.

The EUR and USD figures estimate API value. If pricing is missing, the dashboard marks the total as partial. Electricity and water figures are also estimates, with separate figures for direct cooling and total water use.

## Supported tools

| Tool | What ChosToken tracks |
| --- | --- |
| Codex | Quotas, tokens, models, projects, and multiple accounts. |
| Claude Code | Quotas, tokens, models, projects, and multiple accounts. |
| Gemini CLI | Quotas, tokens, models, and multiple account profiles. |
| Antigravity | Quotas when available and local usage from Google models. |
| Gemini for macOS | Creations identifiable in local logs, including downloaded images, videos, and music. |

ChosToken detects Antigravity and the Gemini Mac app automatically when compatible local records are available.

## Download and installation

This branch contains the source for **1.7**. To install the latest published version, go to [Releases](../../releases/latest). There you’ll find a Windows installer, a macOS ZIP, and a full ZIP with both and the editable code. The desktop apps include Python. When an update is available, ChosToken lets you choose when to download it and select **Restart and install**.

### macOS

1. Move `macOS/ChosToken.app` into your `Applications` folder.
2. Open ChosToken.
3. Click the **CT** icon in the menu bar to check your quotas; **Expand** opens the dashboard.

Supports Apple Silicon and Intel Macs running macOS 12 or later. The app is ad-hoc signed locally and not notarized by Apple, so macOS may ask for confirmation on first launch depending on your security settings.

### Windows

1. Download and run `ChosToken-<version>-Windows-Setup.exe`.
2. Follow the installer: it installs to Program Files (or your chosen folder) and creates Start Menu and optional Desktop shortcuts.
3. Launch ChosToken from the shortcut. Closing the window minimizes it to the system tray; click the tray icon to reopen the dashboard.

Supports 64-bit Windows 10 and 11. Requires .NET Framework 4.8 and Microsoft Edge WebView2 Runtime for the integrated window (the installer checks both). Uninstall anytime via Apps & Features.

**Note:** the installer is not commercially code-signed yet, so Windows SmartScreen may show a warning ("More info" → "Run anyway") and the UAC prompt will list an unknown publisher.

### Run from source

You can run ChosToken directly from source on macOS, Windows, or Linux using Python 3.9+ with **zero external dependencies**.

From the folder containing `ai_usage.py`, run:

```bash
python3 ai_usage.py --no-open
```

On Windows, use `py -3 ai_usage.py --no-open` if needed.

Open only the full temporary URL printed in the terminal. Do not share it—its URL fragment holds the per-instance token required to talk to the local server.

## Adding another account

Open **Accounts → Add account** inside the dashboard, pick the tool you want to connect, and follow the guided steps to sign in using its official CLI.

You need the official tool installed locally. You can give each account a short name—and change it anytime from its card or in **Preferences**—to keep work and personal accounts clearly separated. Unlinking an account hides it from ChosToken without deleting its local folders, logs, or credentials.

## Privacy and where your data lives

ChosToken runs strictly locally on `127.0.0.1`. It reads the usage logs already present on your computer and queries official provider endpoints only to refresh live quotas, plus LiteLLM pricing tables, exchange rates (`open.er-api.com`), and GitHub Releases for update checks.

Provider quota percentages may include usage from other devices, while token, project, and profile stats come exclusively from local logs on this machine.

Sign in through the official tools. If a Claude Code or Codex session has expired and its CLI is closed, ChosToken can renew it in the same place the CLI stores it. The dashboard can show the last available reading while the CLI handles renewal. Full email addresses stay out of the dashboard and its data files.

## About & contributing

The engine lives in `chostoken/` and the dashboard in `web/`, with plain HTML, CSS, and JavaScript. Python 3.9 or newer is all you need to run the project. Run the offline suite with `python3 -B probar_offline.py`.

Found a bug, have an idea, or want to contribute? Open an issue in [Issues](../../issues) or read the contributor guide in [CONTRIBUTING.md](CONTRIBUTING.md).

For detailed documentation on requirements, multi-account setup, privacy internals, and packaging (in Spanish), see [LEEME.md](LEEME.md).
