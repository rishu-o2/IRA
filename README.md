# IRA - Intelligent Responsive Assistant

IRA is the Windows device agent for IRA-OS. It captures push-to-talk speech, sends the transcript to the brain service, speaks the reply, and runs only validated actions returned for this device.

## What works

- Push-to-talk with **Ctrl+Shift+Space** in Electron or the **Push to talk** button.
- Local Faster-Whisper transcription.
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

Install and start the Electron app in another terminal:

```powershell
cd frontend
npm install
npm run desktop
```

## Safety

Brain responses are untrusted. The device reports the capabilities it can execute, validates each action's argument schema and ranges, ignores actions for other device IDs, and refuses unknown capabilities. Apps must match the local known-apps allowlist. Actions flagged for confirmation require an explicit spoken “yes”; no answer or any other response cancels the action. Actions sent from other devices go through the same checks. Capabilities on the local sensitive list always ask on this laptop, even when the owner already approved them on another device. Audio is not persisted, and transcripts are not written to INFO logs.

The local HTTP server on port 8766 accepts only requests that carry the `X-IRA-Agent-Key` header. On first start the backend writes a random key to `%APPDATA%\IRA\agent.key` (set `IRA_AGENT_KEY_FILE` to move it), and the Electron app reads it from there. Web pages can send requests to `127.0.0.1` but cannot read that file, so they cannot drive the assistant. Requests whose `Host` header isn't `127.0.0.1:8766` or `localhost:8766` are refused, which blocks DNS-rebinding tricks. Only the Electron app and the Vite dev server on port 5173 get CORS access. `GET /health` stays open so the launch scripts can check that the backend is up. Opening the dev UI in an ordinary browser no longer works, because only the Electron app can read the key; use `npm run desktop`.
