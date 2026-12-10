# IRA - Intelligent Responsive Assistant

IRA is the Windows device agent for IRA-OS. It captures push-to-talk speech, sends the transcript to the brain service, speaks the reply, and runs only validated actions returned for this device.

## What works

- Push-to-talk with **Ctrl+Shift+Space** in Electron or the **Push to talk** button.
- Local Faster-Whisper transcription.
- Authenticated IRA-OS WebSocket connection with reconnect and HTTP fallback.
- Allowlisted app and URL opening, volume set/mute, screen lock, media play/pause, and running-app listing.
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

`IRA_BRAIN_URL` and `IRA_DEVICE_ID` are optional and shown with their defaults. The token is read only from `IRA_TOKEN`; it is never included in a URL or logged. IRA-OS must be available on the configured URL. If the WebSocket cannot connect, IRA tries `POST /v1/chat` over HTTP. The device-agent HTTP server listens on port 8766 so it can run alongside IRA-OS on port 8765.

Install and start the Electron app in another terminal:

```powershell
cd frontend
npm install
npm run desktop
```

## Safety

Brain responses are untrusted. The device reports the capabilities it can execute, validates each action's argument schema and ranges, ignores actions for other device IDs, and refuses unknown capabilities. Apps must match the local known-apps allowlist. Actions flagged for confirmation require an explicit spoken “yes”; no answer or any other response cancels the action. Audio is not persisted, and transcripts are not written to INFO logs.
