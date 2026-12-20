[Español](README.md) | **English**

# ChosToken

**Track all your AI usage, quotas, and token spend in one local place.**

ChosToken was built out of a simple daily need: using multiple AI coding tools across projects and wanting a single place to see remaining quotas, token consumption, reset windows, and which projects use the most tokens—plus a realistic estimate of what that usage would cost at raw API rates.

[**Download the latest ChosToken 1.4 release for macOS and Windows**](../../releases/latest)

The current source tree includes local improvements that are not yet in that published download. The notes below describe this revision.

## Screenshots

**Overview and live usage limits**

![Overview dashboard showing live usage limits across AI tools](assets/screenshots/resumen.webp)

**Token breakdown by model and tool**

![Breakdown of token usage and estimated API value by model and tool](assets/screenshots/consumo.webp)

*Real screenshots with account names anonymized. Monetary values represent estimated API value, not subscription charges.*

## What you can do with ChosToken

- **Monitor live quotas:** check remaining quota percentages, estimated burn rate, and reset times for each tool and window.
- **Proactive quota alerts:** get native macOS and Windows notifications when a quota drops below your chosen threshold or recovers after a reset.
- **Built-in Preferences:** switch between **Light**, **Dark**, or **System** theme, choose **English**, **Español**, or automatic language detection, configure notification thresholds, and rename accounts right from the dashboard—no manual JSON editing required.
- **Track token usage:** inspect consumption over the last 7, 30, or 90 days (or your full history) across tools, models, and projects.
- **Estimate API value:** see what your tokens would cost at API pricing in either EUR (`€`) or USD (`$`).
- **Manage multiple accounts:** keep multiple Codex, Claude Code, and Gemini CLI accounts side by side with custom display names while never exposing email addresses.
- **Compare projects:** spot which repositories consume the most tokens and represent the highest API value.
- **Shareable usage profile:** view your streaks, longest active session, tool/MCP activity, model efficiency, and environmental footprint—filterable by tool, account, and period—and export your profile card as a PNG image.
- **Estimate electricity and water footprint:** view orientative energy (Wh / kWh) and water (mL / L) estimates, distinguishing direct data-center cooling from total water use.

API values are estimates, not extra charges on your subscription. Whenever pricing data is missing for a model, totals are clearly marked as partial or unpriced.

## Supported tools

| Tool | What you can track |
| --- | --- |
| Codex | Quotas, tokens, models, projects, and multiple accounts. |
| Claude Code | Quotas, tokens, models, projects, and multiple accounts. |
| Gemini CLI | Quotas, usage, and profiles across multiple accounts. |
| Antigravity | Local usage data, Google models, and identifiable creations on your machine. |
| Gemini for macOS | Identifiable creations such as downloaded images, videos, and music. |

Antigravity and the Gemini macOS app are detected automatically whenever compatible local logs exist. Available metrics depend on what each tool records locally.

## Download and installation

Download [the latest release](../../releases/latest): `ChosToken-<version>-Windows-Setup.exe` for Windows, `ChosToken-<version>-macOS.zip` for macOS, or the full bundle ZIP containing both apps and the source code. The desktop apps check for updates automatically and can update themselves in place. Python is bundled inside the desktop packages—no separate installation needed.

### macOS

1. Move `macOS/ChosToken.app` into your `Applications` folder.
2. Open ChosToken.
3. Click the **CT** icon in the menu bar to open the dashboard.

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

You need the official tool installed locally. You can give each profile a short alias—and rename any account anytime in **Preferences**—to keep work and personal accounts clearly separated. Unlinking an account hides it from ChosToken without deleting its local folders, logs, or credentials.

## Privacy and where your data lives

ChosToken runs strictly locally on `127.0.0.1`. It reads the usage logs already present on your computer and queries official provider endpoints only to refresh live quotas, plus LiteLLM pricing tables, exchange rates (`open.er-api.com`), and GitHub Releases for update checks.

Provider quota percentages may include usage from other devices, while token, project, and profile stats come exclusively from local logs on this machine.

Authentication is handled by the official tools. ChosToken never stores provider credentials in its own state, never sends telemetry, and never displays or writes email addresses to disk or the UI.

## About & contributing

ChosToken started from a practical daily need while working across multiple AI tools, and continues to grow around the same principles: local-first, privacy-strict, lightweight, and zero external runtime dependencies.

Found a bug, have an idea, or want to contribute? Open an issue in [Issues](../../issues) or read the contributor guide in [CONTRIBUTING.md](CONTRIBUTING.md).

For detailed documentation on requirements, multi-account setup, privacy internals, and packaging (in Spanish), see [LEEME.md](LEEME.md).
