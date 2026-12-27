"""Choose the way into the LMS, sign in, and keep the sign-in going.

NUST LMS: sign in through AMS and use a browser session (session.WebClient).
Other Moodle sites: the app key (client.MoodleClient), as before.
"""
import json
import os
import subprocess
import sys
import time

from . import state
from .client import LMSError, MoodleClient
from .nust import AMS, AMSLogin, WrongAnswer, totp, uses_ams
from .session import Browser, SignInNeeded, WebClient


def _path(name):
    return os.path.join(state._config_dir(), name)


def cookie_file():
    return _path("cookies.txt")


def puzzle_file():
    return _path("puzzle.png")


def _pending_file():
    return _path("signin.json")


def _sign_in_waiting(minutes=15):
    """True while a picture check waits. Other requests would spoil its cookies."""
    try:
        return time.time() - os.path.getmtime(_pending_file()) < minutes * 60
    except OSError:
        return False


def _write_private(path, data, binary=False):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb" if binary else "w") as f:
        f.write(data)


# ---- the client for the saved sign-in ---------------------------------------
def get_client(cfg=None, interactive=False):
    cfg = cfg if cfg is not None else state.load_config()
    if cfg.get("mode") == "web":
        br = Browser(cookie_file())
        c = WebClient(cfg["url"], br, cfg.get("userid"), cfg.get("name"))
        c.on_expired = lambda: _sign_in_again(cfg, br, interactive)
        return c, cfg
    if cfg.get("token"):
        if uses_ams(cfg.get("url", "")) and cfg.get("username") and cfg.get("password"):
            # Old app key on NUST: move to the AMS sign-in.
            return get_client(dict(cfg, mode="web"), interactive)
        if uses_ams(cfg.get("url", "")):
            raise SignInNeeded("NUST moved LMS sign-in to AMS. Sign in once more:  lms login")
        return MoodleClient(cfg["url"], cfg["token"]), cfg
    raise LMSError("Not logged in yet. Run:  lms login")


def logged_in(cfg=None):
    cfg = cfg if cfg is not None else state.load_config()
    return bool(cfg.get("token") or cfg.get("mode") == "web")


def needs_new_login(cfg):
    """True for a login saved before NUST moved to AMS, which cannot renew itself."""
    return bool(cfg.get("token") and cfg.get("mode") != "web" and uses_ams(cfg.get("url", ""))
                and not (cfg.get("username") and cfg.get("password")))


def _sign_in_again(cfg, br, interactive):
    """The LMS session ended. Sign in again with the saved details."""
    if not (cfg.get("username") and cfg.get("password")):
        raise SignInNeeded()
    if interactive and sys.stdin.isatty():
        print("Your LMS sign-in ended. Signing in again…", file=sys.stderr)
        sign_in_interactive(cfg["url"], cfg["username"], cfg["password"], cfg.get("totp_secret"))
        new = state.load_config()
    else:
        status, extra = begin(cfg["url"], cfg["username"], cfg["password"], cfg.get("totp_secret"))
        if status != "done":
            raise SignInNeeded(signin_message(status, extra))
        new = state.load_config()
    br.jar = Browser(cookie_file()).jar
    cfg.update(new)
    return True


# ---- signing in, step by step -------------------------------------------------
def begin(url, username, password, totp_secret=None):
    """Start a sign-in. Returns (status, extra):
    ('done', name) | ('captcha', picture_path) | ('code', None)."""
    url = url.rstrip("/")
    if not uses_ams(url):
        client = MoodleClient(url)
        client.login(username, password)
        info = client.site_info()
        state.save_config({"url": url, "token": client.token,
                           "userid": info["userid"], "name": info.get("fullname")})
        return "done", info.get("fullname")
    br = Browser(cookie_file())
    lg = AMSLogin(br)
    lg.start(username, password)
    ctx = {"url": url, "username": username, "password": password, "totp_secret": totp_secret}
    return _advance(lg, ctx)


def answer(value):
    """Give the picture's characters (or the 6-digit code) for the open sign-in."""
    if not os.path.exists(_pending_file()):
        raise LMSError("No sign-in is waiting. Run:  lms login")
    with open(_pending_file()) as f:
        saved = json.load(f)
    br = Browser(cookie_file())
    lg = AMSLogin(br).load(saved["page"])
    try:
        lg.answer(value)
    except WrongAnswer as e:
        _save_pending(lg, saved["ctx"])
        if lg.step == "captcha":
            _write_private(puzzle_file(), lg.captcha_image(), binary=True)
            raise WrongAnswer(f"{e} A new picture is at: {puzzle_file()}")
        raise
    return _advance(lg, saved["ctx"])


def new_picture():
    with open(_pending_file()) as f:
        saved = json.load(f)
    lg = AMSLogin(Browser(cookie_file())).load(saved["page"])
    lg.new_captcha()
    return _advance(lg, saved["ctx"])


def _save_pending(lg, ctx):
    _write_private(_pending_file(), json.dumps({"page": lg.dump(), "ctx": ctx}))


def _advance(lg, ctx):
    for _ in range(3):
        if lg.new_secret and not ctx.get("totp_secret"):
            ctx["totp_secret"] = lg.new_secret
        if lg.step == "code" and ctx.get("totp_secret"):
            try:
                lg.answer(totp(ctx["totp_secret"]))
            except WrongAnswer:
                time.sleep(31 - time.time() % 30)  # the code was about to change
                lg.answer(totp(ctx["totp_secret"]))
            continue
        break
    if lg.step == "done":
        return "done", _finish(lg, ctx)
    _save_pending(lg, ctx)
    if lg.step == "captcha":
        _write_private(puzzle_file(), lg.captcha_image(), binary=True)
        return "captcha", puzzle_file()
    return "code", None


def _finish(lg, ctx):
    lg.open_lms(ctx["url"])
    c = WebClient(ctx["url"], lg.br)
    info = c.site_info()
    cfg = {"url": ctx["url"], "mode": "web", "userid": info["userid"], "name": info["fullname"],
           "username": ctx["username"], "password": ctx["password"]}
    if ctx.get("totp_secret"):
        cfg["totp_secret"] = ctx["totp_secret"]
    state.save_config(cfg)
    for p in (_pending_file(), puzzle_file()):
        if os.path.exists(p):
            os.remove(p)
    return info["fullname"]


def signin_message(status, extra):
    if status == "captcha":
        return ("AMS wants a picture check. The picture is at:\n  " + extra +
                "\nAn AI agent must show it to the user and ask for the 6 characters."
                "\nThen run:  lms login --answer <the 6 characters>")
    if status == "code":
        return "AMS wants the 6-digit code from your phone app. Run:  lms login --answer <code>"
    return "Signed in."


def _show_picture(path):
    """Open the picture in the normal image viewer, if there is a screen."""
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", path])
        elif os.name == "nt":
            os.startfile(path)  # noqa: S606
        elif os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
            subprocess.Popen(["xdg-open", path], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
    except Exception:
        pass


def sign_in_interactive(url, username, password, totp_secret=None):
    """Sign in, asking in the terminal for the picture check when needed."""
    status, extra = begin(url, username, password, totp_secret)
    while status != "done":
        if status == "captcha":
            _show_picture(extra)
            print(f"AMS wants a picture check. The picture is at:\n  {extra}")
            val = input("Type the 6 characters (capital and small letters count), "
                        "or press Enter for a new picture: ").strip()
            try:
                status, extra = answer(val) if val else new_picture()
            except WrongAnswer as e:
                print(str(e).split(" A new picture")[0])
                status, extra = "captcha", puzzle_file()
        else:
            val = input("Type the 6-digit code from your phone app: ").strip()
            try:
                status, extra = answer(val)
            except WrongAnswer as e:
                print(e)
    return extra


def keepalive():
    """Keep the saved sign-in open. Returns a short report."""
    cfg = state.load_config()
    if cfg.get("mode") != "web":
        return "Nothing to keep open (no web sign-in)."
    if _sign_in_waiting():
        return "A sign-in is waiting for its answer, so it was left alone."
    c, _ = get_client(cfg)
    c.on_expired = None
    c.keepalive()
    try:
        c.br.open(AMS + "session-status.php")
    except Exception:
        pass
    return f"Sign-in is open for {cfg.get('name')}."
