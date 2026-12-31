"""Sync tests against a fake Google (Calendar + Drive). Nothing real is touched.
Covers edits made outside the app, e.g. by Claude Duet or in Google Calendar.
Run: python tests/sync.py            (set CHROME=1 to use installed Chrome)"""
import asyncio, json, os, re, subprocess, sys, time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse, parse_qs, unquote
from playwright.async_api import async_playwright
ROOT = os.environ.get("APP_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = int(os.environ.get("PORT", "8766"))
now = datetime.now().astimezone()
at = lambda days, h=10: (now + timedelta(days=days)).replace(hour=h, minute=0, second=0, microsecond=0)
iso = lambda d: d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
CORS = {"access-control-allow-origin": "*", "access-control-allow-headers": "*", "access-control-allow-methods": "*"}

NEW_ID = re.search(r'GOOGLE_WEB_ID = "([^"]+)"', open(os.path.join(ROOT, "index.html")).read())[1]

class Google:
    def __init__(s, events, list_delay=0, fail_patch=0, page=250):
        s.ev, s.delay, s.fail, s.page = events, list_delay, fail_patch, page
        s.drive, s.patches, s.cals, s.n = None, [], [], 0
    box = property(lambda s: [e for e in s.ev if e["cal"] == "box" and e["status"] != "cancelled"])
    async def handle(s, route):
        r = route.request; u = urlparse(r.url); q = parse_qs(u.query)
        async def out(obj, status=200): await route.fulfill(status=status, headers=CORS, content_type="application/json", body=json.dumps(obj))
        if r.method == "OPTIONS": return await route.fulfill(status=204, headers=CORS)
        if "/drive/v3/files" in u.path:
            if r.method == "PATCH": s.drive = json.loads(r.post_data); return await out({"id": "f"})
            if r.method == "POST": s.drive = json.loads(r.post_data.split("\r\n\r\n")[2].rsplit("\r\n--", 1)[0]); return await out({"id": "f"})
            if u.path.endswith("/f"): return await out(s.drive)
            return await out({"files": [{"id": "f"}] if s.drive else []})
        if u.path.endswith("/calendarList"):
            return await out({"items": [{"id": "me", "summary": "Personal", "primary": True, "accessRole": "owner"}, {"id": "fun", "summary": "Fun", "accessRole": "owner"}] + s.cals})
        if u.path.endswith("/calendars"):
            s.cals.append({"id": "box", "accessRole": "owner", **json.loads(r.post_data)}); return await out(s.cals[-1])
        m = re.search(r"/calendars/([^/]+)/events(?:/([^/]+))?$", u.path); cal, eid = unquote(m[1]), m[2]
        if eid:
            e = next((e for e in s.ev if e["id"] == eid and e["cal"] == cal), None)
            if not e: return await out({"error": {"message": "Not Found"}}, 404)
            if r.method == "DELETE":
                if e["status"] == "cancelled": return await out({"error": {"message": "gone"}}, 410)
                e["status"] = "cancelled"; return await route.fulfill(status=204, headers=CORS)
            if r.method == "PATCH":
                if s.fail: return await out({"error": {"message": "backend"}}, s.fail)
                b = json.loads(r.post_data); s.patches.append(b); e.update(b)
            return await out(e)
        if r.method == "POST":
            b = json.loads(r.post_data); s.n += 1; b.setdefault("id", f"new{s.n}")
            if any(e["id"] == b["id"] and e["cal"] == cal for e in s.ev): return await out({"error": {"message": "duplicate"}}, 409)
            s.ev.append({"status": "confirmed", **b, "cal": cal}); return await out(s.ev[-1])
        if "timeMin" not in q: return await out({"items": [e for e in s.ev if e["cal"] == cal and e["status"] != "cancelled"]})
        if s.delay: await asyncio.sleep(s.delay)
        lo, hi = q["timeMin"][0], q["timeMax"][0]
        L = [e for e in s.ev if e["cal"] == cal and e.get("status") != "cancelled" and "dateTime" in e["start"] and lo <= e["start"]["dateTime"] < hi]
        i = int(q.get("pageToken", ["0"])[0]); o = {"items": L[i:i + s.page]}
        if i + s.page < len(L): o["nextPageToken"] = str(i + s.page)
        await out(o)

def ev(id, start, cal="me", title="Pick up trims", **k):
    return {"id": id, "cal": cal, "summary": title, "status": "confirmed", "start": {"dateTime": iso(start)}, "end": {"dateTime": iso(start + timedelta(minutes=30))}, **k}
def todo(start, **k):
    return {"title": "Pick up trims", "pri": 2, "cal": "Personal", "calId": "me", "est": 30, "status": "scheduled", "eventId": "e1", "start": iso(start), "scheduledAt": 1, "order": 1, "createdAt": 1, "_u": 1, **k}
filler = [ev(f"x{i}", at(0, 8), title=f"Filler {i}") for i in range(3)]
same = lambda t, d: t.get("start") == iso(d)

CASES = {
 "moved to tomorrow in Google, slow network: stays tomorrow": (Google([ev("e1", at(1))], list_delay=3), todo(at(-1)), lambda t, g: t["status"] == "scheduled" and same(t, at(1)) and not g.patches),
 "carry over while Google is erroring: link is kept": (Google([ev("e1", at(-1))], fail_patch=503), todo(at(-1)), lambda t, g: t["status"] == "scheduled" and t["eventId"] == "e1"),
 "carry over works normally": (Google([ev("e1", at(-1))]), todo(at(-1)), lambda t, g: t["status"] == "scheduled" and same(t, at(0)) and len(g.patches) == 1),
 "check mark added in Google completes the to-do": (Google([ev("e1", at(1), title="✓ Pick up trims")]), todo(at(1)), lambda t, g: t["status"] == "done" and t["title"] == "Pick up trims"),
 "moved to another calendar in Google: to-do follows": (Google([ev("e1", at(1), cal="fun")]), todo(at(1)), lambda t, g: t["calId"] == "fun" and t["cal"] == "Fun" and t["status"] == "scheduled"),
 "moved months out in Google: not treated as deleted": (Google([ev("e1", at(120))]), todo(at(1)), lambda t, g: t["status"] == "scheduled" and same(t, at(120))),
 "event on a second page of results: not treated as deleted": (Google(filler + [ev("e1", at(1))], page=2), todo(at(1)), lambda t, g: t["status"] == "scheduled"),
 "deleted in Google: back to the list": (Google([ev("e1", at(1), status="cancelled")]), todo(at(1)), lambda t, g: t["status"] == "open" and not t["eventId"]),
 "late and deleted in Google: back to the list": (Google([ev("e1", at(-1), status="cancelled")]), todo(at(-1)), lambda t, g: t["status"] == "open" and not g.patches),
}
async def case(b, name, g, t, ok):
    ctx = await b.new_context(service_workers="block"); page = await ctx.new_page(); errs = []
    page.on("pageerror", lambda e: errs.append(str(e)))
    await page.route(re.compile(r"https://(?!www\.googleapis\.com)"), lambda r: r.abort())
    await page.route("https://accounts.google.com/**", lambda r: r.fulfill(content_type="text/javascript", body="window.google={accounts:{oauth2:{initTokenClient:()=>({requestAccessToken(){}}),revoke(){}}}}"))
    await page.route("https://www.googleapis.com/**", g.handle)
    seed = {"data": {"cols": {"todos": {"a": t}}, "tomb": {}}, "fileId": None}
    await page.add_init_script("if(!localStorage.gTok){localStorage.gClientId='x.apps.googleusercontent.com';localStorage.gTok=JSON.stringify({token:'t',exp:Date.now()+36e5});localStorage.plannerStore=%s}" % json.dumps(json.dumps(seed)))
    await page.goto(f"http://localhost:{PORT}/index.html")
    await page.wait_for_timeout(6500)
    got = await page.evaluate("JSON.parse(localStorage.plannerStore).data.cols.todos.a")
    try: good = bool(ok(got, g)) and not errs
    except Exception as e: good = False; errs.append(repr(e))
    print("PASS" if good else "FAIL", name, "" if good else {k: got.get(k) for k in ("status", "start", "calId", "eventId")}, errs or "")
    await ctx.close(); return good
async def moved(b, stale):
    """Coming from the old Google project: cached to-dos and lists join the new project's file, never a second one."""
    ctx = await b.new_context(service_workers="block"); page = await ctx.new_page(); g = Google([]); seen = []; posts = []
    t = lambda n: {"title": n, "pri": 2, "cal": "Personal", "est": 30, "status": "open", "order": 1, "createdAt": 1, "_u": 1}
    g.drive = {"cols": {"todos": {"b": t("From phone")}}, "tomb": {}}
    async def handle(route):
        r = route.request; p = urlparse(r.url).path
        if r.method != "OPTIONS": seen.append(r.headers.get("authorization"))
        if "/drive/" in p and r.method == "POST": posts.append(p)
        if p.endswith("/files/old"): return await route.fulfill(status=404, headers=CORS, content_type="application/json", body="{}")
        await g.handle(route)
    await page.route(re.compile(r"https://(?!www\\.googleapis\\.com)"), lambda r: r.abort())
    await page.route("https://www.googleapis.com/**", handle)
    seed = json.dumps({"data": {"cols": {"todos": {"a": t("From Mac")}, "settings": {"main": {"lists": [{"id": "inbox", "name": "To-do"}, {"id": "s", "name": "Studio"}], "_u": 1}}}, "tomb": {}}, "fileId": "old"})
    cid = "769990052915-old.apps.googleusercontent.com"
    extra = "localStorage.gProject='%s';localStorage.gClientId='%s';" % ((NEW_ID,) * 2) if stale else ""
    await page.add_init_script("if(!localStorage.seeded){localStorage.seeded=1;localStorage.gClientId='%s';localStorage.gTok=JSON.stringify({token:'oldtok',exp:Date.now()+36e5});localStorage.plannerStore=%s;%s}window.webkit={messageHandlers:{dayAuth:{postMessage:async m=>({token:'newtok',exp:Date.now()+36e5})}}}" % (cid, json.dumps(seed), extra))
    await page.goto(f"http://localhost:{PORT}/index.html"); await page.wait_for_timeout(5000)
    c = g.drive["cols"]; client = await page.evaluate("localStorage.gClientId")
    good = {"a", "b"} <= set(c["todos"]) and len(c["settings"]["main"]["lists"]) == 2 and not posts and client == NEW_ID and (stale or set(seen) == {"Bearer newtok"})
    print("PASS" if good else "FAIL", "moved to the new Google project" + (" (404 on old file)" if stale else ""), "" if good else (list(c["todos"]), posts, client, set(seen)))
    await ctx.close(); return good
async def native(b):
    """iPhone shell: page gets its token from the native bridge, and refreshes it itself when it runs out."""
    ctx = await b.new_context(service_workers="block"); page = await ctx.new_page(); g = Google([ev("e1", at(0, 12), title="Native event")]); seen = []
    async def handle(route):
        if route.request.method != "OPTIONS": seen.append(route.request.headers.get("authorization"))
        await g.handle(route)
    await page.route(re.compile(r"https://(?!www\.googleapis\.com)"), lambda r: r.abort())
    await page.route("https://www.googleapis.com/**", handle)
    # first token is already inside the refresh window, so the next call must ask the shell for another
    await page.add_init_script("let n=0;window.webkit={messageHandlers:{dayAuth:{postMessage:async m=>({token:'tok'+(++n),exp:Date.now()+(n==1?30000:36e5)})}}}")
    await page.goto(f"http://localhost:{PORT}/index.html"); await page.wait_for_timeout(3000)
    good = await page.evaluate("document.body.innerText.includes('Native event') && !document.body.innerText.includes('sign-in expired')") and set(seen) == {"Bearer tok2"}
    print("PASS" if good else "FAIL", "iPhone native sign-in: loads and refreshes silently", "" if good else set(seen))
    await ctx.close(); return good
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(**({"channel": "chrome"} if os.environ.get("CHROME") else {}))
        r = await asyncio.gather(*(case(b, n, *c) for n, c in CASES.items()), native(b), moved(b, False), moved(b, True))
        await b.close(); return all(r)
def run(main):
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(PORT), "--directory", ROOT], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try: time.sleep(1); return asyncio.run(main())
    finally: srv.terminate()
if __name__ == "__main__": sys.exit(0 if run(main) else 1)
