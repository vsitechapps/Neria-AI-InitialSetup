const express = require("express");
const bodyParser = require("body-parser");
const path = require("path");
const fs = require("fs").promises;
const { twiml: TwiML } = require("twilio");
const WebSocket = require("ws");

const app = express();
app.use(bodyParser.json());
app.use(bodyParser.urlencoded({ extended: false }));
app.use(express.static(path.join(__dirname, "public"))); // serves voice.html

// WebSocket server for real-time ASR/TTS
const wss = new WebSocket.Server({ noServer: true });
wss.on('connection', (ws) => {
  console.log('WebSocket client connected');
  ws.on('message', (message) => {
    // Handle real-time audio data from browser
    // Forward to FastAPI server for processing
    // This is a placeholder for integration
  });
  ws.on('close', () => console.log('WebSocket client disconnected'));
});

// ---------- TTS endpoint (proxy to FastAPI) ----------
app.post('/api/tts', async (req, res) => {
  const { text } = req.body || {};
  if (!text) return res.status(400).json({ error: 'Missing text' });

  try {
    // Proxy to FastAPI TTS endpoint
    const fastApiUrl = process.env.FASTAPI_URL || 'http://localhost:8000';
    const response = await fetch(`${fastApiUrl}/tts?text=${encodeURIComponent(text)}`);
    if (!response.ok) throw new Error('TTS request failed');
    const audioBuffer = await response.arrayBuffer();
    res.setHeader('Content-Type', 'audio/mpeg');
    res.send(Buffer.from(audioBuffer));
  } catch (error) {
    console.error('TTS proxy error:', error);
    res.status(500).json({ error: 'TTS failed' });
  }
});

// ---------- Browser API ----------
app.use('/api', (req, res, next) => {
  res.header('Access-Control-Allow-Origin', '*');
  res.header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS');
  res.header('Access-Control-Allow-Headers', 'Content-Type');
  if (req.method === 'OPTIONS') return res.sendStatus(200);
  next();
});

// NOTE: return only a hint on load; DO NOT greet yet
app.get('/api/greeting', (_req, res) => {
  res.json({ hint: START_HINT });
});

app.post('/api/reset-session', async (req, res) => {
  const sessionId = String(req.body?.sessionId || '');
  if (!sessionId) return res.status(400).json({ ok: false, error: 'Missing sessionId' });
  sessions.delete(sessionId);
  return res.json({ ok: true });
});

app.post('/api/voice-chat', async (req, res) => {
  const { text, sessionId } = req.body || {};
  if (!text || !sessionId) return res.status(400).json({ error: 'Missing text or sessionId' });

  const sess = ensureSession(sessionId);
  const speech = String(text).trim();

  let nextReply = '';

  // ---- STEP -1: Wait for greeting first ----
  if (sess.step === -1) {
    if (isGreeting(speech)) {
      // greet now, do not advance step yet; ask for name
      sess.step = 0; // move to name stage
      nextReply = `${GREETING} ${PROMPTS[0]}`;
      return res.json({ reply: nextReply });
    } else {
      return res.json({ reply: START_HINT });
    }
  }

  // ---- Regular flow after greeting ----
  switch (sess.step) {
    case 0: { // NAME
      const name = normalizeName(speech);
      if (!name || name.split(/\s+/).length < 2) {
        nextReply = "Thanks! Please say your first and last name together.";
        break;
      }
      sess.values.name = capitalizeName(name);
      sess.step = 1;
      nextReply = PROMPTS[1];
      break;
    }

    case 1: { // EMAIL
      const normalized = normalizeEmail(speech);
      if (!emailLooksValid(normalized)) {
        nextReply = 'Please provide a valid email address, for example "jane at example dot com".';
        break;
      }
      sess.values.email = normalized;
      sess.step = 2;
      nextReply = PROMPTS[2];
      break;
    }

    case 2:
      sess.values.services = speech || "unspecified";
      sess.step = 3; nextReply = PROMPTS[3]; break;

    case 3:
      sess.values.appointmentDay = speech || "no preference";
      sess.step = 4; nextReply = PROMPTS[4]; break;

    case 4:
      sess.values.appointmentDate = speech || "unspecified";
      sess.step = 5; nextReply = PROMPTS[5]; break;

    case 5:
      sess.values.appointmentTimeWindow = speech || "unspecified";
      sess.step = 6; nextReply = PROMPTS[6]; break;

    case 6:
      sess.values.timezone = speech || "unspecified";
      sess.step = 7; nextReply = PROMPTS[7]; break;

    case 7:
      sess.values.contactPreference = (speech || "unspecified").toLowerCase();
      sess.step = 8; nextReply = PROMPTS[8]; break;

    case 8:
      sess.values.phone = normalizePhone(speech);
      sess.step = 9; nextReply = PROMPTS[9]; break;

    case 9: {
      sess.values.notes = /^(no|none|nope)$/i.test(speech) ? "" : (speech || "");
      const v = sess.values;
      await saveLead({ source: "browser", sessionId, ...v });
      sessions.delete(sessionId);
      nextReply =
        `Thank you. I captured the following. Name: ${v.name}. Email: ${v.email}. Services: ${v.services}. ` +
        `Preferred day: ${v.appointmentDay}. Preferred date: ${v.appointmentDate}. Available hours: ${v.appointmentTimeWindow}. ` +
        `Timezone: ${v.timezone}. Contact preference: ${v.contactPreference}. Phone: ${v.phone || "n/a"}. ` +
        `Notes: ${v.notes || "n/a"}. Goodbye.`;
      break;
    }

    default:
      // Safety: if something goes odd, reset to pre-greet state
      resetSessionState(sess);
      nextReply = START_HINT;
  }

  res.json({ reply: nextReply });
});

// ---------- Twilio Voice (same behavior: wait for greeting first) ----------
app.get("/twilio/voice", (_req, res) => {
  const vr = new TwiML.VoiceResponse();
  // Do NOT greet yet; instruct caller to say hi/hello
  const g = vr.gather({
    input: "speech",
    action: "/twilio/handle",
    method: "POST",
    language: "en-US",
    speechTimeout: "auto"
  });
  g.say({ voice: "alice", language: "en-US" }, START_HINT);
  res.type("text/xml").send(vr.toString());
});

app.post("/twilio/handle", async (req, res) => {
  const callSid = String(req.body?.CallSid || "");
  const speech = String(req.body?.SpeechResult || "").trim();
  const sess = ensureSession(callSid);

  let nextReply = '';

  if (sess.step === -1) {
    const vr = new TwiML.VoiceResponse();
    if (isGreeting(speech)) {
      sess.step = 0;
      const g = vr.gather({
        input: "speech",
        action: "/twilio/handle",
        method: "POST",
        language: "en-US",
        speechTimeout: "auto"
      });
      g.say({ voice: "alice", language: "en-US" }, `${GREETING} ${PROMPTS[0]}`);
      return res.type("text/xml").send(vr.toString());
    } else {
      const g = new TwiML.VoiceResponse().gather({
        input: "speech",
        action: "/twilio/handle",
        method: "POST",
        language: "en-US",
        speechTimeout: "auto"
      });
      g.say({ voice: "alice", language: "en-US" }, START_HINT);
      return res.type("text/xml").send(g.toString());
    }
  }

  switch (sess.step) {
    case 0: {
      const name = normalizeName(speech);
      if (!name || name.split(/\s+/).length < 2) { nextReply = "Thanks! Please say your first and last name together."; break; }
      sess.values.name = capitalizeName(name); sess.step = 1; nextReply = PROMPTS[1]; break;
    }
    case 1: {
      const normalized = normalizeEmail(speech);
      if (!emailLooksValid(normalized)) { nextReply = 'Please provide a valid email address, for example "jane at example dot com".'; break; }
      sess.values.email = normalized; sess.step = 2; nextReply = PROMPTS[2]; break;
    }
    case 2: sess.values.services = speech || "unspecified"; sess.step = 3; nextReply = PROMPTS[3]; break;
    case 3: sess.values.appointmentDay = speech || "no preference"; sess.step = 4; nextReply = PROMPTS[4]; break;
    case 4: sess.values.appointmentDate = speech || "unspecified"; sess.step = 5; nextReply = PROMPTS[5]; break;
    case 5: sess.values.appointmentTimeWindow = speech || "unspecified"; sess.step = 6; nextReply = PROMPTS[6]; break;
    case 6: sess.values.timezone = speech || "unspecified"; sess.step = 7; nextReply = PROMPTS[7]; break;
    case 7: sess.values.contactPreference = (speech || "unspecified").toLowerCase(); sess.step = 8; nextReply = PROMPTS[8]; break;
    case 8: sess.values.phone = normalizePhone(speech); sess.step = 9; nextReply = PROMPTS[9]; break;
    case 9: {
      sess.values.notes = /^(no|none|nope)$/i.test(speech) ? "" : (speech || "");
      const v = sess.values; await saveLead({ source: "twilio", callSid, ...v }); sessions.delete(callSid);
      nextReply =
        `Thank you. I captured the following. Name: ${v.name}. Email: ${v.email}. Services: ${v.services}. ` +
        `Preferred day: ${v.appointmentDay}. Preferred date: ${v.appointmentDate}. Available hours: ${v.appointmentTimeWindow}. ` +
        `Timezone: ${v.timezone}. Contact preference: ${v.contactPreference}. Phone: ${v.phone || "n/a"}. ` +
        `Notes: ${v.notes || "n/a"}. Goodbye.`;
      break;
    }
    default:
      resetSessionState(sess);
      nextReply = START_HINT;
  }

  const vr = new TwiML.VoiceResponse();
  const g = vr.gather({
    input: "speech",
    action: "/twilio/handle",
    method: "POST",
    language: "en-US",
    speechTimeout: "auto"
  });
  g.say({ voice: "alice", language: "en-US" }, nextReply);
  res.type("text/xml").send(vr.toString());
});

// ---------- Shared text ----------
const GREETING   = "Hi, I'm Neria from VSI Technologies. I'll help you schedule your appointment today.";
const START_HINT = "Say hi or hello to start.";
const PROMPTS = [
  "Great - can I please have your first and last name?",
  "Thanks! What's the best email to reach you?",
  "Which services are you interested in?",
  "Do you have a preferred day of the week for the appointment?",
  "What date or dates work for you?",
  "What hours are you available on those days?",
  "What timezone are you in? (for example, Eastern Time, Pacific Time, or GMT+1)",
  "How do you prefer we contact you? (email, phone, or text)",
  "What phone number should we use? You can say 'skip' to leave it blank.",
  "Any additional notes you'd like us to know? You can say 'no' to skip."
];

// ---------- Sessions & data ----------
const sessions = new Map();
function ensureSession(id) {
  if (!sessions.has(id)) sessions.set(id, makeNewSession());
  return sessions.get(id);
}
function makeNewSession() { return { step: -1, values: {} }; } // -1 = pre-greeting
function resetSessionState(sess) { sess.step = -1; sess.values = {}; }

const DATA_ROOT = path.resolve(__dirname, "../../shared");
const DATA_DIR = path.join(DATA_ROOT, "data");
const LEADS_PATH = path.join(DATA_DIR, "leads.json");

async function ensureDataFile() {
  await fs.mkdir(DATA_DIR, { recursive: true }).catch(() => {});
  try { await fs.access(LEADS_PATH); } catch { await fs.writeFile(LEADS_PATH, "[]", "utf-8"); }
}
async function saveLead(lead) {
  await ensureDataFile();
  let raw = "[]";
  try { raw = await fs.readFile(LEADS_PATH, "utf-8"); } catch {}
  let arr = [];
  try { arr = JSON.parse(raw || "[]"); } catch { arr = []; }
  arr.push({ ...lead, createdAt: new Date().toISOString() });
  await fs.writeFile(LEADS_PATH, JSON.stringify(arr, null, 2), "utf-8");
}

// ---------- Normalization utils ----------
function isGreeting(s) { return /^\s*(hi|hello|hey)\b/i.test(String(s)); }

function normalizeName(s) {
  let t = String(s || '').trim();
  t = t.replace(/^(it'?s|this is|i am|i'm|my name is|name is)\s+/i, '');
  t = t.replace(/[.,;:!?]+$/g, '');
  return t;
}
function capitalizeName(name) {
  return name.split(/\s+/).map(w => w.charAt(0).toUpperCase() + w.slice(1).toLowerCase()).join(' ');
}

// --- permanent email/phone fixes ---
function emailLooksValid(email) {
  if (typeof email !== 'string') return false;
  const e = email.toLowerCase();
  if ((e.match(/@/g) || []).length !== 1) return false;
  const [local, domain] = e.split('@');
  if (!local || local.length > 64) return false;
  if (!/^[a-z0-9!#$%&'*+/=?^_`{|}~.-]+$/i.test(local)) return false;
  if (local.startsWith('.') || local.endsWith('.') || local.includes('..')) return false;
  if (!domain || domain.length > 255) return false;
  const labels = domain.split('.');
  if (labels.length < 2) return false;
  if (!labels.every(l => /^[a-z0-9-]{1,63}$/i.test(l) && !l.startsWith('-') && !l.endsWith('-'))) return false;
  const tld = labels[labels.length - 1];
  return /^[a-z]{2,63}$/i.test(tld);
}
function normalizeEmail(input) {
  let e = String(input || "").trim().toLowerCase();
  e = e.replace(/^(it'?s|it is|this is|my email( address)? is|the email( address)? is|reach me at|you can (email|reach) me at|email (is|me at)|best email (is|would be)|contact me at)\s+/i, '');
  e = e
    .replace(/\bat sign\b/gi, '@')
    .replace(/\bat\b/gi, '@')
    .replace(/\badd\b/gi, '@') // common mishearing
    .replace(/\b(dot|period)\b/gi, '.')
    .replace(/\bunderscore\b/gi, '_')
    .replace(/\b(dash|hyphen|minus)\b/gi, '-')
    .replace(/\bplus(\s+sign)?\b/gi, '+');
  e = e.replace(/\s+/g, '').replace(/[.,;:!?]+$/g, '');
  e = e.replace(/\.{2,}/g, '.').replace(/\.@/g, '@').replace(/@\.*/g, '@');
  const ats = (e.match(/@/g) || []).length;
  if (ats > 1) {
    const last = e.lastIndexOf('@');
    e = e.slice(0, last).replace(/@/g, 'at') + e.slice(last);
  }
  return e;
}
function normalizePhone(phone) {
  const d = String(phone).replace(/\D/g, '');
  if (d.length === 10) return `(${d.slice(0,3)}) ${d.slice(3,6)}-${d.slice(6)}`;
  if (d.length === 11 && d.startsWith('1')) return `+1 (${d.slice(1,4)}) ${d.slice(4,7)}-${d.slice(7)}`;
  return phone;
}

// ---------- Downloads ----------
// Serve downloads page
app.get('/downloads', async (_req, res) => {
  try {
    const resultsDir = path.join(__dirname, '../../shared/results');
    const files = await fs.readdir(resultsDir);
    const mp3Files = files.filter(file => file.endsWith('.mp3')).sort();
    res.send(`
      <!DOCTYPE html>
      <html lang="en">
      <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>MP3 Downloads</title>
        <link rel="stylesheet" href="style.css">
      </head>
      <body>
        <div class="container">
          <h1>MP3 Downloads</h1>
          <p>Download generated TTS audio files:</p>
          <ul>
            ${mp3Files.map(file => `<li><a href="/download/${file}" download>${file}</a></li>`).join('')}
          </ul>
          <a href="voice.html">Back to Voice Demo</a>
        </div>
      </body>
      </html>
    `);
  } catch (error) {
    res.status(500).send('Error loading downloads');
  }
});

// Download individual MP3 file
app.get('/download/:filename', async (req, res) => {
  const filename = req.params.filename;
  if (!filename.endsWith('.mp3')) {
    return res.status(400).send('Invalid file type');
  }
  const filePath = path.join(__dirname, '../../shared/results', filename);
  try {
    await fs.access(filePath);
    res.download(filePath);
  } catch (error) {
    res.status(404).send('File not found');
  }
});

// Health endpoint
app.get("/ping", (_req, res) => res.json({ ok: true }));

// Upgrade HTTP to WebSocket
const PORT = process.env.PORT || 3978;
app.server = app.listen(PORT, () => {
  console.log(`✅ Server running at http://localhost:${PORT}`);
  console.log(`💬 Open browser demo: http://localhost:${PORT}/voice.html`);
});
app.server.on('upgrade', (request, socket, head) => {
  wss.handleUpgrade(request, socket, head, (ws) => {
    wss.emit('connection', ws, request);
  });
});
