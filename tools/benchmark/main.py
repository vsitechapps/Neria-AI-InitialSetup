import os, json, time, base64, audioop, threading, queue
from typing import Optional
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect, Response
from fastapi.responses import StreamingResponse, PlainTextResponse
from google.cloud import speech
from google.cloud import texttospeech as gtts
from twilio.rest import Client as TwilioClient

# ------------ Config ------------
APP = FastAPI()
APP_BASE_URL = os.getenv("APP_BASE_URL", "https://example.ngrok.io")  # set to your public URL
SAMPLE_RATE = 8000  # Twilio sends 8kHz mono μ-law

# Google clients
gclient_asr = speech.SpeechClient()
gclient_tts = gtts.TextToSpeechClient()

# Twilio client (used to redirect live call to TwiML)
TWILIO_SID = os.getenv("TWILIO_ACCOUNT_SID", "")
TWILIO_TOKEN = os.getenv("TWILIO_AUTH_TOKEN", "")
twilio_client = TwilioClient(TWILIO_SID, TWILIO_TOKEN) if (TWILIO_SID and TWILIO_TOKEN) else None

def utc_ms() -> float:
    return time.time() * 1000.0

# ------------ Google Streaming Recognizer ------------
class GoogleStreamer:
    def __init__(self, sample_rate=SAMPLE_RATE, language="en-US"):
        self.sample_rate = sample_rate
        self.language = language
        self.q = queue.Queue()
        self.closed = threading.Event()
        self.t0 = None
        self.first_token_ms = None
        self.final_ms = None
        self._final_texts = []

    def _requests(self):
        from google.cloud import speech
        while not self.closed.is_set():
            try:
                chunk = self.q.get(timeout=0.25)
                if chunk is None:
                    break
                yield speech.StreamingRecognizeRequest(audio_content=chunk)
            except queue.Empty:
                continue

    def start(self):
        from google.cloud import speech
        self.t0 = utc_ms()
        cfg = speech.RecognitionConfig(
            encoding=speech.RecognitionConfig.AudioEncoding.LINEAR16,
            sample_rate_hertz=self.sample_rate,
            language_code=self.language,
            enable_automatic_punctuation=True,
            model="phone_call",
        )
        scfg = speech.StreamingRecognitionConfig(config=cfg, interim_results=True)

        def run():
            try:
                for resp in gclient_asr.streaming_recognize(scfg, self._requests()):
                    if not resp.results:
                        continue
                    res = resp.results[0]
                    if not res.alternatives:
                        continue
                    alt = res.alternatives[0]
                    if self.first_token_ms is None:
                        self.first_token_ms = utc_ms() - self.t0
                    if res.is_final:
                        self._final_texts.append(alt.transcript.strip())
                        self.final_ms = utc_ms() - self.t0
                        print(f"[FINAL] {alt.transcript.strip()}")
                    else:
                        print(f"[INT] {alt.transcript.strip()}")
            except Exception as e:
                print("Google stream error:", e)
            finally:
                self.closed.set()

        threading.Thread(target=run, daemon=True).start()

    def write_pcm16(self, pcm16: bytes):
        if not self.closed.is_set():
            self.q.put(pcm16)

    def stop(self):
        self.closed.set()
        self.q.put(None)

    def final_text(self) -> str:
        return " ".join(self._final_texts).strip()

# ------------ Twilio Voice Webhook -> start Media Stream ------------
@APP.post("/voice")
async def voice(_: Request):
    ws_url = APP_BASE_URL.replace("https", "wss").replace("http", "ws") + "/media"
    twiml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
  <Say>Hi, connecting you now.</Say>
  <Connect>
    <Stream url="{ws_url}"/>
  </Connect>
</Response>"""
    return Response(content=twiml, media_type="text/xml")

# ------------ Google TTS endpoint (serves MP3 to Twilio <Play>) ------------
@APP.get("/tts")
def tts(text: str = "Thanks for calling. We received your request."):
    synth_input = gtts.SynthesisInput(text=text)
    voice = gtts.VoiceSelectionParams(language_code="en-US", name="en-US-Wavenet-D")
    audio_cfg = gtts.AudioConfig(audio_encoding=gtts.AudioEncoding.MP3)
    resp = gclient_tts.synthesize_speech(input=synth_input, voice=voice, audio_config=audio_cfg)

    def stream():
        yield resp.audio_content

    return StreamingResponse(stream(), media_type="audio/mpeg")

# ------------ Media Stream (WebSocket) ------------
@APP.websocket("/media")
async def media(ws: WebSocket):
    await ws.accept()
    gstream: Optional[GoogleStreamer] = None
    stream_sid = None
    call_sid = None

    try:
        while True:
            msg = await ws.receive_text()
            data = json.loads(msg)
            event = data.get("event")

            if event == "start":
                stream_sid = data["start"]["streamSid"]
                call_sid = data["start"]["callSid"]
                print(f"[start] streamSid={stream_sid} callSid={call_sid}")
                gstream = GoogleStreamer()
                gstream.start()

            elif event == "media" and gstream:
                mulaw_audio = base64.b64decode(data["media"]["payload"])
                pcm16 = audioop.ulaw2lin(mulaw_audio, 2)  # μ-law -> 16-bit PCM
                gstream.write_pcm16(pcm16)

            elif event == "stop":
                print(f"[stop] streamSid={stream_sid}")
                break

    except WebSocketDisconnect:
        print("[ws] disconnected")
    finally:
        if gstream:
            gstream.stop()
            final_txt = gstream.final_text()
            print(f"[summary] first_token_ms={gstream.first_token_ms} final_ms={gstream.final_ms} text='{final_txt}'")

            # ---- Simple intent and speak-back using Google TTS via Twilio <Play> ----
            # This ends the media stream and plays an MP3 synthesized by /tts
            if twilio_client and call_sid:
                # Basic demo logic: if user says "appointment", reply accordingly; else generic reply
                if "appointment" in final_txt.lower():
                    speak_text = "Got it. I can help with appointments. I have sent you a link by text."
                else:
                    speak_text = "Thanks for calling. We received your request and will follow up shortly."

                # Build TwiML that plays Google TTS from our /tts endpoint
                play_url = f"{APP_BASE_URL}/tts?text={os.path.basename(os.path.normpath('')).join([]) or ''}{speak_text}"
                # Properly URL-encode the text
                import urllib.parse
                play_url = f"{APP_BASE_URL}/tts?text={urllib.parse.quote_plus(speak_text)}"

                twiml = f"""<Response><Play>{play_url}</Play></Response>"""
                try:
                    twilio_client.calls(call_sid).update(twiml=twiml)
                    print("[twilio] call updated to Play Google TTS audio")
                except Exception as e:
                    print("[twilio] update failed:", e)
