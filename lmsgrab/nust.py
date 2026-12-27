"""Sign in to the NUST LMS through AMS (ams.nust.edu.pk).

AMS asks for the NUST username and password, then a picture check (6
characters) or a 6-digit phone code, then opens the LMS already signed in.
The phone code is made here from the saved setup key, so only the picture
check needs a person.
"""
import base64
import hashlib
import hmac
import html as _html
import re
import struct
import time
import urllib.parse

from .client import LMSError
from .session import forms, hidden_fields, page_text

AMS = "https://ams.nust.edu.pk/"
NUST_HOSTS = {"lms.nust.edu.pk"}


def uses_ams(url):
    return urllib.parse.urlparse(url).hostname in NUST_HOSTS


def totp(secret, at=None, step=30, digits=6):
    """The 6-digit code an authenticator app shows for this setup key."""
    key = re.sub(r"[\s-]", "", secret).upper()
    key = base64.b32decode(key + "=" * (-len(key) % 8))
    counter = int((at if at is not None else time.time()) // step)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    o = digest[-1] & 15
    return str((struct.unpack(">I", digest[o:o + 4])[0] & 0x7FFFFFFF) % 10 ** digits).zfill(digits)


def _message(h):
    """The red message AMS shows, if any."""
    for m in re.finditer(r'<(div|p|span)\b[^>]*(class="[^"]*(alert|error|danger|nx-msg|notice|flash)'
                         r'[^"]*"|role="alert")[^>]*>(.*?)</\1>', h, flags=re.S | re.I):
        t = page_text(m.group(4))
        if t:
            return t
    return ""


class AMSLogin:
    """One sign-in. Call start(), then answer() while step is 'captcha' or
    'code', then open_lms(). The page is kept so the steps can run in
    separate commands (save with dump(), restore with load())."""

    def __init__(self, browser):
        self.br = browser
        self.url = ""
        self.html = ""
        self.step = None
        self.new_secret = None

    def dump(self):
        return {"url": self.url, "html": self.html, "step": self.step}

    def load(self, saved):
        self.url, self.html, self.step = saved["url"], saved["html"], saved["step"]
        return self

    def _see(self, r):
        self.url, self.html = r.url, r.text
        path = urllib.parse.urlparse(r.url).path
        h = r.text
        if path.endswith("/portal.php"):
            self.step = "done"
        elif 'name="captcha"' in h:
            self.step = "captcha"
        elif self._code_form():
            self.step = "code"
            self._grab_setup_key()
        elif path.endswith("/login.php") or path == "/":
            msg = _message(h) or "AMS did not accept the username or password."
            raise LMSError(msg)
        else:
            raise LMSError("AMS showed a page this tool does not know: " + r.url)
        return self.step

    def start(self, username, password):
        self.br.clear()
        r = self.br.open(AMS + "login.php")
        if urllib.parse.urlparse(r.url).path.endswith("/portal.php"):
            return self._see(r)
        f = next((f for f in forms(r.text) if any(i["name"] == "password" for i in f["inputs"])), None)
        if not f:
            raise LMSError("The AMS sign-in page has changed. This tool needs an update.")
        fields = hidden_fields(f)
        for i in f["inputs"]:
            if i["name"] and i["type"] == "text" and i["name"] != "username":
                fields[i["name"]] = ""  # the box people never see must stay empty
        fields.update({"username": username, "password": password})
        r = self.br.open(urllib.parse.urljoin(r.url, f["action"] or "login.php"), fields,
                         {"Referer": AMS + "login.php", "Origin": AMS.rstrip("/")})
        return self._see(r)

    def captcha_image(self):
        """The picture's bytes (PNG)."""
        m = re.search(r'captcha\.php\?id=([0-9A-Za-z]+)', self.html)
        if not m:
            raise LMSError("AMS did not show a picture.")
        r = self.br.open(AMS + "captcha.php?id=" + m.group(1), headers={"Referer": self.url})
        return r.body

    def new_captcha(self):
        f = next((f for f in forms(self.html)
                  if any(i["name"] == "action" and i["value"] == "new" for i in f["inputs"])), None)
        if f:
            r = self.br.open(urllib.parse.urljoin(self.url, f["action"]), hidden_fields(f),
                             {"Referer": self.url, "Origin": AMS.rstrip("/")})
            self._see(r)

    def _code_form(self):
        for f in forms(self.html):
            for i in f["inputs"]:
                if i["name"] and i["type"] in ("text", "tel", "number", "password") \
                        and i["name"] not in ("username", "password", "captcha", "nx_hp_field"):
                    return f, i["name"]
        return None

    def _grab_setup_key(self):
        """First sign-in: AMS shows a setup key for the phone app. Keep it."""
        h = _html.unescape(self.html)
        m = re.search(r"otpauth://totp/[^\"'<>\s]+", h)
        if m:
            q = urllib.parse.parse_qs(urllib.parse.urlparse(m.group(0)).query)
            if q.get("secret"):
                self.new_secret = q["secret"][0]
                return
        m = re.search(r"\b([A-Z2-7]{4}(?:[ -]?[A-Z2-7]{4}){3,})\b", page_text(self.html))
        if m and re.search(r"(setup|set-up|set up|copy) key|scan", h, flags=re.I):
            self.new_secret = re.sub(r"[ -]", "", m.group(1))

    def answer(self, value):
        """Send the picture's characters or the 6-digit code."""
        if self.step == "captcha":
            f = next(f for f in forms(self.html) if any(i["name"] == "captcha" for i in f["inputs"]))
            fields = hidden_fields(f)
            fields["captcha"] = value.strip()
        elif self.step == "code":
            f, name = self._code_form()
            fields = hidden_fields(f)
            fields[name] = re.sub(r"\D", "", value)
            for i in f["inputs"]:
                if i["type"] == "checkbox" and i["name"] and re.search(r"trust|remember", i["name"], re.I):
                    fields[i["name"]] = i["value"] or "1"  # trust this computer for 7 days
        else:
            raise LMSError("Nothing to answer.")
        before = self.step
        r = self.br.open(urllib.parse.urljoin(self.url, f["action"] or "verify.php"), fields,
                         {"Referer": self.url, "Origin": AMS.rstrip("/")})
        step = self._see(r)
        if step == before:
            raise WrongAnswer(_message(self.html) or "That was not right. Try again.")
        return step

    def open_lms(self, lms_url):
        """Follow the LMS tile. Returns the LMS dashboard page."""
        r = self.br.open(AMS + "lms-login.php", headers={"Referer": AMS + "portal.php"})
        if urllib.parse.urlparse(r.url).hostname != urllib.parse.urlparse(lms_url).hostname:
            raise LMSError("AMS did not open the LMS. " + (_message(r.text) or ""))
        return r


class WrongAnswer(LMSError):
    pass
