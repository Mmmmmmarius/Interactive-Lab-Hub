# Harangue

A bilingual, local-first voice notebook for a Raspberry Pi 5, a USB microphone and a 240 × 135 Adafruit Mini PiTFT. During the day, SenseVoice turns speech into text. Overnight, a reader proposes important items and an auditor checks each one against its cited lines. A private dashboard shows up to three priorities with links to the original words.

## Try it without a Pi

Start in the `Final Project` folder with Python 3.11 or newer. Use a fresh environment. On macOS or Linux, run the following commands.

```sh
cd harangue-next
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python demo.py
```

For Windows PowerShell, use the virtual environment's interpreter directly.

```powershell
Set-Location harangue-next
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe demo.py
```

Open [the local sample](http://127.0.0.1:7816/). Select a summary, expand a source, undo an automatic save, keep a different note and check the saved count. The Live tab plays illustrative text. The microphone stays disabled. Stop with Ctrl+C. Everything lives in a temporary directory. After installing dependencies, the default example runs offline using fixed model responses. For later commands in PowerShell, replace `python` with `.\.venv\Scripts\python.exe`.

For real local inference over the same fictional text, start a local Ollama instance with `qwen3.5:4b` already installed. Stop the fixture server before reusing its port.

```sh
python demo.py --local-model qwen3.5:4b
python validate_local.py
```

The evaluator compares cited times and categories, checks the explicit reminder time, flags missing and extra items, and checks memory writes. Both sets are development examples. Performance on new speech, accents and long days remains an empirical question.

## First use on the Pi

Copy this software directory to a fresh `~/harangue-next` on the Pi. The example user services expect that path. Never start two listeners or two display drivers on the same hardware. Preserve any existing installation and use a separate store. Nothing in this package enables services or changes device settings automatically.

1. On 64-bit Raspberry Pi OS, use an account with access to the microphone, GPIO and SPI. Check that SPI is enabled, PortAudio is installed and fonts cover the scripts you use. The preview uses DejaVu plus Noto CJK on Linux when available.
2. Extract the [SenseVoice Small int8 archive](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2) and put one `model*.onnx` file and its `tokens.txt` directly under `models/sensevoice/`. Save [Silero VAD](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx) as `models/silero_vad.onnx`. Both are separate [sherpa-onnx release assets](https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models). You may pass existing paths with `--sensevoice` and `--vad`. Choose the Pi's actual IANA time zone. The clock must match the recording zone. The example uses New York time.
3. Install into an isolated environment. If you want a memory destination, read the next section and add the desired options to the **same** initialization command. The initializer refuses to replace an existing configuration.

```sh
cd ~/harangue-next
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-pi.txt
python -m sounddevice
python pi/setup_pi.py --init --timezone America/New_York
python pi/setup_pi.py
python demo.py --check
```

Check the default input shown by `python -m sounddevice`. The listener tries the system default first and falls back to a device matching `input_device` if that fails. Select the intended USB microphone as the default before starting. The standard setup requires SenseVoice. The older Whisper path needs a separate installation of `faster-whisper` and its model.

The setup check reads configuration and dependencies. It leaves the microphone closed. The default demo checks the application with fixed responses. For an optional inference test with Ollama running and the model installed, use `python demo.py --local-model qwen3.5:4b --check`. Neither check measures sustained thermal performance. A larger host can serve the local model through an owner-controlled SSH tunnel to its loopback port. The configured Ollama URL itself must be a loopback HTTP endpoint. A tunnel sends the selected text to that host.

### Memory and harness selection

Default settings keep decisions local. A harness is an optional consumer of its own private directory. To set one up, create a separate, existing directory outside any shared repository. Edit your own small list of preapproved project phrases, following `rules.example.json`. Without `--rules`, only explicit Keep actions are exported. An example first initialization is below.

```sh
mkdir -m 700 ~/voice-memory
python pi/setup_pi.py --init --timezone America/New_York \
  --harness codex --memory-directory "$HOME/voice-memory" --rules "$HOME/my-approved-rules.json"
```

Choose `codex`, `claude-code` or `generic`. The name selects a private namespace. The writer maintains one atomic `harangue/YYYY-MM-DD.json` snapshot per day. Each entry carries a stable ID, time, kind, reviewed text, basis and evidence verdict. Manual Keep can include the full text of a candidate. Quotes, raw model responses, audio and unrelated context are excluded from the memory projection. The Pi keeps cited text locally in the daily digest.

Automatic updates require a real mark in the separate mark log near the utterance, one supported observation, an exact permitted phrase naming a project, and no extra records. The written words come from the rule. An optional `{count}` captures only 1 to 999 in ASCII digits. A mark alone cannot identify the speaker. Never approve broad, sensitive or instruction-like phrases. Other facts, hearsay, ideas, reminder candidates and tasks stay in the review queue. The software schedules no reminders and performs no transactions.

Drop and Undo retract the projected entry. A subsequent tick retries a pending delivery without re-reading the model. An unavailable mount, a changed binding or an unrelated destination file cannot produce a confirmed save. Keep the destination exclusively for Harangue. To switch destinations, withdraw previous exports while the original directory is available and start a new store or a later `from_day`. Existing days are pinned to their original destination. Copies already taken by other tools need separate handling.

Read the latest notes from a client with access to the directory, or run this on the Pi.

```sh
python pi/bridge.py --directory "$HOME/voice-memory" --harness codex --query Birch
python -m pip install -r requirements-memory.txt
python memory_server.py --directory "$HOME/voice-memory" --harness codex
```

The last command speaks MCP over stdio. Configure the selected harness to launch that command with absolute paths. If the files live only on the Pi, a client may launch `ssh -T your-pi /home/pi/harangue-next/.venv/bin/python /home/pi/harangue-next/memory_server.py --directory /home/pi/voice-memory --harness codex` with an authorized SSH profile and the correct home path. The only MCP tool is `recall_highlights(query, limit)`. It reads the current projection at request time. Treat returned text as data. The adapter never edits built-in assistant histories, global rules or shared workspaces. A harness must be connected and choose to read the tool to use these notes.

### Private operation

After the checks pass, the following optional commands install the templates in the user's own service manager. Inspect the destination first. Use a single dedicated Pi account with a running user manager. Do not replace existing units. Service availability across logouts and cold boots depends on local user-manager configuration.

```sh
cd ~/harangue-next
mkdir -p ~/.config/systemd/user
cp -n systemd/harangue-* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now harangue-listener.service harangue-screen.service harangue-web.service
```

Use [the dashboard](http://127.0.0.1:8090/) on the Pi, or forward it from a trusted computer with `ssh -N -L 8090:127.0.0.1:8090 your-pi` and open the same link on that computer. No public web login is provided. Keep the server bound to loopback. Anyone with access to that endpoint can read transcripts and control the device.

- First boot is muted. Tap A to switch the microphone. A+B requests mute. Tap B while listening to mark an important moment. Hold A for last-night status. Hold B from the main page to sleep or wake. A dark panel uses the first press to wake its display. The microphone status reflects the listener heartbeat. Unknown means capture cannot be confirmed.
- From the web Live page, Start and Mute wait for the listener to confirm the change. Text appears after speech detection and local decoding, one utterance at a time. The live page excludes speech that began before it opened. Clear screen affects that view only.
- The default display hides private text. Set `screen_review` to true for on-device review. Hold A for status, then tap B for review. A keeps and B drops. Hold B to page through long notes. Hold A to exit the review.
- Auto-sleep can follow a quiet period at night. If auto-sleep starts from listening, the configured morning wake time can resume capture. A manual mute cancels the wake. Recording consent and device access are the owner's responsibility. The store is private text on disk, with no application-level encryption. No raw microphone audio is retained. Muting discards pending audio. Power loss can interrupt uncommitted speech.
- Archive includes a recent-transcript forget action. The affected digest is invalidated. Delivery is retried if withdrawal cannot finish. Remote processing already performed, independent exports, consumer caches and legacy decisions are outside that operation.

### Night job

Without a date, `pi/night.py` checks the configured schedule and processes only sealed days from `night.from_day`. Initialization sets the start to the current local day. Default eligibility begins the following morning at 00:30 local time. A still-open day waits for sleep or the 04:00 rollover. The timer checks every 15 minutes after completion and on startup. Late boots catch up without reclassifying unchanged input. Do not enable it until you have approved the selected provider, starting day and memory rules.

**A manual `--day` overrides both the schedule and the starting date.** Use it only for a closed day you have approved. If you enabled a remote provider, even an earlier day can be sent to that provider. The second command below separately enables the recurring timer.

```sh
python pi/night.py --config config.json --day YYYY-MM-DD
systemctl --user enable --now harangue-night.timer
systemctl --user list-timers harangue-night.timer
```

Replace the date with one approved closed day. A manual date overrides the schedule. A timer can be paused with `systemctl --user disable --now harangue-night.timer`. A running job continues unless stopped separately. For a complete pause, mute and verify the microphone first, then stop the relevant services.

- **Local** uses Ollama. Model availability and Pi memory limits determine feasibility. The runner rejects cloud-tagged models and non-loopback URLs. No automatic remote fallback occurs.
- **OpenAI** requires `provider` set to `openai`, a compatible model ID, `allow_remote` set to true and `OPENAI_API_KEY` in the job's environment. For the timer, use a private `~/.config/harangue/night.env` readable only by the owner. Never put secrets in this repository. The request uses text with a strict schema, tools disabled by omission and `store=false`. Provider terms still apply. Missing credentials stop processing.
- **Codex CLI** is optional. Select `codex` and allow remote processing explicitly. It requires an available, authenticated client. The CLI chooses its own model. The processor and the receiving harness are independent.
- **Context** stays empty unless `night.workspace_sources` points to a private allowlist supported by `pc/workspace_context.py` or `night.calendar` names a directory of dated JSON event arrays. Each event has `id`, `text`, `t0` and `t1` with numeric offsets. Remote processing transmits the day's eligible text and selected context. Never add a whole workspace. The schedule alone cannot establish attendance or speaker identity.
- **Failure** leaves an error or pending status. The next tick retries. The final projection is idempotent, but a crash or interrupted remote request can lead to a repeated API call. Only the Pi entry point above implements this schedule and guarded projection. The older PC scripts are compatibility tools with separate settings.

## Verification

From `harangue-next`, run the default checks after installing the base dependencies. To include the optional MCP test, also install `requirements-memory.txt`.

```sh
python -B -m unittest discover -s tests -q
python -B pi/screen.py --preview /tmp/harangue-panels
```

For optional local inference checks, start Ollama with `qwen3.5:4b` installed. The first two commands use POSIX shell syntax.

```sh
HARANGUE_TEST_OLLAMA=1 python -B tests/test_whole_providers.py
HARANGUE_TEST_OLLAMA=1 python -B tests/test_long_day.py
python -B validate_local.py
python -B ../testing/replay_travel.py
```

The optional MCP test uses a real SDK client and server in a temporary sandbox. HTTP provider tests use mocks. The hardware acceptance check requires the actual Pi, display, microphone and a short consented bilingual sample. Verify mute, offline persistence, reboot recovery, a single sealed day, the target folder, undo and retrieval in the chosen client before production use.
