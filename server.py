"""A pretend donor website for trying the platform end to end — standalone.

    python server.py            # http://127.0.0.1:8770

Not part of the platform: no imports from it, no database, Python standard
library only. Its data lives in data.json next to this file (copied from
seed.json on first run; "إرجاع البيانات" in the control panel resets it).

Pages
  /            home
  /news        announcements, one <li> each          -> Scrapy (T10)
  /status      application statuses by reference     -> Playwright (T14, T24)
               needs the association's sign-in (mode "login"), or shows a CAPTCHA /
               an error instead, when the control panel says so
  /login       the association's sign-in page (username + password, session cookie)
  /apply       application form; sending it by hand returns a reference number
                                                       -> the Browser Extension (T16)
  /control     control panel: edit announcements and statuses, switch the portal mode,
               the association account, the session length and the sign-in log
  /robots.txt  allows everything (Scrapy obeys robots.txt)
"""
import html
import json
import os
import secrets
import sys
import threading
import time
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
DATA = HERE / "data.json"
SEED = HERE / "seed.json"
PORT = int(os.environ.get("DEMO_DONOR_PORT", "8770"))
BIND = os.environ.get("DEMO_DONOR_BIND", "0.0.0.0")     # all interfaces, so Codespaces can forward the port
HOST = "127.0.0.1"                                       # how the platform (same machine) reaches it
LOCK = threading.Lock()

STATUS_PRESETS = [
    ("تم التقديم", "المنصة تفهمها: مُقدَّم"),
    ("قيد الدراسة", "المنصة تفهمها: قيد المراجعة"),
    ("تمت الموافقة", "المنصة تفهمها: معتمد"),
    ("مرفوض", "المنصة تفهمها: مرفوض"),
    ("بانتظار استكمال المرفقات", "غير واضح: يروح لمراجعة الحالات"),
]
MODES = [
    ("login", "تطلب تسجيل دخول الجمعية (مثل البوابات الحقيقية)"),
    ("open", "صفحة الحالات مفتوحة بدون دخول"),
    ("login_captcha", "صفحة الدخول فيها CAPTCHA ورمز تحقق"),
    ("captcha", "صفحة الحالات تطلب CAPTCHA ورمز تحقق"),
    ("down", "الموقع معطّل (خطأ 503)"),
]
COOKIE = "nm_session"
SESSIONS: dict[str, float] = {}       # token -> expiry (time.time()); memory only
SIGN_INS: list[dict] = []             # last sign-in attempts, newest first (memory only)


# --- data ------------------------------------------------------------------

def load() -> dict:
    if not DATA.exists():
        DATA.write_text(SEED.read_text(encoding="utf-8"), encoding="utf-8")
    data = json.loads(DATA.read_text(encoding="utf-8"))
    seed = json.loads(SEED.read_text(encoding="utf-8"))
    for key in ("account", "session_minutes"):      # data.json from before the sign-in existed
        data.setdefault(key, seed[key])
    return data


# --- the association's sign-in ---------------------------------------------

def signed_in(cookie_header: str) -> bool:
    now = time.time()
    for part in (cookie_header or "").split(";"):
        name, _, value = part.strip().partition("=")
        if name == COOKIE and SESSIONS.get(value, 0) > now:
            return True
    return False


def new_session(data) -> str:
    token = secrets.token_urlsafe(24)
    SESSIONS[token] = time.time() + 60 * max(1, int(data["session_minutes"]))
    return token


def log_sign_in(result: str, agent: str) -> None:
    SIGN_INS.insert(0, {"at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "result": result,
                        "who": "المنصة (Playwright)" if "AlWafaaPlatform" in (agent or "") else "متصفح"})
    del SIGN_INS[30:]


def save(data: dict) -> None:
    tmp = DATA.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(DATA)


def e(text) -> str:
    return html.escape(str(text if text is not None else ""))


# --- page shell ------------------------------------------------------------

CSS = """
body{font-family:Tahoma,Arial,sans-serif;margin:0;background:#f7f4ee;color:#222}
header{background:#7a3e12;color:#fff;padding:14px 24px;display:flex;gap:24px;align-items:center;flex-wrap:wrap}
header b{font-size:18px} header a{color:#ffe9cf;text-decoration:none} header a:hover{text-decoration:underline}
main{max-width:860px;margin:24px auto;padding:0 16px}
.panel{background:#fff;border:1px solid #e3d9cc;border-radius:8px;padding:16px 20px;margin-bottom:16px}
table{border-collapse:collapse;width:100%} td,th{border:1px solid #e3d9cc;padding:8px 10px;text-align:right}
th{background:#fbf6ef} label{display:block;font-weight:bold;margin:10px 0 4px}
input,textarea,select{width:100%;padding:6px;box-sizing:border-box;font:inherit}
.row{display:flex;gap:8px;align-items:center} .row input[type=checkbox],.row input[type=radio]{width:auto}
button{padding:7px 14px;border:0;border-radius:6px;background:#7a3e12;color:#fff;font:inherit;cursor:pointer}
button.light{background:#efe3d3;color:#4a2508} .muted{color:#7a6a58;font-size:13px}
.banner{background:#fff3cd;border:1px solid #e6c36a;padding:8px 12px;border-radius:6px;font-size:13px}
.ok{background:#e7f6ec;border:1px solid #9fd3b0;padding:10px 12px;border-radius:6px}
ul.items li{margin:8px 0;line-height:1.7} small{color:#7a6a58}
"""


def page(title: str, body: str, data: dict) -> str:
    return f"""<!DOCTYPE html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8"><title>{e(title)} — {e(data['donor_name'])}</title>
<meta name="viewport" content="width=device-width, initial-scale=1"><style>{CSS}</style></head>
<body><header><b>{e(data['donor_name'])}</b>
<a href="/">الرئيسية</a><a href="/news">الأخبار والإعلانات</a><a href="/apply">تقديم طلب</a>
<a href="/status">حالة الطلبات</a><a href="/control">لوحة التحكم التجريبية</a></header>
<main><p class="banner">موقع جهة مانحة <b>وهمية</b> للتجربة فقط. ما فيه أي إرسال حقيقي.</p>{body}</main></body></html>"""


# --- public pages ----------------------------------------------------------

def home(data):
    return page("الرئيسية", f"""<div class="panel"><h1>مرحباً بكم في {e(data['donor_name'])}</h1>
<p>نستقبل طلبات الدعم من الجمعيات الأهلية عبر <a href="/apply">نموذج التقديم</a>،
ويمكن متابعة الطلبات من <a href="/status">صفحة حالة الطلبات</a>.</p>
<h2>للتجربة مع المنصة</h2><ul>
<li><b>Scrapy (رصد الإعلانات):</b> أضيفي <code dir="ltr">http://{HOST}:{PORT}/news</code> مصدر رصد للجهة.</li>
<li><b>Playwright (متابعة الحالة):</b> حطي <code dir="ltr">http://{HOST}:{PORT}/status</code> «بوابة التقديم» للجهة.</li>
<li><b>إضافة المتصفح:</b> افتحي <code dir="ltr">http://{HOST}:{PORT}/apply</code> واضغطي أيقونة الإضافة.</li>
<li><b>لوحة التحكم:</b> <a href="/control">/control</a> تغيّرين منها الإعلانات والحالات ووضع البوابة.</li>
</ul></div>""", data)


def news(data):
    items = "".join(f"<li>{e(a['text'])} <small>({e(a['date'])})</small></li>"
                    for a in sorted(data["announcements"], key=lambda a: a["date"], reverse=True))
    return page("الأخبار والإعلانات", f"""<div class="panel"><h1>الأخبار والإعلانات</h1>
<ul class="items">{items or '<li>لا توجد إعلانات حالياً.</li>'}</ul></div>""", data)


LOGIN_FORM = """<div class="panel"><h1>تسجيل دخول الجمعيات</h1>{note}
<form method="post" action="/login">{captcha}
<label for="u">البريد الإلكتروني</label><input id="u" name="username" type="email" dir="ltr" autocomplete="username">
<label for="p">كلمة المرور</label><input id="p" name="password" type="password" dir="ltr" autocomplete="current-password">
<p><button type="submit">تسجيل الدخول</button></p></form>
<p class="muted">حساب التجربة يتغيّر من <a href="/control">لوحة التحكم</a>.</p></div>"""
LOGIN_CAPTCHA = """<div class="g-recaptcha" data-sitekey="demo">[ CAPTCHA ]</div>
<label>أدخلي رمز التحقق المرسل إلى جوالك <input name="otp"></label>"""


def login_page(data, error="", ended=False):
    note = ""
    if error:
        note = f"<p class='banner'>{e(error)}</p>"
    elif ended:
        note = "<p class='muted'>سجّلي دخولك بحساب الجمعية عشان تشوفين حالة طلباتكم.</p>"
    captcha = LOGIN_CAPTCHA if data["portal_mode"] == "login_captcha" else ""
    return page("تسجيل الدخول", LOGIN_FORM.format(note=note, captcha=captcha), data)


def status_page(data, cookie=""):
    mode = data["portal_mode"]
    if mode in ("login", "login_captcha") and not signed_in(cookie):
        return 200, login_page(data, ended=True)
    if mode == "captcha":
        return 200, page("تحقق", """<div class="panel"><h1>تحقق قبل المتابعة</h1>
<form><div class="g-recaptcha" data-sitekey="demo">[ CAPTCHA ]</div>
<label>أدخلي رمز التحقق المرسل إلى جوالك <input name="otp"></label>
<button type="button">متابعة</button></form></div>""", data)
    if mode == "down":
        return 503, page("الخدمة غير متاحة", "<div class='panel'><h1>الخدمة غير متاحة مؤقتاً</h1></div>", data)
    rows = "".join(f"<tr><td dir='ltr'>{e(a['reference'])}</td><td>{e(a['title'])}</td>"
                   f"<td>{e(a['organization'])}</td><td class='status'>{e(a['status'])}</td></tr>"
                   for a in data["applications"])
    return 200, page("حالة الطلبات", f"""<div class="panel"><h1>حالة الطلبات</h1>
<table><thead><tr><th>الرقم المرجعي</th><th>عنوان الطلب</th><th>الجهة المتقدمة</th><th>الحالة</th></tr></thead>
<tbody>{rows or '<tr><td colspan=4>لا توجد طلبات.</td></tr>'}</tbody></table></div>""", data)


APPLY_FORM = """<div class="panel"><h1>نموذج طلب دعم</h1>
<p class="muted">عبّي الحقول ثم اضغطي «إرسال الطلب» بنفسك. إضافة المتصفح ما تضغطه.</p>
<form method="post" action="/apply">
<label for="org">اسم الجمعية</label><input id="org" name="organization_name" required>
<label for="lic">رقم الترخيص</label><input id="lic" name="license_number">
<label for="city">المدينة</label><select id="city" name="city"><option value="">اختر</option>
<option>الرياض</option><option>جدة</option><option>الدمام</option><option>مكة المكرمة</option></select>
<label for="email">البريد الإلكتروني</label><input id="email" name="email" type="email">
<label for="phone">رقم الجوال</label><input id="phone" name="phone">
<label for="pname">اسم المشروع</label><input id="pname" name="project_name">
<label for="pdesc">وصف المشروع</label><textarea id="pdesc" name="project_description" rows="3"></textarea>
<label for="title">عنوان الطلب</label><input id="title" name="application_title" required>
<label for="details">تفاصيل الطلب</label><textarea id="details" name="application_details" rows="3"></textarea>
<label for="budget">الميزانية المطلوبة (ريال)</label><input id="budget" name="budget" type="number">
<label for="file">خطاب التغطية (مرفق)</label><input id="file" name="cover_letter" type="file">
<div class="row" style="margin-top:12px"><input id="agree" type="checkbox" name="agree" required>
<label for="agree" style="margin:0">أقر بصحة البيانات</label></div>
<p><button type="submit" id="submit">إرسال الطلب</button></p></form></div>"""


def apply_get(data):
    return page("تقديم طلب", APPLY_FORM, data)


def apply_post(data, form):
    title = (form.get("application_title") or "").strip()
    org = (form.get("organization_name") or "").strip()
    if not title or not org:
        return page("تقديم طلب", "<p class='banner'>اسم الجمعية وعنوان الطلب مطلوبة.</p>" + APPLY_FORM, data)
    ref = f"NM-{date.today().year}-{data['next_reference']:04d}"
    data["next_reference"] += 1
    data["applications"].append({"reference": ref, "organization": org, "title": title,
                                 "status": "تم التقديم", "submitted_at": date.today().isoformat()})
    save(data)
    return page("تم الاستلام", f"""<div class="panel ok"><h1>تم استلام طلبك</h1>
<p>الرقم المرجعي: <b dir="ltr">{e(ref)}</b> — احفظيه وسجّليه في المنصة («تسجيل التقديم»).</p>
<p><a href="/status">متابعة حالة الطلبات</a></p></div>""", data)


# --- control panel ---------------------------------------------------------

def control(data, notice=""):
    anns = "".join(f"""<tr><td><form method="post" action="/control/announcement" class="row">
<input type="hidden" name="id" value="{a['id']}"><input name="date" type="date" value="{e(a['date'])}" style="width:150px">
<input name="text" value="{e(a['text'])}"><button>حفظ</button>
<button class="light" name="delete" value="1">حذف</button></form></td></tr>""" for a in data["announcements"])
    presets = "".join(f"<option value='{e(s)}'>{e(s)} — {e(h)}</option>" for s, h in STATUS_PRESETS)
    apps = "".join(f"""<tr><td dir="ltr">{e(a['reference'])}</td><td>{e(a['title'])}<br><small>{e(a['organization'])}</small></td>
<td><form method="post" action="/control/status" class="row"><input type="hidden" name="reference" value="{e(a['reference'])}">
<input name="status" value="{e(a['status'])}" list="presets"><button>حفظ</button>
<button class="light" name="delete" value="1">حذف</button></form></td></tr>""" for a in data["applications"])
    modes = "".join(f"""<label class="row" style="font-weight:normal"><input type="radio" name="mode" value="{m}"
{'checked' if data['portal_mode'] == m else ''}> {e(t)}</label>""" for m, t in MODES)
    ok = f"<p class='ok'>{e(notice)}</p>" if notice else ""
    sign_ins = "".join(f"<tr><td dir='ltr'>{e(s['at'])}</td><td>{e(s['who'])}</td><td>{e(s['result'])}</td></tr>"
                       for s in SIGN_INS) or "<tr><td colspan=3 class='muted'>ما فيه محاولات للحين.</td></tr>"
    return page("لوحة التحكم التجريبية", f"""{ok}
<div class="panel"><h2>الإعلانات (صفحة /news — Scrapy)</h2>
<p class="muted">جرّبي نصوص فيها «فتح باب التقديم» أو «تم إغلاق باب التقديم» مع اسم فرصة مسجلة في المنصة لنفس الجهة،
أو كلمات مثل «قريباً» و«سيتم» عشان تطلع غير مؤكدة.</p>
<table>{anns}</table>
<form method="post" action="/control/announcement" class="row" style="margin-top:10px">
<input name="date" type="date" value="{date.today().isoformat()}" style="width:150px">
<input name="text" placeholder="نص إعلان جديد"><button>إضافة</button></form></div>
<div class="panel"><h2>حالة الطلبات (صفحة /status — Playwright)</h2>
<p class="muted">حطي الرقم المرجعي نفسه في الطلب داخل المنصة، ثم غيّري الحالة هنا وشغّلي «فحص الحالات الآن».</p>
<datalist id="presets">{presets}</datalist>
<table><tr><th>المرجع</th><th>الطلب</th><th>الحالة</th></tr>{apps}</table>
<form method="post" action="/control/application" class="row" style="margin-top:10px">
<input name="reference" placeholder="رقم مرجعي (اختياري)" dir="ltr" style="width:170px">
<input name="title" placeholder="عنوان الطلب"><input name="status" placeholder="الحالة" list="presets" style="width:180px">
<button>إضافة</button></form></div>
<div class="panel"><h2>وضع بوابة الطلبات</h2><form method="post" action="/control/mode">{modes}
<p><button>حفظ الوضع</button></p></form></div>
<div class="panel"><h2>حساب الجمعية في البوابة (لتجربة الدخول الآلي — T24)</h2>
<p class="muted">هذا اللي تحطينه في المنصة ← صفحة الجهة ← «بيانات دخول بوابة المانح». غيّري كلمة المرور هنا عشان تجربين «الدخول مرفوض».</p>
<form method="post" action="/control/account">
<label>رابط صفحة الدخول</label><input value="http://{HOST}:{PORT}/login" dir="ltr" readonly>
<label>البريد الإلكتروني</label><input name="username" value="{e(data['account']['username'])}" dir="ltr">
<label>كلمة المرور</label><input name="password" value="{e(data['account']['password'])}" dir="ltr">
<label>مدة الجلسة بالدقائق</label><input name="session_minutes" type="number" min="1" value="{e(data['session_minutes'])}" style="width:120px">
<p><button>حفظ الحساب</button></p></form>
<form method="post" action="/control/sign-out"><p class="muted">جلسات مفتوحة الحين: {sum(1 for v in SESSIONS.values() if v > time.time())}.
إنهاء الجلسات يخلّي المنصة تسجّل دخول من جديد في الفحص الجاي.</p><button class="light">إنهاء كل الجلسات</button></form>
<h3>آخر محاولات الدخول</h3><table><tr><th>الوقت</th><th>من</th><th>النتيجة</th></tr>{sign_ins}</table></div>
<div class="panel"><h2>إرجاع البيانات</h2><form method="post" action="/control/reset">
<p class="muted">يرجّع الإعلانات والطلبات ووضع البوابة لبداية التجربة.</p><button class="light">إرجاع البيانات الأولية</button></form></div>
""", data)


def control_post(path, data, form):
    if path == "/control/announcement":
        text = (form.get("text") or "").strip()
        day = form.get("date") or date.today().isoformat()
        aid = form.get("id")
        if aid:
            data["announcements"] = [a for a in data["announcements"] if str(a["id"]) != aid or not form.get("delete")]
            for a in data["announcements"]:
                if str(a["id"]) == aid and text:
                    a.update(text=text, date=day)
            msg = "تم حذف الإعلان." if form.get("delete") else "تم حفظ الإعلان."
        elif text:
            new_id = max([a["id"] for a in data["announcements"]] + [0]) + 1
            data["announcements"].append({"id": new_id, "text": text, "date": day})
            msg = "تمت إضافة الإعلان."
        else:
            msg = "اكتبي نص الإعلان."
    elif path == "/control/status":
        ref = form.get("reference")
        if form.get("delete"):
            data["applications"] = [a for a in data["applications"] if a["reference"] != ref]
            msg = f"تم حذف {ref}."
        else:
            for a in data["applications"]:
                if a["reference"] == ref:
                    a["status"] = (form.get("status") or "").strip() or a["status"]
            msg = f"تم حفظ حالة {ref}."
    elif path == "/control/application":
        ref = (form.get("reference") or "").strip()
        if not ref:
            ref = f"NM-{date.today().year}-{data['next_reference']:04d}"
            data["next_reference"] += 1
        if any(a["reference"] == ref for a in data["applications"]):
            return "هذا الرقم المرجعي موجود."
        data["applications"].append({"reference": ref, "organization": "جمعية الوفاء الأسرية",
                                     "title": (form.get("title") or "").strip() or "طلب تجريبي",
                                     "status": (form.get("status") or "").strip() or "تم التقديم",
                                     "submitted_at": date.today().isoformat()})
        msg = f"تمت إضافة الطلب {ref}."
    elif path == "/control/mode":
        if form.get("mode") in dict(MODES):
            data["portal_mode"] = form["mode"]
        msg = "تم حفظ وضع البوابة: " + dict(MODES)[data["portal_mode"]]
    elif path == "/control/account":
        user = (form.get("username") or "").strip()
        password = form.get("password") or ""
        if not user or not password:
            return "البريد وكلمة المرور مطلوبة."
        changed = (user, password) != (data["account"]["username"], data["account"]["password"])
        data["account"] = {"username": user, "password": password}
        try:
            data["session_minutes"] = max(1, int(form.get("session_minutes") or data["session_minutes"]))
        except ValueError:
            pass
        if changed:
            SESSIONS.clear()          # a new password ends the open sessions, like a real portal
        msg = "تم حفظ حساب الجمعية." + (" وانتهت الجلسات المفتوحة." if changed else "")
    elif path == "/control/sign-out":
        SESSIONS.clear()
        msg = "انتهت كل الجلسات."
    elif path == "/control/reset":
        data.clear()
        data.update(json.loads(SEED.read_text(encoding="utf-8")))
        SESSIONS.clear()
        SIGN_INS.clear()
        msg = "رجعت البيانات الأولية."
    else:
        return None
    save(data)
    return msg


# --- HTTP ------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "DemoDonor/1.0"

    def _send(self, code: int, body: str, ctype: str = "text/html; charset=utf-8") -> None:
        raw = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _redirect(self, to: str, cookie: str = "") -> None:
        self.send_response(303)
        self.send_header("Location", to)
        if cookie:
            self.send_header("Set-Cookie", f"{COOKIE}={cookie}; Path=/; HttpOnly; SameSite=Lax")
        self.end_headers()

    def do_GET(self):
        url = urlparse(self.path)
        with LOCK:
            data = load()
            if url.path == "/robots.txt":
                return self._send(200, "User-agent: *\nAllow: /\n", "text/plain; charset=utf-8")
            if url.path == "/":
                return self._send(200, home(data))
            if url.path == "/news":
                return self._send(200, news(data))
            if url.path == "/status":
                return self._send(*status_page(data, self.headers.get("Cookie", "")))
            if url.path == "/login":
                return self._send(200, login_page(data))
            if url.path == "/apply":
                return self._send(200, apply_get(data))
            if url.path == "/control":
                notice = parse_qs(url.query).get("notice", [""])[0]
                return self._send(200, control(data, notice))
        self._send(404, "<h1>404</h1>")

    def do_POST(self):
        url = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        ctype = self.headers.get("Content-Type", "")
        raw = self.rfile.read(min(length, 2_000_000))
        if "multipart/form-data" in ctype:
            form = _multipart_fields(raw, ctype)
        else:
            form = {k: v[0] for k, v in parse_qs(raw.decode("utf-8", "replace")).items()}
        with LOCK:
            data = load()
            if url.path == "/apply":
                return self._send(200, apply_post(data, form))
            if url.path == "/login":
                agent = self.headers.get("User-Agent", "")
                if data["portal_mode"] == "login_captcha" and not (form.get("otp") or "").strip():
                    log_sign_in("مرفوض: ما أُدخل رمز التحقق", agent)
                    return self._send(200, login_page(data, "أدخلي رمز التحقق المرسل إلى جوالك."))
                if (form.get("username") or "").strip() == data["account"]["username"] \
                        and form.get("password") == data["account"]["password"]:
                    log_sign_in("نجح", agent)
                    return self._redirect("/status", new_session(data))
                log_sign_in("مرفوض: البريد أو كلمة المرور غير صحيحة", agent)
                return self._send(200, login_page(data, "البريد الإلكتروني أو كلمة المرور غير صحيحة."))
            msg = control_post(url.path, data, form)
        if msg is None:
            return self._send(404, "<h1>404</h1>")
        from urllib.parse import quote
        self._redirect(f"/control?notice={quote(msg)}")

    def log_message(self, fmt, *args):
        sys.stderr.write("[demo-donor] " + (fmt % args) + "\n")


def _multipart_fields(raw: bytes, ctype: str) -> dict:
    """Text fields only (the form has a file input; its content is ignored)."""
    boundary = ctype.split("boundary=")[-1].strip('"').encode()
    out = {}
    for part in raw.split(b"--" + boundary):
        head, _, body = part.partition(b"\r\n\r\n")
        if b'name="' not in head or b"filename=" in head:
            continue
        name = head.split(b'name="')[1].split(b'"')[0].decode()
        out[name] = body.rstrip(b"\r\n-").decode("utf-8", "replace")
    return out


def main():
    server = ThreadingHTTPServer((BIND, PORT), Handler)
    print(f"Demo donor site: http://{HOST}:{PORT}/   (control panel: /control)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
