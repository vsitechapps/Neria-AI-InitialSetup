# EVA Monorepo

This monorepo combines the Twilio voice app and Python benchmark suite for EVA.ai.

## Structure

```
eva/
├─ README.md
├─ shared/
│  ├─ data/
│  │  └─ leads.json             # created automatically by voice server
│  └─ results/
│     ├─ asr_results.csv
│     ├─ tts_results.csv
│     └─ live_asr.csv           # (optional) for live-call metrics later
│
├─ services/
│  └─ voice-server/             # ⬅ Twilio app (Node.js)
│     ├─ package.json
│     ├─ server.js
│     ├─ .gitignore
│     └─ public/
│        ├─ voice.html
│        └─ style.css
│
└─ tools/
   └─ benchmark/                # ⬅ Python benchmarking suite
      ├─ requirements.txt
      ├─ eva_benchmark.py
      ├─ main.py
      ├─ config.yaml
      └─ data/
         ├─ asr/
         │  ├─ audio/
         │  └─ refs.csv
         └─ tts/
            ├─ tts-prompts.txt
            └─ generated/
```

## Running

### Voice Server

```bash
cd services/voice-server
npm install
npm run dev  # http://localhost:3978
# For Twilio: ngrok http 3978
```

### Benchmark Suite

```bash
cd tools/benchmark
python -m venv .venv
.venv\Scripts\activate  # Windows
pip install -r requirements.txt
python main.py --phase all
