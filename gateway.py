import os, json, time, sqlite3, hashlib, secrets, urllib.request, urllib.parse, urllib.error
from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

router = APIRouter()
DB = os.getenv("DB_PATH", "keys.db")

def q(sql, args=()):
    c = sqlite3.connect(DB, timeout=10)
    try:
        with c:
            cur = c.execute(sql, args)
            return cur.fetchall(), cur.rowcount
    finally:
        c.close()

q("""CREATE TABLE IF NOT EXISTS keys(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, hash TEXT UNIQUE,
     prefix TEXT, daily INTEGER, used INTEGER DEFAULT 0, day TEXT DEFAULT '', active INTEGER DEFAULT 1)""")

sha = lambda s: hashlib.sha256(s.encode()).hexdigest()

def admin(pw):
    real = os.getenv("ADMIN_PASSWORD", "")
    if not real or not secrets.compare_digest(pw.encode(), real.encode()):
        raise HTTPException(401, "Wrong password, or ADMIN_PASSWORD is not set")

class NewKey(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    daily: int = Field(50, ge=1, le=100000)

@router.get("/console")
def console():
    return FileResponse("static/console.html")

@router.get("/admin/keys")
def list_keys(x_password: str = Header("")):
    admin(x_password)
    today = time.strftime("%Y-%m-%d")
    rows, _ = q("SELECT id,name,prefix,daily,used,day,active FROM keys ORDER BY id DESC")
    return [dict(id=r[0], name=r[1], prefix=r[2], daily=r[3], used=r[4] if r[5] == today else 0, active=r[6]) for r in rows]

@router.post("/admin/keys")
def create_key(k: NewKey, x_password: str = Header("")):
    admin(x_password)
    key = "sk_" + secrets.token_urlsafe(32)
    q("INSERT INTO keys(name,hash,prefix,daily) VALUES(?,?,?,?)", (k.name, sha(key), key[:8], k.daily))
    return {"key": key}

@router.delete("/admin/keys/{kid}")
def revoke(kid: int, x_password: str = Header("")):
    admin(x_password)
    q("UPDATE keys SET active=0 WHERE id=?", (kid,))
    return {"ok": True}

class Gen(BaseModel):
    prompt: str = Field(min_length=1, max_length=500)

@router.post("/v1/images")
def generate(g: Gen, authorization: str = Header("")):
    h = sha(authorization.removeprefix("Bearer ").strip())
    if not q("SELECT 1 FROM keys WHERE hash=? AND active=1", (h,))[0]:
        raise HTTPException(401, "Invalid API key")
    provider = os.getenv("DEEPAI_API_KEY", "")
    if not provider:
        raise HTTPException(500, "DEEPAI_API_KEY is not set on the server")
    today = time.strftime("%Y-%m-%d")
    # one statement, so parallel requests cannot pass the limit
    _, n = q("""UPDATE keys SET used=CASE WHEN day=? THEN used+1 ELSE 1 END, day=?
                WHERE hash=? AND active=1 AND (day<>? OR used<daily)""", (today, today, h, today))
    if not n:
        raise HTTPException(429, "Daily limit reached")
    req = urllib.request.Request("https://api.deepai.org/api/text2img",
        data=urllib.parse.urlencode({"text": g.prompt}).encode(), headers={"api-key": provider})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return {"image_url": json.load(r)["output_url"]}
    except urllib.error.HTTPError as e:
        raise HTTPException(502, "DeepAI error %s: %s" % (e.code, e.read()[:200].decode(errors="ignore")))
    except Exception as e:
        raise HTTPException(502, "DeepAI request failed: %s" % str(e)[:200])
