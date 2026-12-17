import os, json, base64, uuid, threading, random
from fastapi import FastAPI, HTTPException, Header
from fastapi.responses import FileResponse
from pydantic import BaseModel
from playwright.sync_api import sync_playwright

PASSWORD = os.getenv("APP_PASSWORD", "")
app = FastAPI()
jobs = {}

def pause(page, a=300, b=900):
    page.wait_for_timeout(random.randint(a, b))

def run_job(jid, steps):
    job = jobs[jid]
    try:
        with sync_playwright() as p:
            job["now"] = "Starting browser..."
            b = p.chromium.launch(args=["--no-sandbox"])
            job["now"] = "Browser ready"
            ctx = b.new_context(viewport={"width": 1100, "height": 750}, **sess_kw(next((x.get("name", "") for x in steps if x.get("do") == "session"), "")))
            page = ctx.new_page()
            page.route("**/*", lambda r: r.abort() if r.request.resource_type in ("image","media","font") else r.continue_())
            for i, s in enumerate(steps):
                if job.get("stop"):
                    job["status"] = "stopped"; break
                do = s.get("do")
                job["log"].append(f"{i+1}. {json.dumps(s)}")
                job["now"] = f"Step {i+1}/{len(steps)}: {s.get('do')}"
                try:
                    if do == "goto": page.goto(s["url"], timeout=45000, wait_until="domcontentloaded")
                    elif do == "click":
                        if "x" in s: page.mouse.click(s["x"], s["y"])
                        else: page.click(s["selector"], timeout=10000)
                    elif do == "type":
                        page.click(s["selector"], timeout=10000)
                        page.keyboard.type(s["text"], delay=random.randint(60, 140))
                        if s.get("enter"): page.keyboard.press("Enter")
                    elif do == "keys":
                        page.keyboard.type(s["text"], delay=80)
                        if s.get("enter"): page.keyboard.press("Enter")
                    elif do == "html":
                        job["data"][s.get("name","html")] = [page.locator(s["selector"]).first.inner_html(timeout=10000)[:3000]]
                    elif do == "waitfor":
                        page.wait_for_selector(s["selector"], timeout=int(s.get("ms", 90000)))
                    elif do == "images": page.unroute("**/*")
                    elif do == "session":
                        pass
                    elif do == "wait": page.wait_for_timeout(int(s.get("ms", 1000)))
                    elif do == "scroll": page.mouse.wheel(0, s.get("amount", 700))
                    elif do == "back": page.go_back()
                    elif do == "extract":
                        loc = page.locator(s["selector"])
                        vals = loc.all_inner_texts() if s.get("all") else [loc.first.inner_text(timeout=10000)]
                        job["data"][s.get("name", f"step{i+1}")] = vals
                    elif do == "screenshot":
                        job["screenshot"] = base64.b64encode(page.screenshot()).decode()
                    else:
                        job["log"].append(f"  unknown action: {do}")
                    if s.get("human"): pause(page)
                except Exception as e:
                    job["log"].append(f"  FAILED: {str(e)[:150]}")
                    if not s.get("continue"):
                        job["status"] = "error"; break
            else:
                job["status"] = "done"
            job["screenshot"] = base64.b64encode(page.screenshot()).decode()
            b.close()
    except Exception as e:
        job["status"] = "error"; job["log"].append(str(e)[:300])

def auth(pw):
    if PASSWORD and pw != PASSWORD:
        raise HTTPException(401, "Wrong password")

class Script(BaseModel):
    steps: list

@app.post("/api/run")
def run(s: Script, x_password: str = Header("")):
    auth(x_password)
    jid = uuid.uuid4().hex[:8]
    jobs[jid] = {"status": "running", "log": [], "data": {}, "screenshot": ""}
    threading.Thread(target=run_job, args=(jid, s.steps), daemon=True).start()
    return {"id": jid}

@app.get("/api/job/{jid}")
def job(jid: str, x_password: str = Header("")):
    auth(x_password)
    if jid not in jobs: raise HTTPException(404)
    return jobs[jid]

@app.post("/api/stop/{jid}")
def stop(jid: str, x_password: str = Header("")):
    auth(x_password)
    if jid in jobs: jobs[jid]["stop"] = True
    return {"ok": True}

@app.get("/")
def index():
    return FileResponse("static/index.html")

class Chat(BaseModel):
    message: str

@app.post("/api/chat")
def chat(c: Chat, x_password: str = Header("")):
    auth(x_password)
    msg = c.message.replace("\n", " ")[:500]
    steps = [
        {"do": "goto", "url": "https://gemini.google.com/app"},
        {"do": "wait", "ms": 8000},
        {"do": "click", "x": 570, "y": 715},
        {"do": "wait", "ms": 1500},
        {"do": "keys", "text": msg},
        {"do": "keys", "text": "", "enter": True},
        {"do": "waitfor", "selector": "message-content", "ms": 100000, "continue": True},
        {"do": "wait", "ms": 15000},
        {"do": "screenshot"},
        {"do": "extract", "selector": "message-content", "all": True, "name": "gemini_reply", "continue": True},
        {"do": "extract", "selector": "body", "name": "page_text", "continue": True},
    ]
    jid = uuid.uuid4().hex[:8]
    jobs[jid] = {"status": "running", "log": [], "data": {}, "screenshot": ""}
    threading.Thread(target=run_job, args=(jid, steps), daemon=True).start()
    return {"id": jid}

@app.get("/chat")
def chat_page():
    return FileResponse("static/chat.html")

import urllib.request, re
OR_KEY = os.getenv("OPENROUTER_API_KEY", "")
OR_MODEL = os.getenv("OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free")
AGENT_SYS = """You control a real web browser to finish the user's task.
Each turn you get the URL and a list of interactive elements with ids.
Reply with ONE JSON object only, no other text:
{"action":"goto","url":"https://..."}
{"action":"click","id":3}
{"action":"type","id":5,"text":"...","enter":true}
{"action":"scroll","amount":700}
{"action":"back"}
{"action":"done","result":"final answer"}
Never pay, delete, or send messages unless the task clearly says so."""
AJS = """() => {
  let n = 0; const out = [];
  document.querySelectorAll('a,button,input,textarea,select,[role=button]').forEach(e => {
    const r = e.getBoundingClientRect();
    if (r.width < 2 || r.height < 2 || r.bottom < 0 || r.top > innerHeight) return;
    e.setAttribute('data-aid', n);
    out.push({id: n, tag: e.tagName.toLowerCase(),
      text: (e.innerText || e.value || e.placeholder || e.getAttribute('aria-label') || '').trim().slice(0, 60)});
    n++;
  });
  return out.slice(0, 60);
}"""

def llm(msgs):
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=json.dumps({"model": OR_MODEL, "messages": msgs, "max_tokens": 300}).encode(),
        headers={"Authorization": "Bearer " + OR_KEY, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.loads(r.read())["choices"][0]["message"]["content"]

def run_agent(jid, task):
    job = jobs[jid]
    try:
        with sync_playwright() as p:
            job["now"] = "Starting browser..."
            b = p.chromium.launch(args=["--no-sandbox"])
            job["now"] = "Browser ready"
            page = b.new_context(viewport={"width": 1100, "height": 750}).new_page()
            page.route("**/*", lambda r: r.abort() if r.request.resource_type in ("image", "media", "font") else r.continue_())
            hist = []
            for step in range(15):
                if job.get("stop"):
                    job["status"] = "stopped"; break
                els = page.evaluate(AJS) if page.url != "about:blank" else []
                hist.append({"role": "user", "content": f"Task: {task}\nURL: {page.url}\nElements: {json.dumps(els)}"})
                job["now"] = f"Step {step+1}: asking AI..."
                text = llm([{"role": "system", "content": AGENT_SYS}] + hist[-6:])
                hist.append({"role": "assistant", "content": text})
                try:
                    a = json.loads(re.search(r"\{.*\}", text, re.S).group(0))
                except Exception:
                    job["log"].append("Bad reply, retrying"); continue
                job["log"].append(json.dumps(a))
                act = a.get("action")
                job["now"] = f"Step {step+1}: {json.dumps(a)[:80]}"
                try:
                    if act == "goto": page.goto(a["url"], timeout=45000, wait_until="domcontentloaded")
                    elif act == "click": page.click(f'[data-aid="{a["id"]}"]', timeout=8000)
                    elif act == "type":
                        page.fill(f'[data-aid="{a["id"]}"]', a["text"], timeout=8000)
                        if a.get("enter"): page.keyboard.press("Enter")
                    elif act == "scroll": page.mouse.wheel(0, a.get("amount", 700))
                    elif act == "back": page.go_back()
                    elif act == "done":
                        job["data"]["result"] = a.get("result"); job["status"] = "done"
                        job["screenshot"] = base64.b64encode(page.screenshot()).decode(); break
                    page.wait_for_timeout(1500)
                except Exception as e:
                    job["log"].append("Action failed: " + str(e)[:120])
                job["screenshot"] = base64.b64encode(page.screenshot()).decode()
            else:
                job["status"] = "max_steps"
            b.close()
    except Exception as e:
        job["status"] = "error"; job["log"].append(str(e)[:300])

class AgentTask(BaseModel):
    task: str

@app.post("/api/agent")
def agent(t: AgentTask, x_password: str = Header("")):
    auth(x_password)
    if not OR_KEY:
        raise HTTPException(400, "OPENROUTER_API_KEY not set")
    jid = uuid.uuid4().hex[:8]
    jobs[jid] = {"status": "running", "log": [], "data": {}, "screenshot": ""}
    threading.Thread(target=run_agent, args=(jid, t.task), daemon=True).start()
    return {"id": jid}

@app.get("/agent")
def agent_page():
    return FileResponse("static/agent.html")

import time, urllib.error
OR_KEY = os.getenv("GEMINI_API_KEY", "") or OR_KEY
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-flash-latest")

def llm(msgs):
    system = msgs[0]["content"]
    contents = []
    for m in msgs[1:]:
        role = "user" if m["role"] == "user" else "model"
        if not contents and role == "model":
            continue
        contents.append({"role": role, "parts": [{"text": m["content"]}]})
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": contents,
        "generationConfig": {"maxOutputTokens": 400, "responseMimeType": "application/json"},
    }
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
    for attempt in range(4):
        req = urllib.request.Request(url, data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "x-goog-api-key": OR_KEY})
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.loads(r.read())["candidates"][0]["content"]["parts"][0]["text"]
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 3:
                time.sleep(10 * (attempt + 1)); continue
            raise

@app.get("/image")
def image_page():
    return FileResponse("static/image.html")

import urllib.request, urllib.error

class GImgReq(BaseModel):
    prompt: str

@app.post("/api/geminiimage")
def gemini_image(t: GImgReq, x_password: str = Header("")):
    auth(x_password)
    key = os.getenv("GEMINI_API_KEY", "")
    model = os.getenv("GEMINI_IMAGE_MODEL", "gemini-2.5-flash-image")
    if not key:
        raise HTTPException(400, "GEMINI_API_KEY not set")
    body = {"contents": [{"parts": [{"text": t.prompt[:1000]}]}],
            "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]}}
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "x-goog-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            data = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise HTTPException(502, e.read().decode()[:300])
    for part in data["candidates"][0]["content"]["parts"]:
        inline = part.get("inlineData") or part.get("inline_data")
        if inline:
            return {"image": inline["data"], "mime": inline.get("mimeType") or inline.get("mime_type", "image/png")}
    raise HTTPException(502, "No image returned: " + json.dumps(data)[:300])

import queue, time
DQ = queue.Queue()
DEEP_STARTED = []
BLOCK = ("googletagmanager", "google-analytics", "doubleclick", "googlesyndication", "adservice",
         "facebook.net", "hotjar", "clarity.ms", "pagead", "taboola", "outbrain",
         "amazon-adsystem", "criteo", "scorecardresearch")
FIND_IMG = """() => [...document.images].filter(i => {
  const r = i.getBoundingClientRect();
  return i.complete && i.naturalWidth >= 400 && r.width >= 250 && r.height >= 250 && i.offsetParent !== null
    && !/\\/static\\/|thumb|showcase|loading\\.svg/.test(i.src);
}).map(i => i.src)"""

def deep_route(route):
    req = route.request
    u = req.url
    if req.resource_type in ("font", "media") or any(b in u for b in BLOCK) or ("deepai.org/static/" in u and req.resource_type == "image"):
        return route.abort()
    return route.continue_()

def deep_setup(browser):
    ctx = browser.new_context(viewport={"width": 1000, "height": 800}, **sess_kw("deepai"))
    page = ctx.new_page()
    page.route("**/*", deep_route)
    page.goto("https://deepai.org/machine-learning-model/text2img", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_selector("textarea", state="visible", timeout=45000)
    page.wait_for_timeout(1500)
    return ctx, page

def deep_gen(page, prompt, job):
    job["now"] = "Typing prompt..."
    before = set(page.evaluate(FIND_IMG))
    page.locator("textarea:visible").first.fill(prompt)
    job["now"] = "Clicking Generate..."
    page.locator("button:visible:has-text('Generate')").first.click(timeout=15000)
    job["now"] = "Waiting for image..."
    end = time.time() + 100
    while time.time() < end:
        if job.get("stop"):
            raise Exception("stopped")
        srcs = [s for s in page.evaluate(FIND_IMG) if s not in before]
        if srcs:
            return srcs[-1]
        for t in ("Out of credits", "An error occurred", "An error has occurred", "Please sign up or login"):
            if page.locator(f"text={t}").first.is_visible():
                raise Exception("DeepAI says: " + t)
        page.wait_for_timeout(700)
    raise Exception("Timed out waiting for the image")

def deep_fetch(ctx, src):
    if src.startswith("data:"):
        head, b64 = src.split(",", 1)
        return b64, (head[5:].split(";")[0] or "image/png")
    r = ctx.request.get(src, timeout=60000)
    return base64.b64encode(r.body()).decode(), r.headers.get("content-type", "image/png")

def deep_worker():
    pw = sync_playwright().start()
    browser = ctx = page = None
    while True:
        try:
            jid, prompt = DQ.get(timeout=600)
        except queue.Empty:
            if browser:
                try: browser.close()
                except Exception: pass
                browser = ctx = page = None
            continue
        job = jobs[jid]
        try:
            if browser is None:
                job["now"] = "Starting browser..."
                browser = pw.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
            if job.get("kind") == "wear":
                job["now"] = "Gemini is describing the clothing..."
                job["prompt"] = gemini_wear_prompt(job)
                job["data"]["prompt"] = job["prompt"]
                job["kind"] = "chat"
            if job.get("kind") == "chat":
                tctx = browser.new_context(viewport={"width": 1000, "height": 800}, **sess_kw("deepai"))
                try:
                    deep_chat(tctx, job)
                    job["status"] = "done"; job["now"] = "Done"
                except Exception as e:
                    job["status"] = "error"; job["log"].append(str(e)[:300])
                finally:
                    try: tctx.close()
                    except Exception: pass
                    for k in ("pfile", "gfile"):
                        try: os.remove(job.get(k, ""))
                        except Exception: pass
                continue
            if job.get("kind") == "tryon":
                tctx = browser.new_context(viewport={"width": 1000, "height": 800}, **sess_kw("deepai"))
                try:
                    img, mime = deep_tryon(tctx, job)
                    job["data"]["image"] = img
                    job["data"]["mime"] = mime
                    job["status"] = "done"; job["now"] = "Done"
                except Exception as e:
                    job["status"] = "error"; job["log"].append(str(e)[:300])
                finally:
                    try: tctx.close()
                    except Exception: pass
                    for k in ("pfile", "gfile"):
                        try: os.remove(job.get(k, ""))
                        except Exception: pass
                continue
            if job.get("kind") == "outfit":
                job["now"] = "Gemini is writing the prompt..."
                prompt = gemini_outfit_prompt(job)
                job["data"]["prompt"] = prompt
            if page is None or page.is_closed():
                job["now"] = "Opening DeepAI..."
                ctx, page = deep_setup(browser)
            src = deep_gen(page, prompt, job)
            job["now"] = "Downloading image..."
            img, mime = deep_fetch(ctx, src)
            job["data"]["image"] = img
            job["data"]["mime"] = mime
            job["status"] = "done"
            job["now"] = "Done"
            try: ctx.close()
            except Exception: pass
            page = None
        except Exception as e:
            job["status"] = "error"
            job["log"].append(str(e)[:300])
            try: job["screenshot"] = base64.b64encode(page.screenshot(timeout=15000)).decode()
            except Exception: pass
            try: ctx.close()
            except Exception: pass
            page = None
            if "closed" in str(e).lower() or "crash" in str(e).lower():
                browser = None

class DeepReq(BaseModel):
    prompt: str

@app.post("/api/deepimage")
def deepimage(t: DeepReq, x_password: str = Header("")):
    auth(x_password)
    if not DEEP_STARTED:
        DEEP_STARTED.append(1)
        threading.Thread(target=deep_worker, daemon=True).start()
    jid = uuid.uuid4().hex[:8]
    jobs[jid] = {"status": "running", "log": [], "data": {}, "screenshot": "", "now": "Queued"}
    DQ.put((jid, t.prompt.strip()[:500]))
    return {"id": jid}

@app.get("/deepimage")
def deepimage_page():
    return FileResponse("static/deepimage.html")

import tempfile

class TryReq(BaseModel):
    person: str = ""
    garment: str = ""
    person_url: str = ""
    garment_url: str = ""
    desc: str = "clothing"

def b64_to_file(data_url, suffix=".jpg"):
    b64 = data_url.split(",", 1)[1] if "," in data_url else data_url
    f = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
    f.write(base64.b64decode(b64)); f.close()
    return f.name

def run_tryon(jid, pfile, gfile, desc):
    job = jobs[jid]
    try:
        from gradio_client import Client, handle_file
        job["now"] = "Connecting to try-on model..."
        tok = os.getenv("HF_TOKEN", "")
        space = "yisol/IDM-VTON"
        if tok:
            try: c = Client(space, hf_token=tok)
            except TypeError: c = Client(space, token=tok)
        else:
            c = Client(space)
        job["now"] = "Generating (can take 30-90 seconds)..."
        res = c.predict(
            dict={"background": handle_file(pfile), "layers": [], "composite": None},
            garm_img=handle_file(gfile), garment_des=desc,
            is_checked=True, is_checked_crop=False, denoise_steps=30, seed=42,
            api_name="/tryon")
        path = res[0] if isinstance(res, (list, tuple)) else res
        with open(path, "rb") as f:
            job["data"]["image"] = base64.b64encode(f.read()).decode()
        job["data"]["mime"] = "image/png"
        job["status"] = "done"; job["now"] = "Done"
    except Exception as e:
        job["status"] = "error"; job["log"].append(str(e)[:400])
    finally:
        for p in (pfile, gfile):
            try: os.remove(p)
            except Exception: pass

@app.post("/api/tryon")
def tryon(t: TryReq, x_password: str = Header("")):
    auth(x_password)
    jid = uuid.uuid4().hex[:8]
    jobs[jid] = {"status": "running", "log": [], "data": {}, "screenshot": "", "now": "Starting"}
    threading.Thread(target=run_tryon, args=(jid, pick_img(t.person, t.person_url), pick_img(t.garment, t.garment_url), t.desc[:100] or "clothing"), daemon=True).start()
    return {"id": jid}

@app.get("/tryon")
def tryon_page():
    return FileResponse("static/tryon.html")

def deep_tryon(ctx, job):
    page = ctx.new_page()
    page.route("**/*", deep_route)
    try:
        job["now"] = "Opening DeepAI editor..."
        page.goto("https://deepai.org/machine-learning-model/image-editor", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_selector("input[type=file]", state="attached", timeout=45000)
        files = [job["pfile"]] + ([job["gfile"]] if job.get("gfile") else [])
        job["now"] = "Uploading photos..."
        inp = page.locator("input[type=file]").first
        two = len(files) == 2
        try:
            inp.set_input_files(files)
        except Exception:
            inp.set_input_files(files[:1]); two = False
        page.wait_for_timeout(4000)
        desc = job.get("desc") or "clothing"
        if two:
            prompt = f"Make the person in the first photo wear the clothing shown in the second photo ({desc}). Keep the face, body, pose and background unchanged."
        else:
            prompt = f"Make the person wear {desc}. Keep the face, body, pose and background unchanged."
        before = set(page.evaluate(FIND_IMG))
        job["now"] = "Typing instruction..."
        page.locator("textarea:visible").first.fill(prompt, timeout=20000)
        job["now"] = "Clicking Generate..."
        page.locator("button:visible:has-text('Generate')").first.click(timeout=15000)
        job["now"] = "Waiting for result..."
        end = time.time() + 120
        while time.time() < end:
            if job.get("stop"):
                raise Exception("stopped")
            new = [x for x in page.evaluate(FIND_IMG) if x not in before]
            if new:
                job["now"] = "Downloading image..."
                return deep_fetch(ctx, new[-1])
            for t in ("Out of credits", "An error occurred", "An error has occurred", "Consider upgrading", "Please sign up or login"):
                if page.locator(f"text={t}").first.is_visible():
                    raise Exception("DeepAI says: " + t)
            page.wait_for_timeout(800)
        raise Exception("Timed out waiting for the result")
    except Exception:
        try: job["screenshot"] = base64.b64encode(page.screenshot(timeout=15000)).decode()
        except Exception: pass
        raise

class DTryReq(BaseModel):
    person: str
    garment: str = ""
    desc: str = "clothing"

@app.post("/api/deeptryon")
def deeptryon(t: DTryReq, x_password: str = Header("")):
    auth(x_password)
    if not DEEP_STARTED:
        DEEP_STARTED.append(1)
        threading.Thread(target=deep_worker, daemon=True).start()
    jid = uuid.uuid4().hex[:8]
    jobs[jid] = {"status": "running", "log": [], "data": {}, "screenshot": "", "now": "Queued",
                 "kind": "tryon", "pfile": b64_to_file(t.person),
                 "gfile": b64_to_file(t.garment) if t.garment else "", "desc": t.desc[:100]}
    DQ.put((jid, ""))
    return {"id": jid}

@app.get("/deeptryon")
def deeptryon_page():
    return FileResponse("static/deeptryon.html")


import ipaddress, socket
from urllib.parse import urlparse

def fetch_url_to_file(url):
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise HTTPException(400, "Bad image link")
    for ai in socket.getaddrinfo(u.hostname, None):
        ip = ipaddress.ip_address(ai[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise HTTPException(400, "Link not allowed")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            if not r.headers.get("Content-Type", "").startswith("image/"):
                raise HTTPException(400, "Link is not a direct image file")
            data = r.read(8_000_001)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(400, "Could not download the link: " + str(e)[:100])
    if len(data) > 8_000_000:
        raise HTTPException(400, "Image too large (8 MB max)")
    f = tempfile.NamedTemporaryFile(delete=False, suffix=".jpg")
    f.write(data); f.close()
    return f.name

def pick_img(data, url):
    if url.strip():
        return fetch_url_to_file(url.strip())
    if data:
        return b64_to_file(data)
    raise HTTPException(400, "Missing photo")

def deep_chat(ctx, job):
    page = ctx.new_page()
    page.route("**/*", deep_route)
    try:
        job["now"] = "Opening DeepAI chat..."
        page.goto("https://deepai.org/chat", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_selector("textarea, [contenteditable='true']", state="visible", timeout=45000)
        page.wait_for_timeout(1500)
        files = [job["pfile"]] + ([job["gfile"]] if job.get("gfile") else [])
        job["now"] = "Uploading photos..."
        done = False
        inp = page.locator("input[type=file]")
        if inp.count() > 0:
            try:
                inp.first.set_input_files(files); done = True
            except Exception:
                try:
                    inp.first.set_input_files(files[:1]); done = True
                except Exception:
                    pass
        if not done:
            for sel in ("[aria-label*='ttach' i]", "[aria-label*='pload' i]", "button:has-text('Upload')",
                        "[title*='ttach' i]", "[title*='pload' i]"):
                loc = page.locator(sel + ":visible").first
                if loc.count() == 0:
                    continue
                try:
                    with page.expect_file_chooser(timeout=5000) as fc:
                        loc.click()
                    fc.value.set_files(files); done = True; break
                except Exception:
                    continue
        if not done:
            raise Exception("Could not find an upload button on DeepAI chat")
        page.wait_for_timeout(4000)
        if page.locator("text=Please sign up or login").first.is_visible():
            raise Exception("DeepAI says: Please sign up or login")
        before = set(page.evaluate(FIND_IMG))
        base_len = len(page.inner_text("body"))
        job["now"] = "Sending prompt..."
        field = page.locator("textarea:visible, [contenteditable='true']:visible").first
        field.click()
        page.keyboard.insert_text(job["prompt"])
        page.keyboard.press("Enter")
        job["now"] = "Waiting for reply..."
        end = time.time() + 120
        last = -1
        stable = 0
        while time.time() < end:
            if job.get("stop"):
                raise Exception("stopped")
            new = [x for x in page.evaluate(FIND_IMG) if x not in before]
            if new:
                img, mime = deep_fetch(ctx, new[-1])
                job["data"]["image"] = img
                job["data"]["mime"] = mime
                break
            if page.locator("text=Please sign up or login").first.is_visible():
                raise Exception("DeepAI says: Please sign up or login")
            n = len(page.inner_text("body"))
            if n > base_len + 20 and n == last:
                stable += 1
                if stable >= 8:
                    break
            else:
                stable = 0
            last = n
            page.wait_for_timeout(800)
        job["data"]["text"] = page.inner_text("body")[-1500:]
    finally:
        try:
            job["screenshot"] = base64.b64encode(page.screenshot(timeout=15000)).decode()
        except Exception:
            pass

class DChatReq(BaseModel):
    person: str
    garment: str = ""
    prompt: str = "Make the person in the first photo wear the clothing from the second photo. Keep the face, body, pose and background the same."

@app.post("/api/deepchat")
def deepchat(t: DChatReq, x_password: str = Header("")):
    auth(x_password)
    if not DEEP_STARTED:
        DEEP_STARTED.append(1)
        threading.Thread(target=deep_worker, daemon=True).start()
    jid = uuid.uuid4().hex[:8]
    jobs[jid] = {"status": "running", "log": [], "data": {}, "screenshot": "", "now": "Queued",
                 "kind": "chat", "pfile": b64_to_file(t.person),
                 "gfile": b64_to_file(t.garment) if t.garment else "", "prompt": t.prompt[:500]}
    DQ.put((jid, ""))
    return {"id": jid}

@app.get("/deepchat")
def deepchat_page():
    return FileResponse("static/deepchat.html")

import tempfile

def save_tmp(data_url):
    b64 = data_url.split(",", 1)[1] if "," in data_url else data_url
    f = tempfile.NamedTemporaryFile(delete=False, suffix=".jpg")
    f.write(base64.b64decode(b64)); f.close()
    return f.name

OUTFIT_INSTR = """You write prompts for a text-to-image model.
Image 1 is a piece of clothing. Describe it precisely: garment type, exact colors, fabric and texture, pattern or print, neckline, sleeves, length, fit, buttons, zips, pockets, logos or text, and any small details.
{person}
Reply with ONLY the final prompt, plain text, under 90 words, in this form: "Full-body realistic photo of {who} wearing <your precise garment description>, standing, plain studio background, natural light, sharp focus."
{note}"""

def gemini_outfit_prompt(job):
    key = os.getenv("GEMINI_API_KEY", "")
    model = os.getenv("GEMINI_MODEL", "gemini-flash-latest")
    if not key:
        raise Exception("GEMINI_API_KEY is not set in Render")
    try:
        has_person = bool(job.get("pfile"))
        if has_person:
            person = "Image 2 is the person who will wear it. Describe, in a few words only, the hair color, length and style, skin tone, apparent build, and age range. Do not identify who the person is."
            who = "a person with those features"
        else:
            person = ""
            who = "a person"
        text = OUTFIT_INSTR.replace("{person}", person).replace("{who}", who).replace("{note}", ("Extra request: " + job["note"]) if job.get("note") else "")
        parts = [{"text": text}]
        for path in [job["gfile"]] + ([job["pfile"]] if has_person else []):
            with open(path, "rb") as f:
                parts.append({"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(f.read()).decode()}})
        body = {"contents": [{"role": "user", "parts": parts}], "generationConfig": {"maxOutputTokens": 800}}
        req = urllib.request.Request(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "x-goog-api-key": key})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                data = json.loads(r.read())
        except urllib.error.HTTPError as e:
            raise Exception("Gemini error " + str(e.code) + ": " + e.read().decode()[:200])
        txt = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"]).strip().strip('"')
        if not txt:
            raise Exception("Gemini returned no prompt")
        return txt[:480]
    finally:
        for k in ("pfile", "gfile"):
            try: os.remove(job.get(k, ""))
            except Exception: pass

class OutfitReq(BaseModel):
    garment: str
    person: str = ""
    note: str = ""

@app.post("/api/deepoutfit")
def deepoutfit(t: OutfitReq, x_password: str = Header("")):
    auth(x_password)
    if not DEEP_STARTED:
        DEEP_STARTED.append(1)
        threading.Thread(target=deep_worker, daemon=True).start()
    jid = uuid.uuid4().hex[:8]
    jobs[jid] = {"status": "running", "log": [], "data": {}, "screenshot": "", "now": "Queued",
                 "kind": "outfit", "gfile": save_tmp(t.garment),
                 "pfile": save_tmp(t.person) if t.person else "", "note": t.note[:200]}
    DQ.put((jid, ""))
    return {"id": jid}

@app.get("/deepoutfit")
def deepoutfit_page():
    return FileResponse("static/deepoutfit.html")

import tempfile

def wtmp(data_url):
    b64 = data_url.split(",", 1)[1] if "," in data_url else data_url
    f = tempfile.NamedTemporaryFile(delete=False, suffix=".jpg")
    f.write(base64.b64decode(b64)); f.close()
    return f.name

WEAR_INSTR = """Image 1 is a piece of clothing. Describe it precisely so an image editor can recreate it on a person: garment type, exact colors, fabric and texture, pattern or print, neckline, sleeves, length, fit, buttons, zips, pockets, logos or text, and small details.
Reply with ONLY one instruction under 80 words, starting exactly with: Edit this photo: make the person wear
then your garment description, then end with: Keep the face, body, pose, hair and background exactly the same.
{note}"""

def gemini_wear_prompt(job):
    key = os.getenv("GEMINI_API_KEY", "")
    model = os.getenv("GEMINI_MODEL", "gemini-flash-latest")
    if not key:
        raise Exception("GEMINI_API_KEY is not set in Render")
    try:
        text = WEAR_INSTR.replace("{note}", ("Extra request: " + job["note"]) if job.get("note") else "")
        with open(job["gfile"], "rb") as f:
            img = base64.b64encode(f.read()).decode()
        body = {"contents": [{"role": "user", "parts": [{"text": text}, {"inlineData": {"mimeType": "image/jpeg", "data": img}}]}],
                "generationConfig": {"maxOutputTokens": 800}}
        req = urllib.request.Request(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "x-goog-api-key": key})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                data = json.loads(r.read())
        except urllib.error.HTTPError as e:
            raise Exception("Gemini error " + str(e.code) + ": " + e.read().decode()[:200])
        txt = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"]).strip().strip('"')
        if not txt:
            raise Exception("Gemini returned no prompt")
        return txt[:600]
    finally:
        try: os.remove(job.get("gfile", ""))
        except Exception: pass
        job["gfile"] = ""

class WearReq(BaseModel):
    person: str
    garment: str
    note: str = ""

@app.post("/api/deepwear")
def deepwear(t: WearReq, x_password: str = Header("")):
    auth(x_password)
    if not DEEP_STARTED:
        DEEP_STARTED.append(1)
        threading.Thread(target=deep_worker, daemon=True).start()
    jid = uuid.uuid4().hex[:8]
    jobs[jid] = {"status": "running", "log": [], "data": {}, "screenshot": "", "now": "Queued",
                 "kind": "wear", "pfile": wtmp(t.person), "gfile": wtmp(t.garment), "note": t.note[:200]}
    DQ.put((jid, ""))
    return {"id": jid}

@app.get("/deepwear")
def deepwear_page():
    return FileResponse("static/deepwear.html")

import subprocess, re, glob, time, shutil
from fastapi.responses import Response

KDIR = "/tmp/kjobs"
KFILES = {}
KBIN = "/opt/kg/bin/kaggle" if os.path.exists("/opt/kg/bin/kaggle") else "kaggle"

KSCRIPT = r'''
import os, sys, json, base64, subprocess, shutil

def sh(cmd):
    print("$", cmd, flush=True)
    r = subprocess.run(cmd, shell=True, executable="/bin/bash")
    print("-> exit", r.returncode, flush=True)
    if r.returncode != 0:
        raise SystemExit("FAILED: " + cmd)

W = "/kaggle/working"
T = "/kaggle/temp"
R = T + "/IDM-VTON"
PY = T + "/idm/bin/python"
UV = "uv pip install -q --python " + PY + " "
DATA = json.loads(__DATA__)
os.makedirs(W + "/in", exist_ok=True)
os.makedirs(W + "/out", exist_ok=True)
os.makedirs(T, exist_ok=True)
os.environ["HF_HOME"] = T + "/hf"
os.environ["PYTORCH_CUDA_ALLOC_CONF"] = "expandable_segments:True"
open(W + "/in/person.jpg", "wb").write(base64.b64decode(DATA["person"]))
for i, g in enumerate(DATA["garments"]):
    open("%s/in/g%03d.jpg" % (W, i), "wb").write(base64.b64decode(g))
open(W + "/in/desc.txt", "w").write(__DESC__)

sh("nvidia-smi || true")
sh("pip -q install uv huggingface_hub")
sh("uv venv " + T + "/idm --python 3.10")
sh(UV + "--extra-index-url https://download.pytorch.org/whl/cu118 --index-strategy unsafe-best-match 'torch==2.0.1+cu118' 'torchvision==0.15.2+cu118'")
sh(UV + "'numpy<2' 'huggingface_hub==0.25.2' accelerate==0.25.0 transformers==4.36.2 diffusers==0.25.0 einops==0.7.0 scipy==1.11.1 opencv-python-headless pillow tqdm matplotlib fvcore iopath cloudpickle omegaconf pycocotools av onnxruntime==1.16.2")
sh("git clone --depth 1 https://github.com/yisol/IDM-VTON.git " + R)
sh("python -c \"from huggingface_hub import snapshot_download as s; s(repo_id='yisol/IDM-VTON', repo_type='space', allow_patterns=['ckpt/*','detectron2/*','densepose/*','apply_net.py'], local_dir='" + R + "')\"")

RUNNER = """
import sys, types, os, glob, time, traceback
sys.modules['gradio'] = types.ModuleType('gradio')
sys.path.insert(0, os.path.join(os.getcwd(), 'gradio_demo'))
sys.path.insert(0, os.getcwd())
src = open('gradio_demo/app.py').read()
cut = src.index('garm_list = os.listdir')
g = {'__file__': os.path.abspath('gradio_demo/app.py'), '__name__': 'idm_app'}
exec(compile(src[:cut], 'gradio_demo/app.py', 'exec'), g)
start = g['start_tryon']
from PIL import Image
W = '/kaggle/working'
desc = open(W + '/in/desc.txt').read().strip() or 'clothing'
person = Image.open(W + '/in/person.jpg').convert('RGB')
files = sorted(glob.glob(W + '/in/g*.jpg'))
print('garments:', len(files), flush=True)
for i, p in enumerate(files):
    t = time.time()
    try:
        out, _ = start({'background': person, 'layers': [], 'composite': None}, Image.open(p), desc, True, False, 30, 42)
        out.convert('RGB').save('%s/out/%03d.jpg' % (W, i + 1), quality=92)
        print('done', i + 1, 'in %.0fs' % (time.time() - t), flush=True)
    except Exception:
        print('FAILED garment', i + 1, flush=True)
        traceback.print_exc()
        open('%s/out/%03d.err.txt' % (W, i + 1), 'w').write(traceback.format_exc())
"""
open(W + "/runner.py", "w").write(RUNNER)
try:
    sh("cd " + R + " && " + PY + " " + W + "/runner.py")
finally:
    shutil.rmtree(W + "/in", ignore_errors=True)
'''

def k_run(args, timeout=900):
    try:
        r = subprocess.run([KBIN] + args, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout + "\n" + r.stderr).strip()
    except Exception as e:
        return 1, "kaggle CLI error: " + str(e)

def k_strip(d):
    return d.split(",", 1)[1] if "," in d else d

def k_collect(jid, ref, base):
    job = jobs[jid]
    out = base + "/out"
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out, exist_ok=True)
    rc, txt = k_run(["kernels", "output", ref, "-p", out])
    allf = glob.glob(out + "/**/*", recursive=True)
    imgs = sorted(p for p in allf if re.match(r"^\d{3}\.jpg$", os.path.basename(p)))
    errs = sorted(p for p in allf if re.match(r"^\d{3}\.err\.txt$", os.path.basename(p)))
    KFILES[jid] = imgs
    job["data"]["count"] = len(imgs)
    job["data"]["numbers"] = [int(os.path.basename(p)[:3]) for p in imgs]
    job["data"]["failed"] = [int(os.path.basename(p)[:3]) for p in errs]
    tail = ""
    for lg in glob.glob(out + "/*.log"):
        try:
            raw = open(lg).read()
            try:
                raw = "".join(x.get("data", "") for x in json.loads(raw))
            except Exception:
                pass
            tail = raw[-2500:]
        except Exception:
            pass
    job["data"]["log_tail"] = tail
    return rc, txt

def run_kaggle(jid, person, garments, desc):
    job = jobs[jid]
    base = KDIR + "/" + jid
    try:
        user = os.getenv("KAGGLE_USER") or os.getenv("KAGGLE_USERNAME", "")
        os.makedirs(base + "/kernel", exist_ok=True)
        data = {"person": k_strip(person), "garments": [k_strip(g) for g in garments]}
        script = KSCRIPT.replace("__DATA__", repr(json.dumps(data))).replace("__DESC__", repr(desc))
        open(base + "/kernel/script.py", "w").write(script)
        ref = user + "/tryon-" + jid
        meta = {"id": ref, "title": "tryon " + jid, "code_file": "script.py", "language": "python",
                "kernel_type": "script", "is_private": "true", "enable_gpu": "true", "machine_shape": "NvidiaTeslaP100", "enable_internet": "true",
                "dataset_sources": [], "competition_sources": [], "kernel_sources": [], "model_sources": []}
        open(base + "/kernel/kernel-metadata.json", "w").write(json.dumps(meta))
        job["now"] = "Pushing notebook to Kaggle..."
        rc, txt = k_run(["kernels", "push", "-p", base + "/kernel"])
        job["log"].append(txt[-400:])
        if rc != 0 or "error" in txt.lower():
            raise Exception("Kaggle push failed: " + txt[-400:])
        job["data"]["ref"] = ref
        job["data"]["url"] = "https://www.kaggle.com/code/" + ref
        t0 = time.time()
        bad = 0
        while True:
            if job.get("stop"):
                job["status"] = "stopped"
                return
            time.sleep(20)
            rc, txt = k_run(["kernels", "status", ref])
            m = re.search(r'status\s+"([^"]+)"', txt)
            st = m.group(1).split(".")[-1].lower() if m else "unknown"
            if not m:
                low = txt.lower()
                for w in ("complete", "error", "cancel", "running", "queued"):
                    if w in low:
                        st = w
                        break
            job["now"] = "Kaggle: %s | %d min" % (st, int((time.time() - t0) / 60))
            bad = bad + 1 if st == "unknown" else 0
            if bad >= 5:
                raise Exception("Could not read Kaggle status: " + txt[-300:])
            if st in ("complete", "error") or st.startswith("cancel"):
                break
            if time.time() - t0 > 3 * 3600:
                raise Exception("Gave up after 3 hours. Check " + job["data"]["url"])
        job["now"] = "Downloading results..."
        k_collect(jid, ref, base)
        n = job["data"].get("count", 0)
        if st != "complete" and n == 0:
            job["status"] = "error"
            job["log"].append("Kaggle run ended with status: " + st)
        else:
            job["status"] = "done"
            job["now"] = "Done: %d images" % n
    except Exception as e:
        job["status"] = "error"
        job["log"].append(str(e)[:500])

class KReq(BaseModel):
    person: str
    garments: list
    desc: str = "clothing"

@app.post("/api/kaggle")
def kaggle_start(t: KReq, x_password: str = Header("")):
    auth(x_password)
    if not (os.getenv("KAGGLE_USER") or os.getenv("KAGGLE_USERNAME")) or not (os.getenv("KAGGLE_API_TOKEN") or os.getenv("KAGGLE_KEY")):
        raise HTTPException(400, "Set KAGGLE_USER and KAGGLE_API_TOKEN in Render")
    if not t.person or not t.garments or len(t.garments) > 60:
        raise HTTPException(400, "Send your photo and 1 to 60 clothing photos")
    jid = uuid.uuid4().hex[:8]
    jobs[jid] = {"status": "running", "log": [], "data": {}, "screenshot": "", "now": "Queued"}
    threading.Thread(target=run_kaggle, args=(jid, t.person, t.garments, (t.desc or "clothing")[:100]), daemon=True).start()
    return {"id": jid}

class KFetch(BaseModel):
    ref: str

@app.post("/api/kaggle_fetch")
def kaggle_fetch(t: KFetch, x_password: str = Header("")):
    auth(x_password)
    ref = t.ref.strip()
    if not re.match(r"^[A-Za-z0-9_][\w.-]*/[\w.-]+$", ref):
        raise HTTPException(400, "Use the form username/notebook-name")
    jid = uuid.uuid4().hex[:8]
    jobs[jid] = {"status": "running", "log": [], "data": {"ref": ref}, "screenshot": "", "now": "Downloading results..."}
    def work():
        try:
            rc, txt = k_run(["kernels", "status", ref])
            jobs[jid]["log"].append("Kaggle status: " + txt[-300:])
            rc, txt = k_collect(jid, ref, KDIR + "/" + jid)
            jobs[jid]["log"].append("Download: " + txt[-300:])
            n = jobs[jid]["data"].get("count", 0)
            jobs[jid]["status"] = "done" if n else "error"
            jobs[jid]["now"] = "Done: %d images" % n
            if not n:
                jobs[jid]["log"].append("No result images found (is the run finished?)")
        except Exception as e:
            jobs[jid]["status"] = "error"
            jobs[jid]["log"].append(str(e)[:300])
    threading.Thread(target=work, daemon=True).start()
    return {"id": jid}

@app.get("/api/kimg/{jid}/{n}")
def kimg(jid: str, n: int, x_password: str = Header("")):
    auth(x_password)
    fl = KFILES.get(jid, [])
    if n < 0 or n >= len(fl):
        raise HTTPException(404)
    return Response(open(fl[n], "rb").read(), media_type="image/jpeg")

@app.get("/kaggle")
def kaggle_page():
    return FileResponse("static/kaggle.html")

import re, time, base64, uuid, threading, json, os
import urllib.request, urllib.error

LIVE = {"url": "", "seen": 0.0}

class LiveReg(BaseModel):
    url: str
    secret: str

@app.post("/api/live_register")
def live_register(t: LiveReg):
    sec = os.getenv("LIVE_SECRET", "")
    if not sec or t.secret != sec:
        raise HTTPException(401, "bad secret")
    if not re.match(r"^https://[a-z0-9-]+\.trycloudflare\.com/?$", t.url):
        raise HTTPException(400, "bad url")
    LIVE["url"] = t.url.rstrip("/")
    LIVE["seen"] = time.time()
    return {"ok": True}

def live_online():
    return bool(LIVE["url"]) and time.time() - LIVE["seen"] < 180

@app.get("/api/live_status")
def live_status(x_password: str = Header("")):
    auth(x_password)
    return {"online": live_online(), "age": int(time.time() - LIVE["seen"]) if LIVE["seen"] else None}

def live_call(method, path, body=None, timeout=60):
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(
                LIVE["url"] + path,
                data=json.dumps(body).encode() if body is not None else None, method=method,
                headers={"Content-Type": "application/json", "x-secret": os.getenv("LIVE_SECRET", ""),
                         "User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except Exception as e:
            last = e
            time.sleep(3)
    raise Exception("GPU worker not reachable: " + str(last)[:150])

def run_live(jid, person, garments, desc):
    job = jobs[jid]
    files = []
    KFILES[jid] = files
    job["data"].update({"numbers": [], "failed": [], "total": len(garments)})
    base = KDIR + "/" + jid
    os.makedirs(base, exist_ok=True)
    try:
        job["now"] = "Sending your photo to the GPU..."
        live_call("POST", "/person", {"person": k_strip(person)}, 120)
        for i, g in enumerate(garments):
            if job.get("stop"):
                job["status"] = "stopped"
                return
            job["now"] = "Try-on %d of %d..." % (i + 1, len(garments))
            r = live_call("POST", "/jobs", {"garment": k_strip(g), "desc": desc}, 120)
            t0 = time.time()
            while True:
                if job.get("stop"):
                    job["status"] = "stopped"
                    return
                time.sleep(3)
                j = live_call("GET", "/jobs/" + r["id"], None, 60)
                if j["status"] == "done":
                    p = "%s/%03d.jpg" % (base, i + 1)
                    open(p, "wb").write(base64.b64decode(j["image"]))
                    files.append(p)
                    job["data"]["numbers"].append(i + 1)
                    break
                if j["status"] == "error":
                    job["data"]["failed"].append(i + 1)
                    job["log"].append("#%d: %s" % (i + 1, (j.get("error") or "")[-300:]))
                    break
                if time.time() - t0 > 900:
                    job["data"]["failed"].append(i + 1)
                    job["log"].append("#%d: timed out" % (i + 1))
                    break
        job["status"] = "done"
        job["now"] = "Done: %d of %d images" % (len(files), len(garments))
    except Exception as e:
        job["status"] = "error"
        job["log"].append(str(e)[:400])

class LiveReq(BaseModel):
    person: str
    garments: list
    desc: str = "clothing"

@app.post("/api/live_run")
def live_run(t: LiveReq, x_password: str = Header("")):
    auth(x_password)
    if not live_online():
        raise HTTPException(400, "GPU worker is offline. Start the Kaggle notebook first.")
    if not t.person or not t.garments or len(t.garments) > 100:
        raise HTTPException(400, "Send your photo and 1 to 100 clothing photos")
    jid = uuid.uuid4().hex[:8]
    jobs[jid] = {"status": "running", "log": [], "data": {}, "screenshot": "", "now": "Queued"}
    threading.Thread(target=run_live, args=(jid, t.person, t.garments, (t.desc or "clothing")[:100]), daemon=True).start()
    return {"id": jid}

@app.get("/live")
def live_page():
    return FileResponse("static/live.html")

import queue, gzip, re, os, json, base64, time, threading, glob

SESS_DIR = "/tmp/sessions"
os.makedirs(SESS_DIR, exist_ok=True)
RBQ = queue.Queue()
RB_STARTED = []

def sess_name(name):
    return re.sub(r"[^A-Za-z0-9_-]", "", name or "")[:30]

def sess_kw(name):
    n = sess_name(name)
    if not n:
        return {}
    p = "%s/%s.json" % (SESS_DIR, n)
    if not os.path.exists(p):
        v = os.getenv("SESSION_" + n.upper(), "")
        if v:
            try:
                open(p, "wb").write(gzip.decompress(base64.b64decode(v)))
            except Exception:
                pass
    return {"storage_state": p} if os.path.exists(p) else {}

def rb_snap(page):
    try:
        png = page.screenshot(timeout=15000)
    except Exception:
        png = b""
    try:
        title = page.title()
    except Exception:
        title = ""
    return {"img": base64.b64encode(png).decode(), "url": page.url, "title": title}

def rb_worker():
    pw = sync_playwright().start()
    browser = ctx = page = None
    while True:
        try:
            cmd, out = RBQ.get(timeout=900)
        except queue.Empty:
            if browser:
                try: browser.close()
                except Exception: pass
                browser = ctx = page = None
            continue
        try:
            op = cmd["op"]
            if browser is None:
                browser = pw.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
            if op == "close":
                if ctx:
                    try: ctx.close()
                    except Exception: pass
                ctx = page = None
                out.put({"closed": True, "img": "", "url": "", "title": ""})
                continue
            if op == "open" or page is None or page.is_closed():
                if ctx:
                    try: ctx.close()
                    except Exception: pass
                ctx = browser.new_context(viewport={"width": 1000, "height": 750}, **sess_kw(cmd.get("load", "")))
                page = ctx.new_page()
            if op == "goto" or (op == "open" and cmd.get("url")):
                u = cmd.get("url", "").strip()
                if not u.startswith("http"):
                    u = "https://" + u
                page.goto(u, wait_until="domcontentloaded", timeout=45000)
            elif op == "click":
                page.mouse.click(cmd["x"], cmd["y"])
            elif op == "type":
                page.keyboard.type(cmd["text"], delay=30)
            elif op == "key":
                page.keyboard.press(cmd["key"])
            elif op == "scroll":
                page.mouse.wheel(0, cmd["dy"])
            extra = {}
            if op == "save":
                n = sess_name(cmd.get("name", ""))
                if not n:
                    raise Exception("Give the session a name (letters and numbers)")
                p = "%s/%s.json" % (SESS_DIR, n)
                ctx.storage_state(path=p)
                gz = base64.b64encode(gzip.compress(open(p, "rb").read())).decode()
                extra = {"saved": n, "env_name": "SESSION_" + n.upper(), "env_value": gz, "size": len(gz)}
            elif op != "shot":
                page.wait_for_timeout(700)
            res = rb_snap(page)
            res.update(extra)
            out.put(res)
        except Exception as e:
            err = {"error": str(e)[:300], "img": "", "url": "", "title": ""}
            try:
                err.update(rb_snap(page))
                err["error"] = str(e)[:300]
            except Exception:
                pass
            out.put(err)

class RBCmd(BaseModel):
    op: str
    url: str = ""
    x: float = 0
    y: float = 0
    text: str = ""
    key: str = ""
    dy: int = 0
    name: str = ""
    load: str = ""

@app.post("/api/rb")
def rb_cmd(c: RBCmd, x_password: str = Header("")):
    auth(x_password)
    if c.op not in ("open", "goto", "click", "type", "key", "scroll", "shot", "save", "close"):
        raise HTTPException(400, "bad op")
    if not RB_STARTED:
        RB_STARTED.append(1)
        threading.Thread(target=rb_worker, daemon=True).start()
    out = queue.Queue()
    RBQ.put((c.model_dump() if hasattr(c, "model_dump") else c.dict(), out))
    try:
        return out.get(timeout=120)
    except queue.Empty:
        raise HTTPException(504, "Browser is busy, try again")

@app.get("/api/sessions")
def sessions_list(x_password: str = Header("")):
    auth(x_password)
    names = set(os.path.basename(p)[:-5] for p in glob.glob(SESS_DIR + "/*.json"))
    for k in os.environ:
        if k.startswith("SESSION_"):
            names.add(k[8:].lower())
    return {"sessions": sorted(names)}

@app.get("/login")
def login_page():
    return FileResponse("static/login.html")


import urllib.request, urllib.parse, urllib.error

@app.post("/api/v1/image")
def make_image(t: DeepReq, x_api_key: str = Header("")):
    check_key(x_api_key)
    req = urllib.request.Request(
        "https://api.deepai.org/api/text2img",
        data=urllib.parse.urlencode({"text": t.prompt}).encode(),
        headers={"api-key": os.getenv("DEEPAI_API_KEY", "")})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return {"url": json.load(r)["output_url"]}
    except urllib.error.HTTPError as e:
        raise HTTPException(502, e.read().decode()[:300])


import hmac, hashlib, secrets

def sign(kid):
    return hmac.new(PASSWORD.encode(), kid.encode(), hashlib.sha256).hexdigest()[:32]

def check_key(key):
    kid, _, sig = key.partition(".")
    if not PASSWORD or not hmac.compare_digest(sig.encode(), sign(kid).encode()):
        raise HTTPException(401, "Invalid API key")

@app.post("/api/v1/keys")
def create_key(x_password: str = Header("")):
    if not PASSWORD:
        raise HTTPException(503, "Set APP_PASSWORD first")
    auth(x_password)
    kid = secrets.token_hex(8)
    return {"api_key": kid + "." + sign(kid)}

@app.get("/developer")
def developer_page():
    return FileResponse("static/developer.html")

# API keys + console
from gateway import router as gateway_router
app.include_router(gateway_router)

# API KEYS
import hmac, hashlib, secrets, time, json, os, urllib.request, urllib.error
from fastapi.middleware.cors import CORSMiddleware
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["POST"], allow_headers=["Authorization", "Content-Type"])
KEY_USE = {}

def key_sig(kid):
    secret = os.getenv("KEY_SECRET", "")
    if len(secret) < 16:
        raise HTTPException(500, "Set KEY_SECRET (16+ characters) in Render")
    return hmac.new(secret.encode(), kid.encode(), hashlib.sha256).hexdigest()[:32]

class NewKey(BaseModel):
    name: str = "key"

@app.post("/api/keys")
def new_key(t: NewKey, x_password: str = Header("")):
    if not PASSWORD or not hmac.compare_digest(x_password.encode(), PASSWORD.encode()):
        raise HTTPException(401, "Wrong password (APP_PASSWORD must be set)")
    name = "".join(c for c in t.name if c.isalnum())[:20] or "key"
    kid = name + "_" + secrets.token_hex(4)
    return {"key": "sk-" + kid + "-" + key_sig(kid)}

def check_key(authorization):
    p = authorization.removeprefix("Bearer ").split("-")
    if len(p) != 3 or p[0] != "sk" or not hmac.compare_digest(p[2].encode(), key_sig(p[1]).encode()):
        raise HTTPException(401, "Invalid API key")
    if p[1] in os.getenv("REVOKED_KEYS", "").split(","):
        raise HTTPException(401, "Key revoked")
    slot = (p[1], time.strftime("%Y-%m-%d", time.gmtime()))
    KEY_USE[slot] = KEY_USE.get(slot, 0) + 1
    if KEY_USE[slot] > int(os.getenv("KEY_DAILY_LIMIT", "50")):
        raise HTTPException(429, "Daily limit reached for this key")

class V1Image(BaseModel):
    prompt: str

@app.post("/v1/images")
def v1_images(t: V1Image, authorization: str = Header("")):
    check_key(authorization)
    acc, tok = os.getenv("CF_ACCOUNT_ID", ""), os.getenv("CF_API_TOKEN", "")
    if not acc or not tok:
        raise HTTPException(500, "Set CF_ACCOUNT_ID and CF_API_TOKEN in Render")
    if not t.prompt.strip():
        raise HTTPException(400, "Prompt is empty")
    req = urllib.request.Request(
        "https://api.cloudflare.com/client/v4/accounts/" + acc + "/ai/run/@cf/black-forest-labs/flux-1-schnell",
        data=json.dumps({"prompt": t.prompt.strip()[:2000]}).encode(),
        headers={"Authorization": "Bearer " + tok, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            img = json.loads(r.read())["result"]["image"]
    except urllib.error.HTTPError as e:
        raise HTTPException(429 if e.code == 429 else 502, "Image service error: " + e.read().decode()[:200])
    except Exception as e:
        raise HTTPException(502, "Image service error: " + str(e)[:200])
    return {"mime": "image/jpeg", "image": img, "data_url": "data:image/jpeg;base64," + img}

@app.get("/console")
def console_page():
    return FileResponse("static/console.html")


# ===== MULTI API KEY GATEWAY =====
import hashlib
import secrets
import threading
from datetime import date

KEY_FILE = "api_keys.json"
KEY_LOCK = threading.Lock()
API_JOB_OWNERS = {}
API_DAILY_LIMIT = int(os.getenv("API_DAILY_LIMIT", "20"))

def load_api_keys():
    try:
        with open(KEY_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}

def save_api_keys(data):
    tmp = KEY_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, KEY_FILE)

def key_hash(key):
    return hashlib.sha256(key.encode()).hexdigest()

def admin_check(password):
    if not PASSWORD:
        raise HTTPException(503, "Set APP_PASSWORD before using the console")
    auth(password)

def verify_api_key(authorization):
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, "Use Authorization: Bearer YOUR_API_KEY")

    token = authorization[7:].strip()
    hashed = key_hash(token)

    with KEY_LOCK:
        keys = load_api_keys()
        record = keys.get(hashed)

        if not record or record.get("revoked"):
            raise HTTPException(401, "Invalid or revoked API key")

        today = str(date.today())
        if record.get("date") != today:
            record["date"] = today
            record["used"] = 0

        if record.get("used", 0) >= API_DAILY_LIMIT:
            raise HTTPException(429, "Daily API limit reached")

        record["used"] = record.get("used", 0) + 1
        save_api_keys(keys)

    return hashed

class CreateAPIKey(BaseModel):
    name: str

class GenerateRequest(BaseModel):
    prompt: str

@app.post("/admin/api-keys")
def create_api_key(
    body: CreateAPIKey,
    x_password: str = Header("")
):
    admin_check(x_password)

    token = "bg_" + secrets.token_urlsafe(32)
    hashed = key_hash(token)

    with KEY_LOCK:
        keys = load_api_keys()
        keys[hashed] = {
            "name": body.name[:60],
            "created": str(date.today()),
            "date": str(date.today()),
            "used": 0,
            "revoked": False
        }
        save_api_keys(keys)

    # The full key is shown only once.
    return {"success": True, "api_key": token}

@app.get("/admin/api-keys")
def list_api_keys(x_password: str = Header("")):
    admin_check(x_password)

    with KEY_LOCK:
        keys = load_api_keys()
        return {
            "keys": [
                {
                    "id": h[:16],
                    "name": v["name"],
                    "created": v["created"],
                    "used_today": v.get("used", 0),
                    "revoked": v.get("revoked", False)
                }
                for h, v in keys.items()
            ]
        }

@app.delete("/admin/api-keys/{key_id}")
def revoke_api_key(
    key_id: str,
    x_password: str = Header("")
):
    admin_check(x_password)

    with KEY_LOCK:
        keys = load_api_keys()
        found = False

        for h, record in keys.items():
            if h.startswith(key_id):
                record["revoked"] = True
                found = True

        if not found:
            raise HTTPException(404, "API key not found")

        save_api_keys(keys)

    return {"success": True, "revoked": True}

@app.post("/v1/images/generations")
def api_generate(
    body: GenerateRequest,
    authorization: str = Header("")
):
    owner = verify_api_key(authorization)

    prompt = body.prompt.strip()
    if not prompt:
        raise HTTPException(400, "Prompt is required")
    if len(prompt) > 500:
        raise HTTPException(400, "Prompt maximum is 500 characters")

    jid = uuid.uuid4().hex[:12]

    jobs[jid] = {
        "status": "running",
        "log": [],
        "data": {},
        "screenshot": "",
        "now": "Queued"
    }

    API_JOB_OWNERS[jid] = owner

    if not DEEP_STARTED:
        DEEP_STARTED.append(1)
        threading.Thread(target=deep_worker, daemon=True).start()

    DQ.put((jid, prompt))

    return {
        "id": jid,
        "status": "queued",
        "status_url": f"/v1/jobs/{jid}"
    }

@app.get("/v1/jobs/{jid}")
def api_job_status(
    jid: str,
    authorization: str = Header("")
):
    owner = verify_job_owner(jid, authorization)

    job = jobs.get(jid)
    if not job:
        raise HTTPException(404, "Job not found")

    result = {
        "id": jid,
        "status": job.get("status"),
        "progress": job.get("now", ""),
        "error": job.get("log", [])[-1] if job.get("status") == "error" and job.get("log") else None
    }

    if job.get("status") == "done" and job.get("data", {}).get("image"):
        result["image"] = (
            "data:" + job["data"].get("mime", "image/png")
            + ";base64," + job["data"]["image"]
        )

    return result

def verify_job_owner(jid, authorization):
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, "Missing API key")

    owner = key_hash(authorization[7:].strip())

    if API_JOB_OWNERS.get(jid) != owner:
        raise HTTPException(404, "Job not found")

    with KEY_LOCK:
        record = load_api_keys().get(owner)
        if not record or record.get("revoked"):
            raise HTTPException(401, "API key revoked")

    return owner

@app.get("/console")
def api_console_page():
    return FileResponse("static/console.html")

# ===== END MULTI API KEY GATEWAY =====
