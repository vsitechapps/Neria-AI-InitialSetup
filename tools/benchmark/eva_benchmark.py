#!/usr/bin/env python3
import os, io, time, json, math, wave, yaml, glob, uuid
from dataclasses import dataclass
from typing import Dict, Any, List, Tuple
import pandas as pd
from tqdm import tqdm
from jiwer import wer
from pydub import AudioSegment

# --- Config ---
with open("tools/benchmark/config.yaml", "r") as f:
    CFG = yaml.safe_load(f)

RESULTS_DIR = CFG["paths"]["results_dir"]
os.makedirs(RESULTS_DIR, exist_ok=True)
os.makedirs(os.path.join(RESULTS_DIR, "logs"), exist_ok=True)

SAMPLE_RATE = CFG["audio"]["sample_rate_hz"]
STREAMING = CFG["audio"]["assume_streaming"]
CHUNK_MS = CFG["audio"]["max_chunk_ms"]

# -------- Helpers --------
def load_wav_mono_pcm16(path: str, target_sr=SAMPLE_RATE) -> AudioSegment:
    audio = AudioSegment.from_file(path)
    if audio.frame_rate != target_sr:
        audio = audio.set_frame_rate(target_sr)
    audio = audio.set_channels(1).set_sample_width(2)  # PCM16 mono
    return audio

def audio_len_secs(path: str) -> float:
    with wave.open(path, "rb") as wf:
        frames = wf.getnframes()
        rate = wf.getframerate()
        return frames / float(rate)

def chars_cost(chars: int, per_million: float) -> float:
    return (chars / 1_000_000.0) * per_million

def minutes_cost(seconds: float, per_min: float) -> float:
    minutes = seconds / 60.0
    # Most vendors bill per 15s/second/min buckets—this is linear estimate
    return minutes * per_min

def now_ms() -> float:
    return time.time() * 1000.0

def save_json(obj: Any, name: str):
    p = os.path.join(RESULTS_DIR, "logs", f"{name}.json")
    with open(p, "w") as f:
        json.dump(obj, f, indent=2)

# -------- Vendor Adapters --------
class VendorASRBase:
    name = "base"
    def transcribe(self, wav_path: str, streaming: bool = True) -> Dict[str, Any]:
        """Return dict: {text, first_token_ms, final_ms, rtf, confidence, raw}"""
        raise NotImplementedError

class VendorTTSBase:
    name = "base"
    def synthesize(self, text: str) -> Dict[str, Any]:
        """Return dict: {audio_bytes, latency_ms, chars, raw}"""
        raise NotImplementedError

# --- Google ---
class GoogleASR(VendorASRBase):
    name = "google"
    def __init__(self):
        from google.cloud import speech
        self.speech = speech
        self.client = speech.SpeechClient()

    def transcribe(self, wav_path: str, streaming: bool = True) -> Dict[str, Any]:
        from google.cloud.speech_v1 import types
        audio = load_wav_mono_pcm16(wav_path)
        sample_rate = audio.frame_rate
        raw = io.BytesIO()
        audio.export(raw, format="wav")
        raw.seek(0)

        config = self.speech.RecognitionConfig(
            encoding=self.speech.RecognitionConfig.AudioEncoding.LINEAR16,
            sample_rate_hertz=sample_rate,
            language_code="en-US",
            enable_automatic_punctuation=True,
            enable_word_time_offsets=False,
            model="phone_call",  # telephony-optimized
        )

        if not streaming:
            audio_bytes = raw.read()
            audio_content = self.speech.RecognitionAudio(content=audio_bytes)
            t0 = now_ms()
            resp = self.client.recognize(config=config, audio=audio_content)
            final_ms = now_ms() - t0
            text = " ".join([alt.transcript for r in resp.results for alt in r.alternatives[:1]]).strip()
            confidence = resp.results[0].alternatives[0].confidence if resp.results else None
            dur = audio_len_secs(wav_path)
            return {"text": text, "first_token_ms": None, "final_ms": final_ms, "rtf": final_ms/1000.0/dur, "confidence": confidence, "raw": {}}

        # Streaming
        stream_config = self.speech.StreamingRecognitionConfig(
            config=config, interim_results=True, single_utterance=False
        )

        # chunked generator
        def gen():
            audio2 = load_wav_mono_pcm16(wav_path)
            for i in range(0, len(audio2), CHUNK_MS):
                chunk = audio2[i:i+CHUNK_MS]
                buf = io.BytesIO()
                chunk.export(buf, format="raw")  # raw PCM
                yield self.speech.StreamingRecognizeRequest(audio_content=buf.getvalue())

        t0 = now_ms()
        first_token_ms = None
        finals = []
        responses = self.client.streaming_recognize(stream_config, gen())
        for r in responses:
            if r.results:
                res = r.results[0]
                if res.is_final:
                    finals.append(res.alternatives[0].transcript)
                    if first_token_ms is None:
                        first_token_ms = now_ms() - t0
                else:
                    if first_token_ms is None and res.alternatives:
                        first_token_ms = now_ms() - t0  # first interim hypothesis

        final_text = " ".join(finals).strip()
        final_ms = now_ms() - t0
        dur = audio_len_secs(wav_path)
        # For streaming, confidence is per final result; use average or last one
        confidence = finals[-1].alternatives[0].confidence if finals else None
        return {"text": final_text, "first_token_ms": first_token_ms, "final_ms": final_ms, "rtf": final_ms/1000.0/dur, "confidence": confidence, "raw": {}}

class GoogleTTS(VendorTTSBase):
    name = "google"
    def __init__(self):
        from google.cloud import texttospeech
        self.tts = texttospeech.TextToSpeechClient()
        self.api = texttospeech

    def synthesize(self, text: str) -> Dict[str, Any]:
        input_text = self.api.SynthesisInput(text=text)
        # Choose a WaveNet US voice; adjust to your locale
        voice = self.api.VoiceSelectionParams(language_code="en-US", name="en-US-Wavenet-D")
        audio_config = self.api.AudioConfig(audio_encoding=self.api.AudioEncoding.MP3)

        t0 = now_ms()
        resp = self.tts.synthesize_speech(input=input_text, voice=voice, audio_config=audio_config)
        latency = now_ms() - t0
        return {"audio_bytes": resp.audio_content, "latency_ms": latency, "chars": len(text), "raw": {}}

# --- Azure ---
class AzureASR(VendorASRBase):
    name = "azure"
    def __init__(self):
        import azure.cognitiveservices.speech as speechsdk
        self.speechsdk = speechsdk
        key = os.getenv("AZURE_SPEECH_KEY")
        region = os.getenv("AZURE_SPEECH_REGION")
        self.config = speechsdk.SpeechConfig(subscription=key, region=region)
        self.config.speech_recognition_language = "en-US"

    def transcribe(self, wav_path: str, streaming: bool = True) -> Dict[str, Any]:
        speechsdk = self.speechsdk
        audio_cfg = speechsdk.audio.AudioConfig(filename=wav_path)
        recognizer = speechsdk.SpeechRecognizer(speech_config=self.config, audio_config=audio_cfg)

        final_text = []
        first_token_ms = None
        t0 = now_ms()

        def recognizing(evt):
            nonlocal first_token_ms
            if first_token_ms is None:
                first_token_ms = now_ms() - t0

        def recognized(evt):
            if evt.result.text:
                final_text.append(evt.result.text)
                # Capture confidence if available
                confidence = getattr(evt.result, 'confidence', None)

        recognizer.recognizing.connect(recognizing)
        recognizer.recognized.connect(recognized)

        recognizer.session_started.connect(lambda e: None)
        recognizer.session_stopped.connect(lambda e: None)
        recognizer.canceled.connect(lambda e: None)

        recognizer.start_continuous_recognition()
        # Wait roughly the audio duration + small buffer
        dur = audio_len_secs(wav_path)
        time.sleep(dur + 1.0)
        recognizer.stop_continuous_recognition()

        final_ms = now_ms() - t0
        # Use the last confidence if available
        confidence = confidence if 'confidence' in locals() else None
        return {"text": " ".join(final_text).strip(), "first_token_ms": first_token_ms, "final_ms": final_ms, "rtf": final_ms/1000.0/dur, "confidence": confidence, "raw": {}}

class AzureTTS(VendorTTSBase):
    name = "azure"
    def __init__(self):
        import azure.cognitiveservices.speech as speechsdk
        self.speechsdk = speechsdk
        key = os.getenv("AZURE_SPEECH_KEY")
        region = os.getenv("AZURE_SPEECH_REGION")
        self.config = speechsdk.SpeechConfig(subscription=key, region=region)
        # Choose a neural voice
        self.config.speech_synthesis_voice_name = "en-US-JennyNeural"

    def synthesize(self, text: str) -> Dict[str, Any]:
        speechsdk = self.speechsdk
        audio_out = speechsdk.audio.AudioOutputConfig(use_default_speaker=False)
        synthesizer = speechsdk.SpeechSynthesizer(speech_config=self.config, audio_config=audio_out)
        t0 = now_ms()
        result = synthesizer.speak_text_async(text).get()
        latency = now_ms() - t0
        audio = result.audio_data if hasattr(result, "audio_data") else b""
        return {"audio_bytes": audio, "latency_ms": latency, "chars": len(text), "raw": {}}

# --- Deepgram ---
class DeepgramASR(VendorASRBase):
    name = "deepgram"
    def __init__(self):
        from deepgram import DeepgramClient, PrerecordedOptions
        import os
        self.PrerecordedOptions = PrerecordedOptions
        self.client = DeepgramClient(os.getenv("DEEPGRAM_API_KEY"))

    def transcribe(self, wav_path: str, streaming: bool = True) -> Dict[str, Any]:
        from deepgram import FileSource
        t0 = now_ms()
        with open(wav_path, "rb") as f:
            source: FileSource = {"buffer": f, "mimetype": "audio/wav"}
            options = self.PrerecordedOptions(
                model="phonecall",
                smart_format=True,
                diarize=False,
                punctuate=True,
            )
            resp = self.client.transcription.prerecorded(source, options)
        final_ms = now_ms() - t0
        text = ""
        try:
            text = resp["results"]["channels"][0]["alternatives"][0]["transcript"]
        except Exception:
            pass
        dur = audio_len_secs(wav_path)
        return {"text": text.strip(), "first_token_ms": None, "final_ms": final_ms, "rtf": final_ms/1000.0/dur, "raw": {}}

# (Optional) Deepgram TTS stub if you plan to test it later
class DeepgramTTS(VendorTTSBase):
    name = "deepgram"
    def __init__(self):
        self.enabled = False
    def synthesize(self, text: str) -> Dict[str, Any]:
        raise NotImplementedError("Enable Deepgram TTS here if needed.")

# --- Fake Adapters for Free Mode ---
class FakeASR(VendorASRBase):
    def __init__(self, vendor_name):
        self.name = vendor_name

    def transcribe(self, wav_path: str, streaming: bool = True) -> Dict[str, Any]:
        import random
        dur = audio_len_secs(wav_path)
        confidence = random.uniform(0.5, 1.0)  # Fake confidence between 0.5 and 1.0
        return {
            "text": f"Fake transcription for {self.name} on {os.path.basename(wav_path)}",
            "first_token_ms": 100 if streaming else None,
            "final_ms": 500 + dur * 1000,  # fake latency
            "rtf": 0.1,
            "confidence": confidence,
            "raw": {}
        }

class FakeTTS(VendorTTSBase):
    def __init__(self, vendor_name):
        self.name = vendor_name

    def synthesize(self, text: str) -> Dict[str, Any]:
        return {
            "audio_bytes": b"fake audio data " + text.encode(),
            "latency_ms": 200,
            "chars": len(text),
            "raw": {}
        }

# -------- Runner --------
def run_asr():
    rows = []
    refs = pd.read_csv(CFG["paths"]["asr_refs_csv"])  # file,reference_text
    audio_dir = CFG["paths"]["asr_audio_dir"]

    vendor_adapters = []
    if CFG["run"]["free_mode"]:
        for vendor in CFG["vendors"]:
            if CFG["vendors"][vendor]["enable_asr"]:
                vendor_adapters.append(FakeASR(vendor))
    else:
        if CFG["vendors"]["google"]["enable_asr"]:
            try:
                vendor_adapters.append(GoogleASR())
            except Exception as e:
                print(f"[ASR] Skipping Google ASR: {e}")

    files = [os.path.join(audio_dir, f) for f in sorted(os.listdir(audio_dir)) if f.lower().endswith(".wav")]
    ref_map = {row["file"]: row["reference_text"] for _, row in refs.iterrows()}

    latency_samples = []  # Collect for p95 across all runs

    for wav in tqdm(files, desc="ASR files"):
        base = os.path.basename(wav)
        reference = ref_map.get(base, "")

        for adapter in vendor_adapters:
            try:
                dur_s = audio_len_secs(wav)
            except Exception as e:
                print(f"[ASR] Skipping file {base}: {e}")
                continue
            run_id = str(uuid.uuid4())[:8]
            try:
                res = adapter.transcribe(wav, streaming=STREAMING)
                hyp = res["text"]
                first_ms = res["first_token_ms"]
                final_ms = res["final_ms"]
                rtf = res["rtf"]

                # Collect latency for p95
                if final_ms:
                    latency_samples.append(final_ms)

                accuracy_wer = wer(reference.lower(), hyp.lower()) if reference else None
                # Cost (config-driven)
                price_per_min = CFG["vendors"][adapter.name]["asr_price_per_min_usd"]
                cost = minutes_cost(dur_s, price_per_min)

                confidence = res.get("confidence", None)
                confidence_threshold = 0.8  # Simple threshold
                high_confidence = confidence >= confidence_threshold if confidence is not None else None

                log = {
                    "vendor": adapter.name, "file": base, "duration_s": dur_s,
                    "first_token_ms": first_ms, "final_ms": final_ms, "rtf": rtf,
                    "wer": accuracy_wer, "hypothesis": hyp, "reference": reference,
                    "confidence": confidence, "high_confidence": high_confidence,
                    "cost_usd": round(cost, 6), "run_id": run_id
                }
                rows.append(log)
                save_json(log, f"asr_{adapter.name}_{base}_{run_id}")
            except Exception as e:
                rows.append({"vendor": adapter.name, "file": base, "error": str(e)})

    # Compute p95 latency
    p95_latency = np.percentile(latency_samples, 95) if latency_samples else None
    print(f"[ASR] p95 latency: {p95_latency} ms")

    df = pd.DataFrame(rows)
    out_csv = os.path.join(RESULTS_DIR, "asr_results.csv")
    df.to_csv(out_csv, index=False)
    print(f"[ASR] wrote {out_csv}")

    # Save p95 data
    p95_data = {"p95_latency_ms": p95_latency, "timestamp": time.time()}
    save_json(p95_data, "asr_p95_latency")

def run_tts():
    rows = []
    prompts_path = CFG["paths"]["tts_prompts"]
    with open(prompts_path, "r") as f:
        prompts = [ln.strip() for ln in f.readlines() if ln.strip()]

    vendor_adapters = []
    if CFG["run"]["free_mode"]:
        for vendor in CFG["vendors"]:
            if CFG["vendors"][vendor]["enable_tts"]:
                vendor_adapters.append(FakeTTS(vendor))
    else:
        if CFG["vendors"]["google"]["enable_tts"]:
            try:
                vendor_adapters.append(GoogleTTS())
            except Exception as e:
                print(f"[TTS] Skipping Google TTS: {e}")
        if CFG["vendors"]["azure"]["enable_tts"]:
            try:
                vendor_adapters.append(AzureTTS())
            except Exception as e:
                print(f"[TTS] Skipping Azure TTS: {e}")
        # if CFG["vendors"]["deepgram"]["enable_tts"]: vendor_adapters.append(DeepgramTTS())

    for text in tqdm(prompts, desc="TTS prompts"):
        for adapter in vendor_adapters:
            run_id = str(uuid.uuid4())[:8]
            try:
                res = adapter.synthesize(text)
                latency = res["latency_ms"]
                chars = res["chars"]
                # Cost
                per_million = CFG["vendors"][adapter.name]["tts_price_per_million_chars_usd"]
                cost = chars_cost(chars, per_million)

                # Save audio
                audio_bytes = res["audio_bytes"]
                out_path = os.path.join(RESULTS_DIR, f"tts_{adapter.name}_{run_id}.mp3")
                with open(out_path, "wb") as f:
                    f.write(audio_bytes)

                log = {
                    "vendor": adapter.name, "prompt": text, "chars": chars,
                    "latency_ms": latency, "cost_usd": round(cost, 6),
                    "audio_path": out_path, "run_id": run_id
                }
                rows.append(log)
                save_json(log, f"tts_{adapter.name}_{run_id}")
            except Exception as e:
                rows.append({"vendor": adapter.name, "prompt": text, "error": str(e)})

    df = pd.DataFrame(rows)
    out_csv = os.path.join(RESULTS_DIR, "tts_results.csv")
    df.to_csv(out_csv, index=False)
    print(f"[TTS] wrote {out_csv}")

if __name__ == "__main__":
    if CFG["run"]["do_asr"]:
        run_asr()
    if CFG["run"]["do_tts"]:
        run_tts()
