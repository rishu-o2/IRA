import React, { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { AiCore, type CoreState, type Levels } from "./AiCore";
import "./styles.css";
 
type FaceDetectorConstructor = new (options?: { fastMode?: boolean; maxDetectedFaces?: number }) => FaceDetector;
 
type FaceDetector = {
  detect: (source: CanvasImageSource) => Promise<unknown[]>;
};
 
type SpeechRecognitionConstructor = new () => SpeechRecognition;
 
type SpeechRecognition = EventTarget & {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  maxAlternatives: number;
  onend: (() => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onresult: ((event: SpeechRecognitionEvent) => void) | null;
  onstart: (() => void) | null;
  start: () => void;
  stop: () => void;
};
 
type SpeechRecognitionEvent = {
  resultIndex: number;
  results: {
    length: number;
    [index: number]: {
      isFinal: boolean;
      [index: number]: {
        transcript: string;
      };
    };
  };
};
 
type BackendFaceResult = {
  ok?: boolean;
  recognized?: boolean;
  faces?: number;
  message?: string;
  error?: string;
};
 
type DesktopSpeechEvent = {
  type: "status" | "transcript" | "error";
  status?: string;
  text?: string;
  confidence?: number;
  error?: string;
};
 
declare global {
  interface Window {
    FaceDetector?: FaceDetectorConstructor;
    iraDesktop?: {
      platform: string;
      nativeSpeechSupported: () => Promise<boolean>;
      onSpeechEvent: (callback: (event: DesktopSpeechEvent) => void) => () => void;
      onPushToTalk: (callback: () => void) => () => void;
      showWindow: () => Promise<void>;
      agentKey?: () => string;
    };
    SpeechRecognition?: SpeechRecognitionConstructor;
    webkitAudioContext?: typeof AudioContext;
    webkitSpeechRecognition?: SpeechRecognitionConstructor;
  }
}
 
const femaleVoiceNames = [
  "zira",
  "susan",
  "hazel",
  "samantha",
  "victoria",
  "karen",
  "moira",
  "tessa",
  "veena",
  "female",
  "woman",
  "google us english"
];
 
function pickFemaleVoice(voices: SpeechSynthesisVoice[]) {
  return (
    voices.find((voice) => femaleVoiceNames.some((name) => voice.name.toLowerCase().includes(name))) ??
    voices.find((voice) => voice.lang.toLowerCase().startsWith("en")) ??
    voices[0] ??
    null
  );
}
 
function cleanVoiceCommand(transcript: string) {
  return transcript
    .trim()
    .replace(/[.!?]+$/g, "")
    .replace(/^\s*(hey|hello|hi)\s*,?\s+ira\b[:,]?\s*/i, "")
    .replace(/^\s*(open|wake|activate)\s+(?:my\s+)?(ira|laptop|computer)\b[:,]?\s*/i, "")
    .replace(/^\s*ira\b[:,]?\s*/i, "")
    .replace(/^\s*(please|can you|could you|would you)\s+/i, "")
    .trim();
}
 
function isWakePhrase(transcript: string) {
  return /^\s*(?:(hey|hello|hi)\s*,?\s+ira|open\s+(?:my\s+)?(?:ira|laptop|computer)|wake\s+(?:my\s+)?(?:ira|laptop|computer)|activate\s+(?:my\s+)?(?:ira|laptop|computer)|ira)\b/i.test(transcript.trim());
}

function cleanTextForSpeech(text: string): string {
  // Remove markdown code blocks (e.g. ```diff ... ``` or ```python ... ```)
  let clean = text.replace(/```[\s\S]*?```/g, "");
  
  // Remove system notes: [System note: ...]
  clean = clean.replace(/\[System note:.*?\]/gi, "");

  // Remove lines starting with - or + if they contain code patterns/diff lines
  clean = clean.replace(/^\s*[-+]\s+.*$/gm, "");

  // Normalize spaces and newlines
  clean = clean.replace(/\s+/g, " ").trim();
  
  return clean;
}
 
const ENABLE_BROWSER_SPEECH = false; // Feature flag for single voice engine migration

// The backend's always-on listener ("IRA" wake word) and neural voice; see backend/ira/voice_loop.py.
type VoiceSnapshot = {
  ok?: boolean;
  state: "starting" | "idle" | "follow" | "hearing" | "thinking" | "speaking" | "paused" | "error" | "off";
  heard?: string;
  reply?: string;
  listening?: boolean;
  updated?: number;
  voice_id?: VoiceIdState;
};

type ChatMessage = { id: number; who: "you" | "ira"; text: string; at: Date };

type VoiceIdState = { enrolled: boolean; enrolling: boolean; step: number; line: string; message: string };

const VOICE_STATE_LABELS: Record<VoiceSnapshot["state"], [string, string]> = {
  starting: ["VOICE STARTING", "LOADING SPEECH MODELS"],
  idle: ["IRA ONLINE", 'SAY "IRA" · OR CTRL+SHIFT+SPACE'],
  follow: ["IRA ONLINE", "GO AHEAD · NO NEED TO SAY IRA"],
  hearing: ["VOICE ONLINE", "LISTENING · SPEAK NOW"],
  thinking: ["PROCESSING VOICE", "THINKING"],
  speaking: ["IRA SPEAKING", "REPLYING · SAY STOP TO INTERRUPT"],
  paused: ["IRA ONLINE", "MIC OFF · TYPE OR UNMUTE"],
  error: ["CHECK MICROPHONE", "MICROPHONE ERROR · RETRYING"],
  off: ["IRA ONLINE", "PUSH TO TALK · CTRL+SHIFT+SPACE"]
};

function getBackendURL(): string {
  // The backend only listens on this machine; other devices go through IRA-OS.
  return "http://127.0.0.1:8766";
}

// Every request carries the key only the desktop app can read (see electron/preload.cjs).
function backendFetch(url: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);
  const key = window.iraDesktop?.agentKey?.();
  if (key) headers.set("X-IRA-Agent-Key", key);
  return fetch(url, { ...init, headers });
}
 
function App() {
  const [status, setStatus] = useState("IRA ONLINE");
  const [faceStatus, setFaceStatusState] = useState("FACE ID STARTING");
  const [voiceStatus, setVoiceStatus] = useState("VOICE STARTING");
  const [brainStatus, setBrainStatus] = useState("offline");
  const pushToTalkActiveRef = useRef(false);
  const [lastHeard, setLastHeard] = useState("");
  const [assistantReply, setAssistantReply] = useState("");
  const [typedCommand, setTypedCommand] = useState("");
  const [isFaceScanning, setIsFaceScanning] = useState(false);
  const [isSpeaking, setIsSpeaking] = useState(false);
  const [isVoiceListening, setIsVoiceListening] = useState(false);
  const [gestureMode, setGestureMode] = useState(false);
  const [gestureStatus, setGestureStatus] = useState("GESTURE INACTIVE");
  const [voices, setVoices] = useState<SpeechSynthesisVoice[]>([]);
  const [virtualWorldState, setVirtualWorldState] = useState<{ mood: string; knowledge_base: string[]; last_interaction: string | null }>({
    mood: "helpful",
    knowledge_base: ["pasta", "coding", "assistant_logic"],
    last_interaction: null
  });
  const [modificationHistory, setModificationHistory] = useState<any[]>([]);
  const autoStartedRef = useRef(false);
  const audioContextRef = useRef<AudioContext | null>(null);
  const audioLevelTimerRef = useRef<number | null>(null);
  const faceScanTimerRef = useRef<number | null>(null);
  const faceStatusRef = useRef("FACE ID STARTING");
  const hasWelcomedFaceRef = useRef(false);
  const micStreamRef = useRef<MediaStream | null>(null);
  const recognitionRef = useRef<SpeechRecognition | null>(null);
  const shouldListenRef = useRef(true);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const faceDetectorRef = useRef<FaceDetector | null>(null);
  const backendFaceDisabledRef = useRef(false);
  const cameraStartingRef = useRef(false);
  const voiceRestartTimerRef = useRef<number | null>(null);
  const voiceErrorCountRef = useRef(0);
  const backendURLRef = useRef(getBackendURL());
  const cameraRetryTimerRef = useRef<number | null>(null);
  const cameraRetryCountRef = useRef(0);
  const isSpeakingRef = useRef(false);
  const lastSpokeTimeRef = useRef(0);
  const isUsingBrowserSpeechRef = useRef(false);
  const backendVoiceLoopActiveRef = useRef(false);
  const alwaysOnVoiceRef = useRef(false);
  const [alwaysOnVoice, setAlwaysOnVoice] = useState(false);
  const [micOn, setMicOn] = useState(true);
  const [voiceId, setVoiceId] = useState<VoiceIdState | null>(null);
  const [coreState, setCoreState] = useState<CoreState>("off");
  // How loud IRA and the mic are right now, read ~14 times a second for the hologram's waveform.
  const levelsRef = useRef<Levels>({ speak: 0, mic: 0 });
  // The conversation, oldest first: what the owner said or typed, and what IRA answered.
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const heardRef = useRef("");
  const replyRef = useRef("");
  const logEndRef = useRef<HTMLDivElement | null>(null);
  const lastVoiceUpdateRef = useRef(0);
 
  function addMessage(who: ChatMessage["who"], text: string) {
    const clean = text.trim();
    if (!clean) return;
    setMessages((previous) => {
      const last = previous[previous.length - 1];
      if (last && last.who === who && last.text === clean) return previous;  // voice and typed paths both report it
      return [...previous.slice(-199), { id: Date.now() + Math.random(), who, text: clean, at: new Date() }];
    });
  }

  useEffect(() => {
    logEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages]);

  function setFaceStatus(value: string) {
    faceStatusRef.current = value;
    setFaceStatusState(value);
  }
 
  useEffect(() => {
    shouldListenRef.current = true;

    const stopPushToTalk = window.iraDesktop?.onPushToTalk?.(() => { void listenForPushToTalk(); });
    const refreshBrainStatus = async () => {
      try {
        const response = await backendFetch(`${backendURLRef.current}/status`);
        if (response.ok) {
          const data = await response.json();
          setBrainStatus(data.brain || "offline");
        }
      } catch {
        setBrainStatus("offline");
      }
    };
    void refreshBrainStatus();
    const brainStatusTimer = window.setInterval(refreshBrainStatus, 1000);

    const refreshVoice = async () => {
      try {
        const response = await backendFetch(`${backendURLRef.current}/voice`);
        if (!response.ok) return;
        const voice = (await response.json()) as VoiceSnapshot;
        const on = voice.state !== "off";
        alwaysOnVoiceRef.current = on;
        setAlwaysOnVoice(on);
        setCoreState(on ? voice.state : "off");
        if (!on) return;
        const [mainStatus, detail] = VOICE_STATE_LABELS[voice.state] ?? VOICE_STATE_LABELS.idle;
        setStatus(mainStatus);
        setVoiceStatus(detail);
        setMicOn(voice.listening !== false);
        setVoiceId(voice.voice_id ?? null);
        isSpeakingRef.current = voice.state === "speaking";
        setIsSpeaking(voice.state === "speaking");
        setIsVoiceListening(voice.state === "hearing" || voice.state === "follow");
        if (voice.updated && voice.updated !== lastVoiceUpdateRef.current) {
          lastVoiceUpdateRef.current = voice.updated;
          if (voice.heard && voice.heard !== heardRef.current) {
            heardRef.current = voice.heard;
            setLastHeard(voice.heard);
            addMessage("you", voice.heard);
          }
          if (voice.reply && voice.reply !== replyRef.current) {
            replyRef.current = voice.reply;
            setAssistantReply(voice.reply);
            addMessage("ira", voice.reply);
          }
        }
      } catch {
        alwaysOnVoiceRef.current = false;
        setAlwaysOnVoice(false);
        setCoreState("off");
      }
    };
    void refreshVoice();
    const voiceTimer = window.setInterval(refreshVoice, 400);
    const refreshLevels = async () => {
      if (!alwaysOnVoiceRef.current) { levelsRef.current = { speak: 0, mic: 0 }; return; }
      try {
        const response = await backendFetch(`${backendURLRef.current}/voice/levels`);
        if (response.ok) levelsRef.current = (await response.json()) as Levels;
      } catch {}
    };
    const levelsTimer = window.setInterval(refreshLevels, 70);
 
    const loadVoices = () => {
      setVoices(window.speechSynthesis.getVoices());
    };
 
    const stopNativeSpeechEvents = window.iraDesktop?.onSpeechEvent?.((event) => {
      if (event.type === "status") {
        setVoiceStatus(event.status || "NATIVE LISTENING");
        setStatus("VOICE ONLINE");
        setIsVoiceListening(true);
        return;
      }
 
      if (event.type === "error") {
        setVoiceStatus("NATIVE VOICE ERROR");
        setStatus("CHECK MICROPHONE");
        if (event.error) {
          setLastHeard(event.error);
        }
        return;
      }
 
      if (event.type === "transcript" && event.text?.trim()) {
        if (isUsingBrowserSpeechRef.current) {
          return;
        }
        if (isSpeakingRef.current || window.speechSynthesis.speaking) {
          return;
        }
        if (Date.now() - lastSpokeTimeRef.current < 2000) {
          return;
        }
        const confidence = typeof event.confidence === "number" ? event.confidence : 1.0;
        if (confidence < 0.55) {
          return;
        }

        const transcript = event.text.trim();
        setLastHeard(transcript);
        setVoiceStatus("HEARD YOU");
        setStatus("PROCESSING VOICE");
        void handleVoiceCommand(transcript);
      }
    });
 
    loadVoices();
    window.speechSynthesis.addEventListener("voiceschanged", loadVoices);
 
    return () => {
      shouldListenRef.current = false;
      autoStartedRef.current = false;
      stopNativeSpeechEvents?.();
      stopPushToTalk?.();
      window.clearInterval(brainStatusTimer);
      window.clearInterval(voiceTimer);
      window.clearInterval(levelsTimer);
      window.speechSynthesis.removeEventListener("voiceschanged", loadVoices);
      window.speechSynthesis.cancel();
      micStreamRef.current?.getTracks().forEach((track) => track.stop());
      recognitionRef.current?.stop();
      stopMicLevelMonitor();
      stopFaceRecognition();
      
      // Clean up any pending timers
      if (voiceRestartTimerRef.current !== null) {
        window.clearTimeout(voiceRestartTimerRef.current);
      }
      if (cameraRetryTimerRef.current !== null) {
        window.clearTimeout(cameraRetryTimerRef.current);
      }
    };
  }, []);
 
  useEffect(() => {
    shouldListenRef.current = true;
 
    if (autoStartedRef.current) {
      return;
    }
 
    autoStartedRef.current = true;
    startFaceRecognition();
 
    const fetchInitialVirtualWorld = async () => {
      try {
        const res = await backendFetch(`${backendURLRef.current}/virtual_world`);
        if (res.ok) {
          const data = await res.json();
          if (data.virtual_world_state) {
            setVirtualWorldState(data.virtual_world_state);
          }
          if (data.modifications) {
            setModificationHistory(data.modifications);
          }
        }
      } catch (e) {
        console.warn("Failed to fetch initial virtual world status:", e);
      }
    };
    fetchInitialVirtualWorld();
 
    setVoiceStatus("PUSH TO TALK · CTRL+SHIFT+SPACE");
  }, []);

  async function voiceControl(endpoint: string, body?: object) {
    const response = await backendFetch(`${backendURLRef.current}${endpoint}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body ?? {})
    });
    if (!response.ok) throw new Error(`${endpoint} returned ${response.status}`);
    return (await response.json()) as VoiceSnapshot;
  }

  async function learnVoice() {
    try {
      await voiceControl("/voice/id/learn");
    } catch {
      setVoiceStatus("VOICE SETUP UNAVAILABLE");
    }
  }

  async function forgetVoice() {
    if (!window.confirm("Forget your voice? IRA will listen to everyone again.")) return;
    try {
      await voiceControl("/voice/id/forget");
    } catch {
      setVoiceStatus("VOICE SETUP UNAVAILABLE");
    }
  }

  async function toggleMic() {
    try {
      const voice = await voiceControl("/voice/listening", { on: !micOn });
      setMicOn(voice.listening !== false);
    } catch {
      setVoiceStatus("VOICE INPUT UNAVAILABLE");
    }
  }

  async function listenForPushToTalk() {
    if (alwaysOnVoiceRef.current) {
      // The always-on listener owns the mic: tell it to listen now, without the wake word.
      try {
        await voiceControl("/voice/wake");
      } catch {
        setVoiceStatus("VOICE INPUT UNAVAILABLE");
      }
      return;
    }
    if (pushToTalkActiveRef.current || isSpeakingRef.current) return;
    pushToTalkActiveRef.current = true;
    setIsVoiceListening(true);
    setVoiceStatus("LISTENING · SPEAK NOW");
    setStatus("VOICE ONLINE");
    try {
      const response = await backendFetch(`${backendURLRef.current}/listen`, { method: "POST" });
      const data = await response.json();
      if (!response.ok || !data.ok) throw new Error(data.error || `HTTP ${response.status}`);
      const transcript = typeof data.text === "string" ? data.text.trim() : "";
      if (!transcript) {
        setVoiceStatus("NO SPEECH HEARD · TRY AGAIN");
        return;
      }
      setLastHeard(transcript);
      setVoiceStatus("PROCESSING");
      await runAssistantCommand(transcript, true);
    } catch (error) {
      setVoiceStatus("VOICE INPUT UNAVAILABLE");
      setStatus("CHECK MICROPHONE");
    } finally {
      pushToTalkActiveRef.current = false;
      setIsVoiceListening(false);
    }
  }
 
  async function startBackendVoiceLoop() {
    if (backendVoiceLoopActiveRef.current) {
      return;
    }
    backendVoiceLoopActiveRef.current = true;
    isUsingBrowserSpeechRef.current = false;
    setIsVoiceListening(true);
    setVoiceStatus("LISTENING");
    setStatus("VOICE ONLINE");

    while (shouldListenRef.current && !isUsingBrowserSpeechRef.current) {
      if (isSpeakingRef.current || window.speechSynthesis.speaking) {
        await new Promise((resolve) => setTimeout(resolve, 300));
        continue;
      }

      try {
        const response = await backendFetch(`${backendURLRef.current}/listen`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
          },
        });

        if (!response.ok) {
          throw new Error(`HTTP ${response.status}`);
        }

        const data = await response.json();
        
        if (isUsingBrowserSpeechRef.current) {
          break;
        }

        if (data.ok && data.text) {
          const transcript = data.text.trim();
          if (transcript) {
            setLastHeard(transcript);
            setVoiceStatus("HEARD YOU");
            setStatus("PROCESSING VOICE");
            await handleVoiceCommand(transcript);
          }
        }
      } catch (err) {
        console.error("[IRA] Backend voice loop error:", err);
        setVoiceStatus("VOICE DISCONNECTED");
        setStatus("CHECK BACKEND SERVER");
        await new Promise((resolve) => setTimeout(resolve, 4000));
      }

      await new Promise((resolve) => setTimeout(resolve, 250));
    }

    backendVoiceLoopActiveRef.current = false;
  }

  async function startVoiceSystem() {
    if (!ENABLE_BROWSER_SPEECH) {
      console.log("[IRA] Browser Speech Recognition disabled. Using backend voice listener.");
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        micStreamRef.current = stream;
        startMicLevelMonitor(stream);
      } catch (error) {
        console.warn("[IRA] Microphone capture failed.", error);
      }
      isUsingBrowserSpeechRef.current = false;
      void startBackendVoiceLoop();
      return;
    }

    const Recognition = window.SpeechRecognition ?? window.webkitSpeechRecognition;
    if (!Recognition) {
      console.log("[IRA] Web Speech API not supported. Falling back to backend voice listener.");
      isUsingBrowserSpeechRef.current = false;
      void startBackendVoiceLoop();
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      micStreamRef.current = stream;
      startMicLevelMonitor(stream);
      isUsingBrowserSpeechRef.current = true;
      window.setTimeout(() => startVoiceRecognition(), 350);
    } catch (error) {
      console.warn("[IRA] Microphone capture failed. Falling back to backend voice listener.", error);
      isUsingBrowserSpeechRef.current = false;
      void startBackendVoiceLoop();
    }
  }
 
  function stopMicLevelMonitor() {
    if (audioLevelTimerRef.current !== null) {
      window.clearInterval(audioLevelTimerRef.current);
      audioLevelTimerRef.current = null;
    }
 
    void audioContextRef.current?.close();
    audioContextRef.current = null;
  }
 
  function startMicLevelMonitor(stream: MediaStream) {
    stopMicLevelMonitor();
 
    const AudioContextConstructor = window.AudioContext ?? window.webkitAudioContext;
    if (!AudioContextConstructor) {
      setVoiceStatus("MIC ONLINE");
      return;
    }
 
    const audioContext = new AudioContextConstructor();
    const analyser = audioContext.createAnalyser();
    const source = audioContext.createMediaStreamSource(stream);
    const samples = new Uint8Array(analyser.frequencyBinCount);
 
    analyser.fftSize = 256;
    source.connect(analyser);
    audioContextRef.current = audioContext;
 
    setVoiceStatus("MIC ONLINE");
    audioLevelTimerRef.current = window.setInterval(() => {
      analyser.getByteFrequencyData(samples);
      const peak = samples.reduce((max, sample) => Math.max(max, sample), 0);
 
      if (peak > 18 && !recognitionRef.current && !window.speechSynthesis.speaking) {
        setVoiceStatus("MIC HEARS AUDIO");
      }
    }, 700);
  }
 
  function stopFaceRecognition(options: { clearRetryTimer?: boolean; resetRetryCount?: boolean } = {}) {
    const { clearRetryTimer = true, resetRetryCount = true } = options;
 
    if (faceScanTimerRef.current !== null) {
      window.clearInterval(faceScanTimerRef.current);
      faceScanTimerRef.current = null;
    }
 
    if (clearRetryTimer && cameraRetryTimerRef.current !== null) {
      window.clearTimeout(cameraRetryTimerRef.current);
      cameraRetryTimerRef.current = null;
    }
 
    const stream = videoRef.current?.srcObject;
    if (stream instanceof MediaStream) {
      stream.getTracks().forEach((track) => track.stop());
    }
 
    if (videoRef.current) {
      videoRef.current.srcObject = null;
    }
 
    faceDetectorRef.current = null;
    cameraStartingRef.current = false;
    if (resetRetryCount) {
      cameraRetryCountRef.current = 0;
    }
    setIsFaceScanning(false);
  }
 
  // isPrivate: what is on the owner's screen. Only the backend's offline voice may say it.
  async function speak(text: string, isPrivate = false): Promise<void> {
    if (alwaysOnVoiceRef.current) {
      const spokenText = cleanTextForSpeech(text);
      if (!spokenText) return;
      try {
        await voiceControl("/speak", { text: spokenText, private: isPrivate });
        // Wait until IRA has finished, so actions and follow-up speech come after the reply.
        const started = Date.now();
        await new Promise((resolve) => setTimeout(resolve, 300));
        while (Date.now() - started < 120000) {
          const response = await backendFetch(`${backendURLRef.current}/voice`);
          const voice = (await response.json()) as VoiceSnapshot;
          if (voice.state !== "speaking") break;
          await new Promise((resolve) => setTimeout(resolve, 250));
        }
        return;
      } catch {
        // fall back to the browser voice below
      }
    }
    if (isPrivate) return; // it is shown in the window; a browser voice may be an online one
    return speakInBrowser(text);
  }

  function speakInBrowser(text: string): Promise<void> {
    return new Promise((resolve) => {
    // Stop any active recognition and pending restart before speaking
    recognitionRef.current?.stop();
    recognitionRef.current = null;
    if (voiceRestartTimerRef.current !== null) {
      window.clearTimeout(voiceRestartTimerRef.current);
      voiceRestartTimerRef.current = null;
    }
    window.speechSynthesis.cancel();
 
    const spokenText = cleanTextForSpeech(text);
    if (!spokenText) {
      isSpeakingRef.current = false;
      lastSpokeTimeRef.current = Date.now();
      setIsSpeaking(false);
      setStatus("IRA ONLINE");
      if (shouldListenRef.current) {
        voiceRestartTimerRef.current = window.setTimeout(() => startVoiceRecognition(), 600);
      }
      resolve();
      return;
    }

    const utterance = new SpeechSynthesisUtterance(spokenText);
    utterance.voice = pickFemaleVoice(voices.length > 0 ? voices : window.speechSynthesis.getVoices());
    utterance.pitch = 1.12;
    utterance.rate = 0.94;
    utterance.volume = 1;
    utterance.onstart = () => {
      isSpeakingRef.current = true;
      setIsSpeaking(true);
      setStatus("IRA SPEAKING");
      setVoiceStatus("REPLYING");
    };
    utterance.onend = () => {
      isSpeakingRef.current = false;
      lastSpokeTimeRef.current = Date.now();
      setIsSpeaking(false);
      setStatus("IRA ONLINE");
      if (shouldListenRef.current) {
        // Wait a moment after speaking before listening again
        voiceRestartTimerRef.current = window.setTimeout(() => startVoiceRecognition(), 600);
      }
      resolve();
    };
    utterance.onerror = () => {
      isSpeakingRef.current = false;
      lastSpokeTimeRef.current = Date.now();
      setIsSpeaking(false);
      setStatus("IRA ONLINE");
      if (shouldListenRef.current) {
        voiceRestartTimerRef.current = window.setTimeout(() => startVoiceRecognition(), 600);
      }
      resolve();
    };
 
    try {
      window.speechSynthesis.speak(utterance);
    } catch {
      resolve();
    }
    });
  }
 
  function startVoiceRecognition() {
    if (!ENABLE_BROWSER_SPEECH) {
      return;
    }
    const Recognition = window.SpeechRecognition ?? window.webkitSpeechRecognition;
 
    if (!Recognition) {
      setIsVoiceListening(false);
      setVoiceStatus("SPEECH RECOGNITION MISSING");
      setStatus("TYPE COMMANDS FOR NOW");
      return;
    }
 
    // Clear any pending restart timers
    if (voiceRestartTimerRef.current !== null) {
      window.clearTimeout(voiceRestartTimerRef.current);
      voiceRestartTimerRef.current = null;
    }
 
    if (recognitionRef.current || window.speechSynthesis.speaking) {
      return;
    }
 
    let recognition: SpeechRecognition;
    try {
      recognition = new Recognition();
    } catch {
      setIsVoiceListening(false);
      setVoiceStatus("SPEECH START FAILED");
      setStatus("TYPE COMMANDS FOR NOW");
      return;
    }
    recognitionRef.current = recognition;
    recognition.continuous = true;
    recognition.interimResults = true;
    recognition.lang = "en-US";
    recognition.maxAlternatives = 1;
 
    let hasDetectedSpeech = false;
 
    recognition.onstart = () => {
      isUsingBrowserSpeechRef.current = true;
      voiceErrorCountRef.current = 0;
      setIsVoiceListening(true);
      setVoiceStatus("LISTENING");
      setStatus("VOICE ONLINE");
    };
 
    recognition.onresult = (event: SpeechRecognitionEvent) => {
      if (isSpeakingRef.current || window.speechSynthesis.speaking) {
        return;
      }
      if (Date.now() - lastSpokeTimeRef.current < 1500) {
        return;
      }

      let transcript = "";
 
      for (let index = event.resultIndex; index < event.results.length; index += 1) {
        transcript += event.results[index][0].transcript;
      }
 
      const heard = transcript.trim();
      if (heard) {
        hasDetectedSpeech = true;
        setLastHeard(heard);
        setVoiceStatus("HEARD YOU");
      }
 
      const lastResult = event.results[event.results.length - 1];
      if (lastResult?.isFinal && heard) {
        recognition.stop();
        handleVoiceCommand(heard);
      }
    };
 
    recognition.onerror = (event: { error: string }) => {
      recognitionRef.current = null;
      setIsVoiceListening(false);
      const errorType = event.error;
 
      if (errorType === "not-allowed") {
        setVoiceStatus("MIC PERMISSION NEEDED");
        setStatus("ALLOW MICROPHONE");
        return;
      }
 
      if (errorType === "audio-capture" || errorType === "no-microphone") {
        setVoiceStatus("NO MIC DETECTED");
        if (shouldListenRef.current) {
          voiceRestartTimerRef.current = window.setTimeout(() => startVoiceRecognition(), 3000);
        }
        return;
      }
 
      if (errorType === "no-speech" || errorType === "timeout") {
        voiceErrorCountRef.current += 1;
        
        // If we had many consecutive no-speech errors, give it more time
        const delayMs = voiceErrorCountRef.current > 2 ? 2000 : 1200;
        
        setVoiceStatus("LISTENING (NO SPEECH YET)");
        if (shouldListenRef.current) {
          voiceRestartTimerRef.current = window.setTimeout(() => startVoiceRecognition(), delayMs);
        }
        return;
      }
 
      if (errorType === "network" || errorType === "service-unavailable") {
        voiceErrorCountRef.current += 1;
        if (voiceErrorCountRef.current > 3) {
          console.warn("[IRA] Web Speech API network error limits reached. Falling back to backend voice listener.");
          isUsingBrowserSpeechRef.current = false;
          void startBackendVoiceLoop();
          return;
        }
        const delayMs = Math.min(1000 * voiceErrorCountRef.current, 5000);
        
        setVoiceStatus("SPEECH SERVICE RETRYING");
        if (shouldListenRef.current) {
          voiceRestartTimerRef.current = window.setTimeout(() => startVoiceRecognition(), delayMs);
        }
        return;
      }
 
      setVoiceStatus(`VOICE ERROR: ${errorType}`);
      if (shouldListenRef.current) {
        voiceRestartTimerRef.current = window.setTimeout(() => startVoiceRecognition(), 2000);
      }
    };
 
    recognition.onend = () => {
      recognitionRef.current = null;
      setIsVoiceListening(false);
 
      // Don't restart if IRA is currently speaking — speak() will restart after it finishes
      if (shouldListenRef.current && !window.speechSynthesis.speaking) {
        voiceRestartTimerRef.current = window.setTimeout(() => startVoiceRecognition(), 800);
      }
    };
 
    setIsVoiceListening(true);
    setVoiceStatus("LISTENING");
    setStatus("VOICE ONLINE");
    try {
      recognition.start();
    } catch {
      recognitionRef.current = null;
      setIsVoiceListening(false);
      setVoiceStatus("SPEECH START FAILED");
      setStatus("TYPE COMMANDS FOR NOW");
    }
  }
 
  async function handleVoiceCommand(transcript: string) {
    const command = transcript.trim();
    if (command) await runAssistantCommand(command, true);
  }
 
  async function submitTypedCommand(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
 
    const command = typedCommand.trim();
    if (!command) {
      return;
    }
 
    setTypedCommand("");
    setLastHeard(command);
    addMessage("you", command);
    await runAssistantCommand(command, true);
  }
 
  async function runAssistantCommand(command: string, alreadyCleaned = false) {
    const normalizedCommand = command.trim();
    if (!normalizedCommand) return;
 
    try {
      setStatus("EXECUTING COMMAND");
      setVoiceStatus("PROCESSING");
      const response = await sendCommandToBackend(normalizedCommand);
      setAssistantReply(response.text);
      replyRef.current = response.text.trim();
      addMessage("ira", response.text);
      if (response.text.includes("IRA_TOKEN is wrong")) {
        setVoiceStatus("CHECK IRA_TOKEN");
      }
      await speak(response.text);
      if (response.action_token) {
        const execution = await sendJsonToBackend<{ action_token: string }, { results?: string[]; private?: boolean }>(
          "/execute", { action_token: response.action_token }, 150000
        );
        if (execution.results?.length) {
          replyRef.current = execution.results.join(" ").trim();
          addMessage("ira", replyRef.current);
          await speak(replyRef.current, execution.private === true);
        }
      }
    } catch (error) {
      addMessage("ira", "IRA-OS is unavailable. I could not reach the assistant brain.");
      speak("IRA-OS is unavailable. I could not reach the assistant brain.");
    }
  }
 
  function faceVisibilityReply() {
    const currentFaceStatus = faceStatusRef.current;
 
    if (currentFaceStatus === "USER RECOGNIZED") {
      return "Yes. I can see your face.";
    }
 
    if (currentFaceStatus === "SEARCHING FACE") {
      return "My camera is active, but I have not clearly detected your face yet.";
    }
 
    if (currentFaceStatus === "CAMERA ACTIVE") {
      return "The camera is active. Your browser does not support local face detection, so I can access the camera but cannot confirm a face.";
    }
 
    if (currentFaceStatus === "CAMERA BLOCKED") {
      return "I cannot see you because camera permission is blocked.";
    }
 
    return "I am still starting the camera scan.";
  }
 
  async function sendJsonToBackend<TPayload extends object, TResult>(
    endpoint: string,
    payload: TPayload,
    timeoutMs = 15000
  ) {
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), timeoutMs);
    const requestURL = `${backendURLRef.current}${endpoint}`;
 
    try {
      const response = await backendFetch(requestURL, {
        method: "POST",
        headers: {
          "Content-Type": "application/json"
        },
        body: JSON.stringify(payload),
        signal: controller.signal
      });
 
      if (!response.ok) {
        const details = await response.text().catch(() => "");
        throw new Error(`${endpoint} returned ${response.status}${details ? `: ${details}` : ""}`);
      }
 
      return (await response.json()) as TResult;
    } catch (error) {
      if (error instanceof Error && error.name === "AbortError") {
        throw new Error(`Request timed out. The backend may be slow or Gemini API is taking too long.`);
      }
      const reason = error instanceof Error ? error.message : "failed";
      throw new Error(`Unified backend ${backendURLRef.current}${endpoint} failed: ${reason}`);
    } finally {
      window.clearTimeout(timeout);
    }
  }
 
  async function sendCommandToBackend(command: string) {
    const payload = await sendJsonToBackend<
      { message: string },
      { text?: string; action_token?: string; virtual_world_state?: any; modifications?: any[] }
    >("/command", { message: command }, 35000);

    if (payload.virtual_world_state) {
      setVirtualWorldState(payload.virtual_world_state);
    }
    if (payload.modifications && payload.modifications.length > 0) {
      setModificationHistory((prev) => [...prev, ...payload.modifications!]);
    }

    return { text: payload.text ?? "Command completed.", action_token: payload.action_token };
  }
 
  function captureFaceFrame() {
    const video = videoRef.current;
 
    if (!video || video.videoWidth === 0 || video.videoHeight === 0) {
      return null;
    }
 
    const canvas = document.createElement("canvas");
    const maxWidth = 480;
    const scale = Math.min(1, maxWidth / video.videoWidth);
    canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
    canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
 
    const context = canvas.getContext("2d");
    if (!context) {
      return null;
    }
 
    context.drawImage(video, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL("image/jpeg", 0.72);
  }
 
  async function scanFaceWithBackend() {
    if (backendFaceDisabledRef.current) {
      return null;
    }
 
    const image = captureFaceFrame();
    if (!image) {
      return null;
    }
 
    try {
      const result = await sendJsonToBackend<{ image: string }, BackendFaceResult>("/face", { image }, 6500);
      return result;
    } catch (error) {
      const message = error instanceof Error ? error.message : "";
 
      if (
        message.includes("Local face detector is not installed") ||
        message.includes("Local face detector model could not be loaded")
      ) {
        backendFaceDisabledRef.current = true;
      }
 
      return null;
    }
  }
 
  async function startFaceRecognition() {
    if (isFaceScanning || cameraStartingRef.current) {
      return;
    }
 
    if (cameraRetryTimerRef.current !== null) {
      window.clearTimeout(cameraRetryTimerRef.current);
      cameraRetryTimerRef.current = null;
    }
 
    cameraStartingRef.current = true;
 
    try {
      const existingStream = videoRef.current?.srcObject;
      if (existingStream instanceof MediaStream) {
        existingStream.getTracks().forEach((track) => track.stop());
        if (videoRef.current) {
          videoRef.current.srcObject = null;
        }
      }
 
      setFaceStatus("REQUESTING CAMERA ACCESS");
      setStatus("CAMERA STARTING");
      console.log("[IRA] Requesting camera access...");
 
      const constraints = {
        video: true,
        audio: false
      };
 
      let stream: MediaStream;
      try {
        stream = await navigator.mediaDevices.getUserMedia(constraints);
      } catch (innerError) {
        console.warn("[IRA] Initial camera request failed, retrying with simple constraints.", innerError);
        stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: false });
      }
 
      if (!videoRef.current) {
        throw new Error("Video element is not mounted");
      }
 
      videoRef.current.srcObject = stream;
      await videoRef.current.play();
 
      cameraRetryCountRef.current = 0;
      faceDetectorRef.current = window.FaceDetector ? new window.FaceDetector({ fastMode: true, maxDetectedFaces: 1 }) : null;
      setIsFaceScanning(true);
      setFaceStatus("BACKEND FACE SCAN");
      setStatus("FACE RECOGNITION ACTIVE");
      console.log("[IRA] Camera stream started successfully.");
 
      faceScanTimerRef.current = window.setInterval(async () => {
        if (!videoRef.current || videoRef.current.readyState < HTMLMediaElement.HAVE_CURRENT_DATA) {
          return;
        }
 
        try {
          const backendFace = await scanFaceWithBackend();
 
          if (backendFace?.ok) {
            if (backendFace.recognized || (backendFace.faces ?? 0) > 0) {
              setFaceStatus(backendFace.message || "USER RECOGNIZED");
              setStatus("ACCESS CONFIRMED");
              if (!hasWelcomedFaceRef.current) {
                hasWelcomedFaceRef.current = true;
                speak("I can see you. Face recognized.");
              }
              return;
            }
 
            setFaceStatus(backendFace.message || "SEARCHING FACE");
            return;
          }
 
          if (!faceDetectorRef.current) {
            setFaceStatus("CAMERA ACTIVE");
            return;
          }
 
          const faces = await faceDetectorRef.current.detect(videoRef.current);
 
          if (faces.length > 0) {
            setFaceStatus("USER RECOGNIZED");
            setStatus("ACCESS CONFIRMED");
            if (!hasWelcomedFaceRef.current) {
              hasWelcomedFaceRef.current = true;
              speak("I can see you. Face recognized.");
            }
            return;
          }
 
          setFaceStatus("SEARCHING FACE");
        } catch (detectorError) {
          console.error("[IRA] Face detector error:", detectorError);
          setFaceStatus("CAMERA ACTIVE");
          setStatus("FACE RECOGNITION ACTIVE");
        }
      }, 1800);
    } catch (error) {
      const err = error as any;
      const errorName = err?.name || "Unknown";
      const errorMessage = err?.message || String(err);
      console.error("[IRA] Camera access error:", errorName, errorMessage);
      setFaceStatus(`CAMERA ERROR: ${errorName}`);
 
      cameraRetryCountRef.current += 1;
      const maxRetries = 5;
      const delay = Math.min(2000 * cameraRetryCountRef.current, 10000);
 
      if (errorName === "NotAllowedError" || errorName === "SecurityError") {
        setStatus("CAMERA PERMISSION DENIED");
      } else if (errorName === "NotFoundError") {
        setStatus("NO CAMERA DEVICE");
      } else if (errorName === "NotReadableError") {
        setStatus("CAMERA BUSY");
        setFaceStatus("CAMERA BUSY");
        if (cameraRetryCountRef.current <= maxRetries) {
          cameraRetryTimerRef.current = window.setTimeout(() => startFaceRecognition(), delay);
        } else {
        }
      } else {
        if (cameraRetryCountRef.current <= maxRetries) {
          setStatus("CAMERA RETRYING");
          cameraRetryTimerRef.current = window.setTimeout(() => startFaceRecognition(), delay);
        } else {
          setStatus("CAMERA ERROR");
        }
      }
 
      stopFaceRecognition({ clearRetryTimer: false, resetRetryCount: false });
    } finally {
      cameraStartingRef.current = false;
    }
  }
 
  const coreLabel = CORE_LABELS[coreState];
  const coreDetail = coreState === "off"
    ? "Type below, or start IRA's voice"
    : (VOICE_STATE_LABELS[coreState] ?? VOICE_STATE_LABELS.idle)[1];
  const faceWorks = ["USER RECOGNIZED", "SEARCHING FACE", "CAMERA ACTIVE"].includes(faceStatus);
  const brainTone = brainStatus === "connected" ? "ok" : brainStatus === "reconnecting" ? "warn" : "bad";

  return (
    <main className={`holo core-${coreState}`} aria-label="IRA">
      <header className="holo-top">
        <div className="holo-title" data-text="IRA">IRA</div>
        <div className="holo-subtitle">INTELLIGENT RESPONSIVE ASSISTANT</div>
      </header>

      <section className="holo-stage">
        <aside className="holo-readouts holo-readouts-left" aria-label="Time and laptop">
          <HudClock />
          <Readout label="BATTERY" value={<BatteryValue />} />
          {faceWorks ? <Readout label="CAMERA" value={faceStatus} tone="ok" /> : null}
        </aside>

        <div className="holo-projection">
          <AiCore state={coreState} levels={levelsRef} />
          <div className="holo-readout" aria-live="polite">
            <span className="holo-label">{coreLabel}</span>
            <span className="holo-detail">{coreDetail}</span>
          </div>
          {voiceId?.enrolling ? (
            <div className="holo-enroll" role="status">
              <span className="holo-tag">VOICE SETUP · {voiceId.step} / 3</span>
              {voiceId.line ? <strong>“{voiceId.line}”</strong> : null}
              <span>{voiceId.message}</span>
            </div>
          ) : null}
        </div>

        <aside className="holo-readouts holo-readouts-right" aria-label="Status">
          <Readout label="BRAIN" value={brainStatus === "connected" ? "LINKED" : brainStatus.toUpperCase()} tone={brainTone} />
          {voiceId ? (
            <Readout label="VOICE ID" value={voiceId.enrolled ? "LOCKED TO YOU" : "OPEN TO ANYONE"} tone={voiceId.enrolled ? "ok" : "warn"} />
          ) : null}
          {alwaysOnVoice ? <Readout label="MIC" value={micOn ? "LIVE" : "MUTED"} tone={micOn ? "ok" : "warn"} /> : null}
        </aside>
      </section>

      <form className="holo-input" onSubmit={submitTypedCommand}>
        <div className="holo-field">
          <span aria-hidden="true">&gt;_</span>
          <input
            aria-label="Type a command for IRA"
            placeholder="speak or type to IRA"
            value={typedCommand}
            onChange={(event) => setTypedCommand(event.target.value)}
          />
        </div>
        <div className="holo-actions">
          <button type="submit" className="holo-btn holo-btn-main">SEND</button>
          <button type="button" className="holo-btn" onClick={() => void listenForPushToTalk()}
            disabled={isVoiceListening && !alwaysOnVoice} title="Listen now, no wake word (Ctrl+Shift+Space)">
            {isVoiceListening ? "LISTENING" : "TALK"}
          </button>
          {alwaysOnVoice ? (
            <button type="button" className="holo-btn" onClick={() => void toggleMic()} aria-pressed={!micOn}>
              {micOn ? "MUTE" : "UNMUTE"}
            </button>
          ) : null}
          {alwaysOnVoice && voiceId && !voiceId.enrolling ? (
            voiceId.enrolled ? (
              <button type="button" className="holo-btn holo-btn-quiet" onClick={() => void forgetVoice()}>FORGET VOICE</button>
            ) : (
              <button type="button" className="holo-btn holo-btn-warn" onClick={() => void learnVoice()}>LEARN VOICE</button>
            )
          ) : null}
        </div>
      </form>
      <div className="holo-scanlines" aria-hidden="true" />
      <video ref={videoRef} className="face-video" playsInline muted aria-hidden="true" />
    </main>
  );
}

function Readout({ label, value, tone }: { label: string; value: React.ReactNode; tone?: "ok" | "warn" | "bad" }) {
  return (
    <div className={`readout ${tone ? `tone-${tone}` : ""}`}>
      <span className="readout-label">{label}</span>
      <span className="readout-value">{value}</span>
    </div>
  );
}

function BatteryValue() {
  const [battery, setBattery] = useState<{ level: number; charging: boolean } | null>(null);
  useEffect(() => {
    let manager: any = null;
    const update = () => manager && setBattery({ level: manager.level, charging: manager.charging });
    (navigator as any).getBattery?.().then((b: any) => {
      manager = b;
      update();
      b.addEventListener("levelchange", update);
      b.addEventListener("chargingchange", update);
    }).catch(() => {});
    return () => { manager?.removeEventListener?.("levelchange", update); manager?.removeEventListener?.("chargingchange", update); };
  }, []);
  if (!battery) return <>—</>;
  return <>{Math.round(battery.level * 100)}%{battery.charging ? " · CHARGING" : ""}</>;
}

function HudClock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return (
    <>
      <div className="readout readout-time" aria-label="Time">
        <span className="readout-label">TIME</span>
        <span className="readout-big">{now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span>
        <span className="readout-small">{now.toLocaleTimeString([], { second: "2-digit" }).padStart(2, "0")} SEC</span>
      </div>
      <div className="readout">
        <span className="readout-label">DATE</span>
        <span className="readout-value">{now.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" }).toUpperCase()}</span>
      </div>
    </>
  );
}

const CORE_LABELS: Record<CoreState, string> = {
  starting: "STARTING", idle: "STANDING BY", follow: "GO AHEAD", hearing: "LISTENING", thinking: "THINKING",
  speaking: "SPEAKING", paused: "MIC MUTED", error: "MIC ERROR", off: "VOICE OFFLINE"
};
 
createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
