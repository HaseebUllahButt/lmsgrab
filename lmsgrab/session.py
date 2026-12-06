"""Use the LMS the way a web browser does: with the sign-in cookie, not an app key.

NUST moved LMS sign-in to AMS (ams.nust.edu.pk) and turned off the app keys
the old client used. After an AMS sign-in the LMS gives a normal browser
session. WebClient reads courses, files and assignments through that session
and offers the same methods as MoodleClient, so the rest of the tool does not
change.
"""
import html as _html
import http.cookiejar
import json
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime

from .client import LMSError, _build_ssl_context, _fetch_missing_intermediate

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


class SignInNeeded(LMSError):
    """The saved sign-in ended. The student must sign in again."""

    def __init__(self, msg="Your LMS sign-in has ended. Run:  lms login"):
        super().__init__(msg)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


class Response:
    def __init__(self, url, status, headers, body=b"", raw=None):
        self.url, self.status, self.headers, self.body, self.raw = url, status, headers, body, raw

    @property
    def text(self):
        return self.body.decode("utf-8", errors="replace")


class Browser:
    """Cookies, redirects and this server's connection quirks, in one place."""

    def __init__(self, cookie_file=None, user_agent=UA):
        self.cookie_file = cookie_file
        self.jar = http.cookiejar.LWPCookieJar(cookie_file) if cookie_file \
            else http.cookiejar.CookieJar()
        if cookie_file and os.path.exists(cookie_file):
            try:
                self.jar.load(ignore_discard=True, ignore_expires=True)
            except (OSError, http.cookiejar.LoadError):
                pass
        self.user_agent = user_agent
        self._ctx = {}
        self._lock = threading.Lock()

    def _opener(self, host):
        if host not in self._ctx:
            self._ctx[host] = _build_ssl_context(host)
        return urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar), _NoRedirect,
            urllib.request.HTTPSHandler(context=self._ctx[host]))

    def open(self, url, data=None, headers=None, follow=True, stream=False):
        """Fetch a page. data: a dict (form) or bytes. Follows redirects unless
        follow=False. stream=True returns the open response in .raw."""
        if isinstance(data, dict):
            data = urllib.parse.urlencode(data).encode()
        for _ in range(15):
            h = {"User-Agent": self.user_agent}
            h.update(headers or {})
            req = urllib.request.Request(url, data=data, headers=h)
            host = urllib.parse.urlparse(url).hostname
            try:
                try:
                    resp = self._opener(host).open(req, timeout=120)
                except urllib.error.URLError as e:
                    if isinstance(getattr(e, "reason", None), ssl.SSLCertVerificationError):
                        _fetch_missing_intermediate(host)
                        self._ctx.pop(host, None)
                        resp = self._opener(host).open(req, timeout=120)
                    else:
                        raise
            except urllib.error.HTTPError as e:
                resp = e
            status = getattr(resp, "status", None) or resp.code
            loc = resp.headers.get("Location")
            if status in (301, 302, 303, 307, 308) and loc:
                resp.close()
                self.save()
                if not follow:
                    return Response(url, status, resp.headers)
                url = urllib.parse.urljoin(url, loc)
                if status not in (307, 308):
                    data = None
                continue
            if stream:
                return Response(url, status, resp.headers, raw=resp)
            body = resp.read()
            resp.close()
            self.save()
            return Response(url, status, resp.headers, body)
        raise LMSError("The site sent too many redirects.")

    def save(self):
        if not self.cookie_file:
            return
        with self._lock:
            self.jar.save(ignore_discard=True, ignore_expires=True)
        try:
            os.chmod(self.cookie_file, 0o600)
        except OSError:
            pass

    def clear(self):
        self.jar.clear()
        self.save()


# ---- small page helpers ---------------------------------------------------
def page_text(h):
    h = re.sub(r"<(script|style|svg)\b.*?</\1>", " ", h, flags=re.S | re.I)
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", h))).strip()


def _attr(tag, name):
    m = re.search(r'\b%s\s*=\s*"([^"]*)"' % name, tag) or \
        re.search(r"\b%s\s*=\s*'([^']*)'" % name, tag)
    return _html.unescape(m.group(1)) if m else None


def forms(h):
    """Every form on a page: [{'action','tag','inputs':[{name,type,value,tag}], 'html'}]."""
    out = []
    for m in re.finditer(r"<form\b[^>]*>.*?</form>", h, flags=re.S | re.I):
        f = m.group(0)
        tag = re.match(r"<form\b[^>]*>", f, flags=re.I).group(0)
        inputs = []
        for t in re.findall(r"<input\b[^>]*>", f, flags=re.S | re.I):
            inputs.append({"name": _attr(t, "name"), "type": (_attr(t, "type") or "text").lower(),
                           "value": _attr(t, "value") or "", "tag": t})
        out.append({"action": _attr(tag, "action") or "", "tag": tag, "inputs": inputs, "html": f})
    return out


def hidden_fields(form):
    return {i["name"]: i["value"] for i in form["inputs"]
            if i["name"] and i["type"] == "hidden"}


# ---- the LMS through a browser session -----------------------------------
_PLUGINFILE = re.compile(r"https?://[^\"'<>\s]+?/pluginfile\.php/[^\"'<>\s]+")


class WebClient:
    """Same methods as MoodleClient, but over a signed-in browser session."""

    token = None

    def __init__(self, base_url, browser, userid=None, name=None, on_expired=None):
        self.base_url = base_url.rstrip("/")
        self.host = urllib.parse.urlparse(self.base_url).hostname
        self.br = browser
        self.userid = userid
        self.name = name
        self.on_expired = on_expired  # called once to sign in again, returns True on success
        self._sesskey = None

    # -- basics ------------------------------------------------------------
    def _signed_out(self, r):
        host = urllib.parse.urlparse(r.url).hostname
        return host != self.host or "/login/index.php" in r.url

    def _retry(self, fn):
        try:
            return fn()
        except SignInNeeded:
            if self.on_expired and self.on_expired():
                self._sesskey = None
                self.on_expired = None
                return fn()
            raise

    def page(self, path):
        return self._retry(lambda: self._page(path))

    def _page(self, path):
        url = path if path.startswith("http") else self.base_url + path
        r = self.br.open(url)
        if self._signed_out(r):
            raise SignInNeeded()
        if r.status >= 400 and "text/html" not in (r.headers.get("Content-Type") or ""):
            raise LMSError(f"The LMS answered {r.status} for {path}")
        return r

    def _load_sesskey(self):
        r = self._page("/my/")
        m = re.search(r'"sesskey":"([^"]+)"', r.text)
        if not m:
            raise SignInNeeded()
        self._sesskey = m.group(1)
        u = re.search(r'"userId":(\d+)', r.text)
        if u:
            self.userid = int(u.group(1))
        n = re.search(r'class="userinitials[^"]*" title="([^"]+)"', r.text)
        if n:
            self.name = _html.unescape(n.group(1).strip())
        return r

    def ajax(self, function, args=None):
        return self._retry(lambda: self._ajax(function, args or {}))

    def _ajax(self, function, args):
        if not self._sesskey:
            self._load_sesskey()
        body = json.dumps([{"index": 0, "methodname": function, "args": args}]).encode()
        url = (f"{self.base_url}/lib/ajax/service.php?sesskey={self._sesskey}"
               f"&info={function}")
        r = self.br.open(url, body, {"Content-Type": "application/json",
                                     "X-Requested-With": "XMLHttpRequest"})
        if self._signed_out(r):
            raise SignInNeeded()
        try:
            obj = json.loads(r.text)
        except ValueError:
            raise LMSError(f"Unexpected answer from the LMS for {function}")
        if isinstance(obj, dict) and obj.get("error"):
            code = obj.get("errorcode", "")
            if code in ("servicerequireslogin", "invalidsesskey", "requireloginerror"):
                raise SignInNeeded()
            raise LMSError(f"{function}: {obj.get('error')}")
        res = obj[0]
        if res.get("error"):
            exc = res.get("exception") or {}
            if exc.get("errorcode") in ("servicerequireslogin", "invalidsesskey",
                                        "requireloginerror", "sitepolicynotagreed"):
                raise SignInNeeded()
            raise LMSError(f"{function}: {exc.get('message', 'failed')}")
        return res.get("data")

    # -- the MoodleClient methods -----------------------------------------
    def site_info(self):
        self._retry(self._load_sesskey)
        return {"userid": self.userid, "fullname": self.name}

    def keepalive(self):
        """Tell the LMS the student is still here, so the sign-in stays open."""
        return self.ajax("core_session_touch", {})

    def my_courses(self, userid=None):
        data = self.ajax("core_course_get_enrolled_courses_by_timeline_classification",
                         {"classification": "all", "limit": 0, "offset": 0,
                          "sort": "fullname"})
        courses = []
        for c in data.get("courses", []):
            courses.append({"id": c["id"], "fullname": _html.unescape(c.get("fullname", "")),
                            "shortname": _html.unescape(c.get("shortname", "")),
                            "startdate": c.get("startdate"), "enddate": c.get("enddate"),
                            "visible": c.get("visible", True)})
        return courses

    def course_contents(self, courseid):
        state = json.loads(self.ajax("core_courseformat_get_state", {"courseid": int(courseid)}))
        cms = {str(c["id"]): c for c in state.get("cm", [])}
        sections = []
        jobs = []
        for s in sorted(state.get("section", []), key=lambda s: s.get("number", 0)):
            mods = []
            for cid in s.get("cmlist", []):
                cm = cms.get(str(cid))
                if not cm or not cm.get("uservisible", True):
                    continue
                mod = {"id": int(cm["id"]), "name": _html.unescape(cm.get("name", "")),
                       "modname": cm.get("module"), "url": cm.get("url"), "contents": []}
                mods.append(mod)
                if mod["modname"] in ("resource", "folder", "assign"):
                    jobs.append(mod)
            sections.append({"id": int(s["id"]), "name": _html.unescape(s.get("title") or ""),
                             "modules": mods})
        with ThreadPoolExecutor(max_workers=6) as pool:
            for mod, files in zip(jobs, pool.map(self._module_files, jobs)):
                mod["contents"] = files
        return sections

    def _module_files(self, mod):
        try:
            if mod["modname"] == "resource":
                r = self.br.open(f"{self.base_url}/mod/resource/view.php?id={mod['id']}&redirect=1",
                                 follow=False)
                loc = r.headers.get("Location") if r.status in (301, 302, 303, 307, 308) else None
                if loc and "/pluginfile.php/" in loc:
                    urls = [urllib.parse.urljoin(r.url, loc)]
                else:
                    r = self._page(f"/mod/resource/view.php?id={mod['id']}")
                    urls = [u for u in self._links(r.text) if "/mod_resource/content/" in u][:1]
            elif mod["modname"] == "folder":
                r = self._page(f"/mod/folder/view.php?id={mod['id']}")
                urls = [u for u in self._links(r.text) if "/mod_folder/content/" in u]
            else:
                r = self._page(f"/mod/assign/view.php?id={mod['id']}")
                urls = [u for u in self._links(r.text) if "/mod_assign/introattachment/" in u]
        except SignInNeeded:
            raise
        except Exception:
            return []
        return [self._file_entry(u) for u in urls]

    def _links(self, h):
        seen, out = set(), []
        for u in _PLUGINFILE.findall(_html.unescape(h)):
            u = u.split("?")[0].split("#")[0]
            if u not in seen:
                seen.add(u)
                out.append(u)
        return out

    def _file_entry(self, url):
        """Describe one file like the app service did. The fileurl uses the
        app-service form, so download history from earlier versions still matches."""
        p = urllib.parse.urlparse(url)
        path = p.path
        parts = path.split("/")
        # /pluginfile.php/<ctx>/<component>/<area>/<itemid>/<subdirs...>/<file>
        i = parts.index("pluginfile.php")
        sub = parts[i + 5:-1]
        filename = urllib.parse.unquote(parts[-1])
        size, mtime = self._file_info(url)
        return {"type": "file", "filename": filename,
                "filepath": "/" + "".join(urllib.parse.unquote(s) + "/" for s in sub),
                "fileurl": f"{p.scheme}://{p.netloc}/webservice{path}?forcedownload=1",
                "filesize": size, "timemodified": mtime}

    def _file_info(self, url):
        try:
            r = self.br.open(url, headers={"Range": "bytes=0-0"}, stream=True)
            r.raw.close()
            size = 0
            cr = r.headers.get("Content-Range") or ""
            if "/" in cr:
                size = int(cr.rsplit("/", 1)[1])
            elif r.headers.get("Content-Length"):
                size = int(r.headers["Content-Length"])
            lm = r.headers.get("Last-Modified")
            mtime = int(parsedate_to_datetime(lm).timestamp()) if lm else 0
            return size, mtime
        except Exception:
            return 0, 0

    def _web_url(self, fileurl):
        u = fileurl.replace("/webservice/pluginfile.php/", "/pluginfile.php/", 1)
        return u.split("?")[0] + "?forcedownload=1"

    def download(self, fileurl, dest_path, on_bytes=None):
        return self._retry(lambda: self._download(fileurl, dest_path, on_bytes))

    def _download(self, fileurl, dest_path, on_bytes):
        r = self.br.open(self._web_url(fileurl), stream=True)
        if self._signed_out(r):
            r.raw.close()
            raise SignInNeeded()
        if r.status >= 400:
            r.raw.close()
            raise LMSError(f"The LMS answered {r.status} for this file")
        os.makedirs(os.path.dirname(dest_path) or ".", exist_ok=True)
        tmp = dest_path + ".part"
        with r.raw as src, open(tmp, "wb") as out:
            total = int(r.headers.get("Content-Length", 0) or 0)
            done = 0
            while True:
                chunk = src.read(65536)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if on_bytes:
                    on_bytes(done, total)
        os.replace(tmp, dest_path)
        return dest_path

    # -- assignments -------------------------------------------------------
    def list_assignments(self, courseid):
        """[{id, name, duedate}] for one course. id is the activity id on the page."""
        state = json.loads(self.ajax("core_courseformat_get_state", {"courseid": int(courseid)}))
        out = []
        for cm in state.get("cm", []):
            if cm.get("module") == "assign" and cm.get("uservisible", True):
                out.append({"id": int(cm["id"]), "cmid": int(cm["id"]),
                            "name": _html.unescape(cm.get("name", ""))})
        return out

    def call(self, function, **params):
        if function == "mod_assign_get_assignments":
            cid = params.get("courseids[0]")
            return {"courses": [{"id": cid, "assignments": self.list_assignments(cid)}]}
        raise LMSError(f"{function} is not available with a web sign-in")

    def submit_file(self, assignment, filepath, final=False):
        return self._retry(lambda: self._submit_file(assignment, filepath, final))

    def _submit_file(self, assignment, filepath, final):
        cmid = assignment.get("cmid", assignment["id"])
        r = self._page(f"/mod/assign/view.php?id={cmid}&action=editsubmission")
        form = next((f for f in forms(r.text)
                     if any(i["name"] == "files_filemanager" for i in f["inputs"])), None)
        if not form:
            msg = page_text(r.text)
            raise LMSError("This assignment does not take a file now (it may be closed or "
                           "already handed in). " + msg[msg.find("Submission status"):][:200])
        fields = hidden_fields(form)
        itemid = fields["files_filemanager"]
        sesskey = fields.get("sesskey") or self._sesskey
        ctx = re.search(r"ctx_id=(\d+)", _html.unescape(r.text))
        repo = re.search(r'"(\d+)":\{"id":"\d+","name":"[^"]*","type":"upload"', r.text)
        if not repo:
            raise LMSError("Could not find the upload box on the hand-in page.")
        # Replace what is already in the hand-in box, as the old client did.
        listing = self.br.open(f"{self.base_url}/repository/draftfiles_ajax.php?action=list",
                               {"sesskey": sesskey, "itemid": itemid, "filepath": "/"})
        try:
            old = json.loads(listing.text).get("list", [])
        except ValueError:
            old = []
        for f in old:
            if f.get("type") == "file":
                self.br.open(f"{self.base_url}/repository/draftfiles_ajax.php?action=delete",
                             {"sesskey": sesskey, "itemid": itemid,
                              "filepath": f.get("filepath", "/"), "filename": f["filename"]})
        name = os.path.basename(filepath)
        with open(filepath, "rb") as fh:
            payload = fh.read()
        boundary = "----lmsgrab" + uuid.uuid4().hex
        parts = []
        for k, v in [("sesskey", sesskey), ("repo_id", repo.group(1)), ("itemid", itemid),
                     ("author", self.name or ""), ("savepath", "/"), ("title", name),
                     ("ctx_id", ctx.group(1) if ctx else ""), ("license", "unknown")]:
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="repo_upload_file"; '
                     f'filename="{name}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode())
        parts.append(payload + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        up = self.br.open(f"{self.base_url}/repository/repository_ajax.php?action=upload",
                          b"".join(parts),
                          {"Content-Type": f"multipart/form-data; boundary={boundary}"})
        try:
            res = json.loads(up.text)
        except ValueError:
            raise LMSError("The LMS did not accept the upload.")
        if isinstance(res, dict) and res.get("error"):
            raise LMSError(f"Upload failed: {res['error']}")
        # Some assignments hand in as soon as you save: they ask for the
        # statement on this page. Then saving is the final step.
        hands_in_on_save = any(i["name"] == "submissionstatement" and i["type"] == "checkbox"
                               for i in form["inputs"])
        if hands_in_on_save and not final:
            raise LMSError("This assignment hands in as soon as you save. "
                           "Run it again with --final (final=true) to hand it in.")
        if hands_in_on_save:
            fields["submissionstatement"] = "1"
        fields["submitbutton"] = "Save changes"
        r = self.br.open(_html.unescape(form["action"]) or f"{self.base_url}/mod/assign/view.php",
                         fields)
        if self._signed_out(r):
            raise SignInNeeded()
        if 'name="files_filemanager"' in r.text:
            raise LMSError("The LMS did not save the hand-in. "
                           + page_text(r.text)[:200])
        if final and not hands_in_on_save:
            self._finalize(cmid)
        return True

    def _finalize(self, cmid):
        r = self._page(f"/mod/assign/view.php?id={cmid}&action=submit")
        form = next((f for f in forms(r.text)
                     if any(i["name"] == "action" and i["value"] == "confirmsubmit"
                            for i in f["inputs"])), None)
        if not form:
            raise LMSError("Saved, but the LMS shows no button to hand it in for grading.")
        fields = hidden_fields(form)
        if any(i["name"] == "submissionstatement" for i in form["inputs"]):
            fields["submissionstatement"] = "1"
        fields["submitbutton"] = "Continue"
        r = self.br.open(_html.unescape(form["action"]), fields)
        if self._signed_out(r):
            raise SignInNeeded()
        if 'value="confirmsubmit"' in r.text:
            raise LMSError("The LMS did not accept the hand-in. " + page_text(r.text)[:200])
