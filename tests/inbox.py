"""The "To-do" calendar: what Claude Duet does there shows in Day, and the other way round. Fake Google, nothing real is touched.
Run: python tests/inbox.py           (set CHROME=1 to use installed Chrome)"""
import os; os.environ.setdefault("PORT", "8767")
import asyncio, json, re, sys
from playwright.async_api import async_playwright
from sync import Google, at, iso, run, PORT
BOX = {"id": "box", "summary": "To-do", "accessRole": "owner"}
hexid = lambda i: "td" + i.encode().hex()
def T(title="Pick up trims", **k): return {"title": title, "pri": 2, "cal": "Personal", "est": 30, "status": "open", "order": 1, "createdAt": 1, "_u": 1, **k}
def E(id, title, date="2020-01-01", **k): return {"id": id, "cal": "box", "summary": title, "status": "confirmed", "start": {"date": date}, "end": {"date": date}, **k}

class Dev:
    async def open(s, b, g, todos=None, bare=False):
        s.ctx = await b.new_context(service_workers="block"); s.p = await s.ctx.new_page(); s.errs = []
        s.p.on("pageerror", lambda e: s.errs.append(str(e)))
        await s.p.route(re.compile(r"https://(?!www\.googleapis\.com)"), lambda r: r.abort())
        await s.p.route("https://accounts.google.com/**", lambda r: r.fulfill(content_type="text/javascript", body="window.google={accounts:{oauth2:{initTokenClient:()=>({requestAccessToken(){}}),revoke(){}}}}"))
        await s.p.route("https://www.googleapis.com/**", g.handle)
        seed = json.dumps({"data": {"cols": {"todos": todos or {}, "settings": {"main": {"lists": [{"id": "inbox", "name": "To-do", "color": ""}, {"id": "st", "name": "Studio", "color": ""}], "_u": 1}}}, "tomb": {}}, "fileId": None})
        if bare: seed = "null"
        await s.p.add_init_script("if(!localStorage.gTok){localStorage.gClientId='x.apps.googleusercontent.com';localStorage.gTok=JSON.stringify({token:'t',exp:Date.now()+36e5});localStorage.plannerStore=%s}" % json.dumps(seed))
        await s.p.goto(f"http://localhost:{PORT}/index.html"); await s.p.wait_for_timeout(4500); return s
    async def sync(s, ms=3500):
        await s.p.evaluate("document.dispatchEvent(new Event('visibilitychange'))"); await s.p.wait_for_timeout(ms)
    async def todos(s): return await s.p.evaluate("JSON.parse(localStorage.plannerStore).data.cols.todos||{}")

async def first_run(b):
    g = Google([]); d = await Dev().open(b, g, {"a": T(notes="black", list="st"), "z": T("Old", status="done", doneAt=1)})
    e = g.box; n = len(g.ev); await d.sync(); await d.sync()
    return d, len(g.cals) == 1 and "all-day" in g.cals[0]["description"] and len(e) == 1 and e[0]["id"] == hexid("a") and e[0]["description"] == "black\n\nList: Studio" and len(g.ev) == n and "To-do" not in await d.p.evaluate("[...document.querySelectorAll('select option')].map(o=>o.textContent).join()")
async def duet_adds(b):
    g = Google([E("duet1", "Buy <zips>", at(0).strftime("%Y-%m-%d"), description="<p>10 inch</p>list: studio"), E("duet2", "Later", at(9).strftime("%Y-%m-%d"))]); g.cals = [BOX]
    d = await Dev().open(b, g); t = await d.todos(); x = t.get("g-duet1", {}); txt = await d.p.inner_text("#main")
    return d, len(t) == 2 and x["title"] == "Buy <zips>" and x["notes"] == "10 inch" and x["list"] == "st" and "Buy <zips>" in txt and "Later" not in txt and len(g.ev) == 2
async def duet_edits(b):
    g = Google([]); d = await Dev().open(b, g, {"a": T(), "c": T("Call mill")}); e = {x["id"]: x for x in g.box}
    e[hexid("a")]["summary"] = "Pick up trims and zips"; e[hexid("c")]["summary"] = "✓ Call mill"; await d.sync(); t = await d.todos()
    return d, t["a"]["title"] == "Pick up trims and zips" and t["c"]["status"] == "done" and t["c"]["title"] == "Call mill" and len(g.box) == 1
async def duet_schedules(b):
    g = Google([]); d = await Dev().open(b, g, {"a": T(notes="black")}); e = g.box[0]
    e["start"], e["end"] = {"dateTime": iso(at(1, 14))}, {"dateTime": iso(at(1, 15))}; await d.sync(5000); t = (await d.todos())["a"]
    r = [x for x in g.ev if x["cal"] == "me" and x["status"] != "cancelled"]
    return d, len(r) == 1 and t["status"] == "scheduled" and t["eventId"] == r[0]["id"] and t["est"] == 60 and r[0]["start"]["dateTime"] == iso(at(1, 14)) and not g.box
async def two_devices(b):
    g = Google([]); d = await Dev().open(b, g, {"a": T()}); d2 = await Dev().open(b, g)
    g.ev.append(E("duet1", "New one")); e = next(x for x in g.box if x["id"] == hexid("a")); e["start"], e["end"] = {"dateTime": iso(at(1, 14))}, {"dateTime": iso(at(1, 15))}
    await asyncio.gather(d.sync(5000), d2.sync(5000)); await asyncio.gather(d.sync(), d2.sync()); a, c = await d.todos(), await d2.todos(); await d2.ctx.close()
    return d, len([x for x in g.ev if x["cal"] == "me" and x["status"] != "cancelled"]) == 1 and set(a) == set(c) == {"a", "g-duet1"} and a["a"]["status"] == c["a"]["status"] == "scheduled"
async def day_side(b):
    g = Google([]); d = await Dev().open(b, g, {"a": T(), "c": T("Call mill")})
    await d.p.evaluate("""() => { const s=[...document.querySelectorAll('.todo')].find(x=>x.textContent.includes('Call mill')); s.querySelector('[data-act=done],[data-act=check],button').click(); }""")
    await d.p.wait_for_timeout(4000); left = [x["summary"] for x in g.box]; await d.p.keyboard.press("Meta+z"); await d.p.wait_for_timeout(5000); back = sorted(x["summary"] for x in g.box)
    return d, left == ["Pick up trims"] and back == ["Call mill", "Pick up trims"] and (await d.todos())["c"]["status"] == "open"
async def duet_deletes(b):
    g = Google([]); d = await Dev().open(b, g, {"a": T(), "c": T("Keep")}); next(x for x in g.box if x["id"] == hexid("a"))["status"] = "cancelled"
    await d.sync(); early = (await d.todos())["a"]["status"]; await d.p.wait_for_timeout(21000); await d.sync(); t = await d.todos()
    return d, early == "open" and t["a"]["status"] == "done" and t["c"]["status"] == "open"
async def wiped(b):
    g = Google([]); d = await Dev().open(b, g, {f"a{i}": T(f"Item {i}") for i in range(8)}); n = len(g.box)
    for x in g.ev: x["status"] = "cancelled"
    await d.sync(5000); t = await d.todos()
    return d, n == 8 and len(g.box) == 8 and all(x["status"] == "open" for x in t.values())

async def fresh_device(b):
    g = Google([]); g.cals = [BOX]; mine = {"lists": [{"id": "inbox", "name": "To-do", "color": ""}, {"id": "st", "name": "Studio", "color": ""}], "homeAddr": "x", "_u": 5}
    g.drive = {"cols": {"todos": {"a": T(list="st")}, "settings": {"main": mine}}, "tomb": {}}
    d = await Dev().open(b, g, bare=True); m = g.drive["cols"]["settings"]["main"]
    return d, m["lists"] == mine["lists"] and m["homeAddr"] == "x" and m["todoCalId"] == "box" and g.box[0]["description"] == "List: Studio"

async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(**({"channel": "chrome"} if os.environ.get("CHROME") else {})); gate = asyncio.Semaphore(4)
        async def one(name, f):
            async with gate:
                try: d, ok = await f(b); ok = bool(ok) and not d.errs; why = d.errs
                except Exception as e: ok, why = False, repr(e)
            print("PASS" if ok else "FAIL", name, "" if ok else why); return ok
        r = await asyncio.gather(one("first run makes the calendar and fills it, then stays quiet", first_run), one("Duet adds to-dos: they land in the right list, future ones stay hidden", duet_adds),
            one("Duet renames and checks off", duet_edits), one("Duet gives a to-do a time: it becomes a real event", duet_schedules), one("two devices open: no doubles", two_devices),
            one("new device: settings and lists survive", fresh_device),
            one("check off in Day clears it from Google, undo brings it back", day_side), one("Duet deletes: checked off, after a grace period", duet_deletes), one("whole calendar emptied: put back, nothing lost", wiped))
        await b.close(); return all(r)
sys.exit(0 if run(main) else 1)
