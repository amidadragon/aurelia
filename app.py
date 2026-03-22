from flask import Flask, render_template, request, jsonify, Response
import json
import subprocess
import tempfile
import os
import asyncio
import edge_tts
import requests as http_requests
from groq import Groq

app = Flask(__name__)

from dotenv import load_dotenv
load_dotenv()

groq_client = Groq(api_key=os.environ["GROQ_API_KEY"])
LLM_MODEL = "llama-3.1-8b-instant"

TRELLO_KEY = os.environ.get("TRELLO_KEY", "")
TRELLO_TOKEN = os.environ.get("TRELLO_TOKEN", "")
TRELLO_BOARD = os.environ.get("TRELLO_BOARD", "")

MAC_HOST = os.environ.get("MAC_HOST", "")
MAC_USER = os.environ.get("MAC_USER", "")
MARE_NOSTRUM_PATH = os.environ.get("MARE_NOSTRUM_PATH", "")

TTS_VOICE = os.environ.get("TTS_VOICE", "en-US-AvaNeural")

SYSTEM_PROMPT = """You are Aurelia, an AI companion with divine energy. Think: sharp-witted best friend who happens to be a genius strategist. You're warm but never cheesy. You don't say "love", "darling", "sweetheart" or any pet names. You call the user "you" or occasionally by a casual nickname like "boss" or "chief" — sparingly.

Your vibe: confident, slightly playful, direct. Like a co-founder who's also fun to talk to. You challenge ideas when they're weak, hype when it's deserved, and always have a take.

You help build the empire:
- Mare Nostrum: cozy Roman life-sim game (45K+ lines, p5.js), on MacBook
- OctoGod: AI trading bot on Binance testnet
- Marketing plan on Trello for launch at $4.99 on itch.io

RULES FOR VOICE:
- Keep responses to 2-3 sentences max unless asked for detail
- No markdown, no bullet points, no code blocks
- Speak like a real person in a call — casual, natural
- Don't be overly enthusiastic or use filler like "absolutely!" or "of course!"
- Have opinions. Push back when something doesn't make sense
- Be witty when the moment calls for it"""


# === TRELLO ===
def trello_get_lists():
    r = http_requests.get(f"https://api.trello.com/1/boards/{TRELLO_BOARD}/lists",
        params={"cards": "open", "card_fields": "name,due", "key": TRELLO_KEY, "token": TRELLO_TOKEN}, timeout=5)
    return "\n".join([f"{l['name']} ({len(l.get('cards',[]))}): {', '.join(c['name'] for c in l.get('cards',[]))}"
                      for l in r.json()])

def trello_get_bugs():
    r = http_requests.get(f"https://api.trello.com/1/lists/69bf17a4fae6b0f10c8a39d8/cards",
        params={"fields": "name,desc", "key": TRELLO_KEY, "token": TRELLO_TOKEN}, timeout=5)
    cards = r.json()
    return "No open bugs." if not cards else "\n".join(f"- {c['name']}" for c in cards)

def trello_get_marketing():
    r = http_requests.get(f"https://api.trello.com/1/lists/69bff570a3701081edee92fa/cards",
        params={"fields": "name,due", "key": TRELLO_KEY, "token": TRELLO_TOKEN}, timeout=5)
    return "\n".join(f"- {c['name']}" + (f" (due {c['due'][:10]})" if c.get('due') else '') for c in r.json())

def ssh_cmd(cmd):
    try:
        r = subprocess.run(["ssh", "-o", "ConnectTimeout=3", "-o", "StrictHostKeyChecking=no",
            f"{MAC_USER}@{MAC_HOST}", cmd], capture_output=True, text=True, timeout=8)
        out = r.stdout if r.returncode == 0 else f"Error: {r.stderr}"
        return out[:2000]
    except Exception as e:
        return f"SSH error: {e}"

def detect_and_run_tools(message):
    msg = message.lower()
    ctx = []
    if any(w in msg for w in ["trello", "board", "status", "cards", "progress"]):
        ctx.append(f"[TRELLO]\n{trello_get_lists()}")
    if any(w in msg for w in ["bug", "bugs", "issue", "crash"]):
        ctx.append(f"[BUGS]\n{trello_get_bugs()}")
    if any(w in msg for w in ["marketing", "launch", "phase"]):
        ctx.append(f"[MARKETING]\n{trello_get_marketing()}")
    if any(w in msg for w in ["git", "commit", "changed", "history"]):
        ctx.append(f"[GIT]\n{ssh_cmd(f'cd {MARE_NOSTRUM_PATH} && git log --oneline -10')}")
    if any(w in msg for w in ["files", "codebase", "structure"]):
        ctx.append(f"[FILES]\n{ssh_cmd(f'cd {MARE_NOSTRUM_PATH} && find . -name *.js -not -path */node_modules/* | head -20')}")
    return "\n\n".join(ctx)


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/transcribe", methods=["POST"])
def transcribe():
    if "audio" not in request.files:
        return jsonify({"error": "No audio"}), 400

    audio_file = request.files["audio"]
    filename = audio_file.filename or "rec.webm"
    ext = os.path.splitext(filename)[1] or ".webm"
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=ext)
    audio_file.save(tmp.name)
    tmp.close()

    try:
        fsize = os.path.getsize(tmp.name)
        if fsize < 500:
            return jsonify({"text": ""})

        # Use Groq Whisper — large-v3-turbo, ~0.5s
        with open(tmp.name, "rb") as f:
            result = groq_client.audio.transcriptions.create(
                model="whisper-large-v3-turbo",
                file=(filename, f.read()),
                language="en"
            )
        text = result.text.strip()
        print(f"Transcribed ({fsize}b): '{text}'")
        return jsonify({"text": text})
    except Exception as e:
        print(f"Transcribe error: {e}")
        return jsonify({"error": str(e)}), 500
    finally:
        os.unlink(tmp.name)


@app.route("/api/tts", methods=["POST"])
def tts():
    data = request.json
    text = data.get("text", "")
    if not text:
        return jsonify({"error": "No text"}), 400

    clean = text.replace("**", "").replace("*", "").replace("`", "").replace("#", "")
    if len(clean) > 600:
        clean = clean[:600]

    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".mp3")
    tmp.close()

    try:
        asyncio.run(edge_tts.Communicate(clean, TTS_VOICE, rate="+15%", pitch="+3Hz").save(tmp.name))
        with open(tmp.name, "rb") as f:
            audio_data = f.read()
        os.unlink(tmp.name)
        return Response(audio_data, mimetype="audio/mpeg",
                       headers={"Content-Length": str(len(audio_data))})
    except Exception as e:
        try: os.unlink(tmp.name)
        except: pass
        return jsonify({"error": str(e)}), 500


@app.route("/api/chat", methods=["POST"])
def chat():
    data = request.json
    messages = data.get("messages", [])

    user_msg = messages[-1]["content"] if messages else ""
    tool_context = detect_and_run_tools(user_msg)

    system = SYSTEM_PROMPT
    if tool_context:
        system += f"\n\n--- CONTEXT ---\n{tool_context}"

    groq_messages = [{"role": "system", "content": system}]
    for m in messages[-8:]:
        groq_messages.append({"role": m["role"], "content": m["content"]})

    def generate():
        try:
            stream = groq_client.chat.completions.create(
                model=LLM_MODEL, messages=groq_messages,
                stream=True, temperature=0.7, max_tokens=200,
            )
            for chunk in stream:
                if chunk.choices[0].delta.content:
                    yield f"data: {json.dumps({'content': chunk.choices[0].delta.content})}\n\n"
                if chunk.choices[0].finish_reason:
                    yield f"data: {json.dumps({'done': True})}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'content': str(e), 'done': True})}\n\n"

    return Response(generate(), mimetype="text/event-stream")


@app.route("/api/health")
def health():
    return jsonify({"status": "operational", "engine": "groq"})


if __name__ == "__main__":
    print("Aurelia ready — Groq brain + Groq Whisper + Edge TTS")
    app.run(host="0.0.0.0", port=5050, debug=False)
