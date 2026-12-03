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
            b = p.chromium.launch(args=["--no-sandbox"])
            ctx = b.new_context(viewport={"width": 1100, "height": 750})
            page = ctx.new_page()
            page.route("**/*", lambda r: r.abort() if r.request.resource_type in ("image","media","font") else r.continue_())
            for i, s in enumerate(steps):
                if job.get("stop"):
                    job["status"] = "stopped"; break
                do = s.get("do")
                job["log"].append(f"{i+1}. {json.dumps(s)}")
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
