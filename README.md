# IRA - Intelligent Responsive Assistant

IRA is the Windows device agent for IRA-OS. It captures push-to-talk speech, sends the transcript to the brain service, speaks the reply, and runs only validated actions returned for this device.

## What works

- Hands-free: say **"IRA"** and then your command, in one breath ("IRA, open Chrome") or after a pause. For 8 seconds after IRA answers you can keep talking without the wake word. Say **"stop"** (or "bas", "ruko", "chup") to cut IRA off, or "IRA" to interrupt it with a new question.
- **Voice ID: only your voice.** Click **Learn my voice** (or say "IRA, learn my voice") and read the three sentences shown on screen. After that IRA ignores every other voice: the TV, a video, a guest and its own speakers. A spoken "yes" to a risky action also has to be your voice. Say "forget my voice" or click **Forget my voice** to turn it off. The voiceprint is a small file in `%APPDATA%\IRA\voiceid`, made by a local model (WeSpeaker ResNet34, downloaded once, 26 MB, checked against a fixed SHA-256), and never leaves the laptop. If the check itself breaks after your voice is learned, IRA ignores voices rather than letting everyone in.
- **Reminders.** "IRA, remind me at 6 to call mum": IRA-OS keeps the reminder and, when it's due, tells the laptop to say it out loud (the `announce` capability) in IRA's voice.
- **Screen reading: "IRA, what's on my screen?"** A screenshot is taken only when you ask on this laptop, shrunk, and read by a vision model running in [Ollama](https://ollama.com) on this laptop (`qwen3-vl:2b-instruct` by default, `IRA_VISION_MODEL` to change it). The screenshot never leaves the laptop: it is not sent to IRA-OS or Gemini, and the brain isn't even told the ability exists, so nothing in an email or web page can make IRA look at your screen. Without a graphics card reading the screen takes about 40 seconds (the model reading the image is the slow part).
- Push-to-talk with **Ctrl+Shift+Space** in Electron or the **Push to talk** button still works, and **Mute mic** turns the always-on listener off.
- A natural Microsoft Edge neural voice (expressive Indian English by default, Hindi for Devanagari text). A short reply is spoken in one go for natural intonation; a long one in pieces, the next prepared while the current one plays. Without internet IRA uses the offline Windows voice.
- Local Faster-Whisper transcription: the wake word and speech never leave the laptop.
- A connection to IRA-OS that stays open, so other devices can control this laptop ("lock my laptop" said to the phone). It reconnects with backoff, and requests fall back to a one-off WebSocket or HTTP call while it is down.
- Allowlisted app and URL opening, volume set/mute, screen lock, media play/pause, and running-app listing. The laptop tells IRA-OS each capability's exact arguments.
- Risky actions on another device that IRA-OS wants approved are asked about here by voice after the reply is spoken.
- Connected, reconnecting, and offline status in the UI.
- Existing face detection and desktop UI.

## Setup

Install backend dependencies, then set the device token in the environment:

```powershell
cd backend
python -m pip install -r requirements.txt
$env:IRA_TOKEN = "your_device_token"
$env:IRA_BRAIN_URL = "ws://127.0.0.1:8765/v1/device"
$env:IRA_DEVICE_ID = "windows-laptop"
python -m ira.server
```

For your own token, pair the laptop on the IRA-OS machine with `python -m ira_os.devices add "Windows laptop" windows-laptop` and use the token it prints. When the brain runs on an always-on server (see IRA-OS `deploy/DEPLOY.md`), set `IRA_BRAIN_URL` to its Tailscale HTTPS address, for example `wss://ira-brain.your-tailnet.ts.net/v1/device`. Then this laptop only runs the device agent. `IRA_BRAIN_URL` may list several brains separated by commas, main first: `ws://old-phone.your-tailnet.ts.net:8765/v1/device,ws://127.0.0.1:8765/v1/device`. The laptop uses the next one when the main brain is unreachable and moves back within about 5 minutes of it returning (see IRA-OS `deploy/STANDBY.md`). `IRA_BRAIN_URL` and `IRA_DEVICE_ID` are optional and shown with their defaults. `IRA_DEVICE_NAME` (default `Windows laptop`) is the name other devices and the assistant use for this laptop. Set `IRA_PERSISTENT_LINK=0` to stop the laptop from staying connected; it then cannot be controlled from other devices. The token is read only from `IRA_TOKEN`; it is never included in a URL or logged. IRA-OS must be available on the configured URL. If the WebSocket cannot connect, IRA tries `POST /v1/chat` over HTTP. The device-agent HTTP server listens on `127.0.0.1:8766`, so it can run alongside IRA-OS on port 8765 and cannot be reached from other machines. Other devices reach this laptop through IRA-OS instead.

The Electron app starts the backend with the repo's `.venv` when it exists (set `IRA_PYTHON` to use another Python), so install the requirements there: `.venv\Scripts\python.exe -m pip install -r backend\requirements.txt`. The first start downloads the two speech models (about 200 MB).

### Voice settings

| Variable | Default | Purpose |
| --- | --- | --- |
| `IRA_WAKE_WORD` | `1` | `0` turns the always-on listener off; push-to-talk still works |
| `IRA_WAKE_WORDS` | | Extra spellings of "IRA" separated by `\|`, if it misses you (for example `ada\|aira`) |
| `IRA_VOICE_DEBUG` | `0` | `1` logs what the wake check heard, for tuning `IRA_WAKE_WORDS`; otherwise only word counts are logged |
| `IRA_STT_MODEL` | `base.en` | Whisper model for commands; `small.en` is more accurate and about 4x slower |
| `IRA_WAKE_MODEL` | `tiny.en` | Whisper model for the wake check |
| `IRA_MIC` | default mic | Part of the microphone's name (`SD_DEVICE_INDEX` also works) |
| `IRA_FOLLOW_UP_SECONDS` | `8` | How long you can keep talking without "IRA" after a reply |
| `IRA_PAUSE_SECONDS` | `1.1` | Silence that ends a command |
| `IRA_VOICE` | `en-IN-NeerjaExpressiveNeural` | Edge voice (`edge-tts --list-voices` shows them all) |
| `IRA_HINDI_VOICE` | `hi-IN-SwaraNeural` | Voice for text in Devanagari |
| `IRA_VOICE_RATE` / `IRA_VOICE_PITCH` | `+0%` / `+0Hz` | Speed and pitch of the voice |
| `IRA_VOICE_ID_THRESHOLD` | `0.3` | How close a voice must be to yours (your voice usually scores 0.35-0.55, others about 0.1); the log shows each `Voice ID score` |
| `IRA_VOICEID_DIR` | `%APPDATA%\IRA\voiceid` | Where the voiceprint and the model are kept |
| `IRA_PRIVATE_VOICE` | `0` | `1` always uses the offline Windows voice, so reply text is never sent to Microsoft |

The Edge voice sends the text of each reply to Microsoft's speech service to turn it into audio; nothing you say is sent. The wake word is checked by a small local Whisper model, so it works best said clearly at the start ("IRA, ..." or "Hey IRA, ..."). The log shows a `Wake check` line for every burst of sound.

Install and start the Electron app in another terminal:

```powershell
cd frontend
npm install
npm run desktop
```

## Safety

Brain responses are untrusted. The device reports the capabilities it can execute, validates each action's argument schema and ranges, ignores actions for other device IDs, and refuses unknown capabilities. Apps must match the local known-apps allowlist. Actions flagged for confirmation require an explicit spoken “yes”; no answer or any other response cancels the action. Actions sent from other devices go through the same checks. Capabilities on the local sensitive list always ask on this laptop, even when the owner already approved them on another device. Audio is not persisted, and transcripts are not written to INFO logs.

The local HTTP server on port 8766 accepts only requests that carry the `X-IRA-Agent-Key` header. On first start the backend writes a random key to `%APPDATA%\IRA\agent.key` (set `IRA_AGENT_KEY_FILE` to move it), and the Electron app reads it from there. Web pages can send requests to `127.0.0.1` but cannot read that file, so they cannot drive the assistant. Requests whose `Host` header isn't `127.0.0.1:8766` or `localhost:8766` are refused, which blocks DNS-rebinding tricks. Only the Electron app and the Vite dev server on port 5173 get CORS access. `GET /health` stays open so the launch scripts can check that the backend is up. Opening the dev UI in an ordinary browser no longer works, because only the Electron app can read the key; use `npm run desktop`.

## Credits

The always-on listener (`backend/ira/ears.py`) and the sentence-by-sentence voice (`backend/ira/mouth.py`) are adapted from [OpenUltron](https://github.com/codeWithNitish01/OpenUltron) by codeWithNitish01, used under the Apache License 2.0. Voice ID (`backend/ira/voice_id.py`) is adapted from the same project and uses the [WeSpeaker](https://github.com/wenet-e2e/wespeaker) ResNet34 speaker model trained on VoxCeleb ([model](https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM), CC BY 4.0).
