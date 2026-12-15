# -*- coding: utf-8 -*-
"""咩咩桌面钟 · 电脑端桥接服务（Windows）

用法：
    python -X utf8 pc_bridge.py          # 默认端口 8766
    python -X utf8 pc_bridge.py 8770     # 指定端口

接口：
    GET  /            时钟页面（托管 pages/ 目录）
    GET  /guide       手机连接引导页：显示本机所有可访问地址 + 二维码
    GET  /status      电脑状态 {online, battery, charging, app, title, host, media}
    GET  /media       当前播放的媒体
    POST /cmd         {"cmd": "lock" | "open" | "toast" | "ping"}
"""

import ctypes
import json
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.abspath(__file__))
# 允许脚本放在 pc/ 子目录里：自动往上找一层带 pages/ 的目录
if not os.path.isdir(os.path.join(BASE, "pages")):
    _up = os.path.dirname(BASE)
    if os.path.isdir(os.path.join(_up, "pages")):
        BASE = _up
    elif os.path.isfile(os.path.join(_up, "index.html")):
        BASE = _up
PAGES = os.path.join(BASE, "pages")
if not os.path.isdir(PAGES):
    PAGES = BASE
MEDIA_PS1 = os.path.join(BASE, "media.ps1")

_cache = {}
_lock = threading.Lock()


def cached(key, ttl, fn):
    now = time.time()
    with _lock:
        hit = _cache.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    try:
        val = fn()
    except Exception:
        val = None
    with _lock:
        _cache[key] = (now, val)
    return val


# ---------------- 电量 ----------------
class _POWER(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", ctypes.c_ulong),
        ("BatteryFullLifeTime", ctypes.c_ulong),
    ]


def _power():
    try:
        st = _POWER()
        ok = ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(st))
        if not ok:
            return {"battery": None, "charging": False}
        pct = None if st.BatteryLifePercent == 255 else int(st.BatteryLifePercent)
        return {"battery": pct, "charging": st.ACLineStatus == 1}
    except Exception:
        return {"battery": None, "charging": False}


# ---------------- 前台窗口 ----------------
def _foreground():
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return {"app": "", "title": ""}

        n = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 2)
        user32.GetWindowTextW(hwnd, buf, n + 2)
        title = buf.value or ""

        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))

        name = ""
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        h = ctypes.windll.kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if h:
            size = ctypes.c_ulong(1024)
            path = ctypes.create_unicode_buffer(1024)
            if ctypes.windll.kernel32.QueryFullProcessImageNameW(
                    h, 0, path, ctypes.byref(size)):
                name = os.path.basename(path.value)
            ctypes.windll.kernel32.CloseHandle(h)

        return {"app": name, "title": title}
    except Exception:
        return {"app": "", "title": ""}


# ---------------- 媒体（复用同目录 media.ps1）----------------
def _media():
    if not os.path.isfile(MEDIA_PS1):
        return None
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-File", MEDIA_PS1],
            capture_output=True, timeout=15)
        raw = r.stdout.decode("utf-8", "ignore").strip()
        if not raw:
            return None
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip().startswith("{")]
        if not lines:
            return None
        d = json.loads(lines[-1])
        if not isinstance(d, dict):
            return None
        return d
    except Exception:
        return None


# ---------------- 对外地址 ----------------
def _score(ip):
    if ip == "192.168.137.1":
        return 0          # Windows 移动热点默认网关，手机连热点时就是它
    if ip.startswith("192.168."):
        return 1
    if ip.startswith("10."):
        return 2
    if ip.startswith("172."):
        return 3
    if ip.startswith("169.254."):
        return 9
    return 5


def local_ips():
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.6)
        s.connect(("10.255.255.255", 1))
        ips.append(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            ips.append(ip)
    except Exception:
        pass
    out = []
    for ip in ips:
        if not ip or ip.startswith("127.") or ip in out:
            continue
        out.append(ip)
    out.sort(key=_score)
    return out


# ---------------- 引导页 ----------------
def guide_html(port):
    ips = local_ips()
    rows = []
    for i, ip in enumerate(ips):
        url = "http://%s:%d/" % (ip, port)
        tag = "推荐" if i == 0 else ("热点" if ip == "192.168.137.1" else "")
        rows.append(
            '<div class="row"><a href="%s">%s</a><span class="tag">%s</span></div>'
            % (url, url, tag))
    best = ("http://%s:%d/" % (ips[0], port)) if ips else "http://127.0.0.1:%d/" % port
    qr = ("https://api.qrserver.com/v1/create-qr-code/?size=240x240&margin=0&data="
          + best.replace(":", "%3A").replace("/", "%2F"))
    return """<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>手机连接咩咩时钟</title>
<style>
*{box-sizing:border-box}
body{margin:0;min-height:100vh;background:#0b0a12;color:#eee;
 font:15px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif;
 display:flex;align-items:center;justify-content:center;padding:32px}
.card{width:100%%;max-width:760px;background:rgba(255,255,255,.05);
 border:1px solid rgba(255,255,255,.1);border-radius:22px;padding:34px 38px;
 display:flex;gap:40px;align-items:center}
.left{flex:1;min-width:0}
h1{margin:0 0 6px;font-size:21px;font-weight:600;letter-spacing:.5px}
.sub{color:#8f8aa3;font-size:13px;margin-bottom:22px}
.row{display:flex;align-items:center;gap:10px;margin:7px 0;
 font:14px/1.4 ui-monospace,Menlo,Consolas,monospace}
.row a{color:#a9d4ff;text-decoration:none;word-break:break-all}
.row a:hover{text-decoration:underline}
.tag{font:11px/1 ui-monospace,monospace;color:#0b0a12;background:#8fd0ff;
 border-radius:5px;padding:3px 6px;flex:none}
.note{margin-top:20px;font-size:12.5px;color:#7d788c;line-height:1.75}
.note b{color:#c9c3dd;font-weight:500}
.qr{flex:none;text-align:center}
.qr img{width:200px;height:200px;border-radius:14px;background:#fff;padding:9px;display:block}
.qr span{display:block;margin-top:9px;font-size:12px;color:#7d788c}
@media(max-width:700px){.card{flex-direction:column;padding:26px}.qr img{width:170px;height:170px}}
</style></head><body>
<div class="card">
  <div class="left">
    <h1>手机连这台电脑</h1>
    <div class="sub">iPhone 打开下面任一地址即可，把这个地址加到主屏当 App 用</div>
    %s
    <div class="note">
      <b>连电脑热点：</b>手机打开 <code>192.168.137.1</code> 这一行，地址固定不会变。<br>
      <b>连别的网络：</b>选和电脑同网段的那一行。<br>
      <b>注意：</b>在 GitHub 那个 https 页面上填地址是不生效的，iPhone 不允许 https 页面去连 http 的局域网地址，必须直接打开这里的地址。
    </div>
  </div>
  <div class="qr"><img src="%s" alt="二维码"><span>扫码打开</span></div>
</div>
</body></html>""" % ("\n".join(rows), qr)


# ---------------- 媒体缓存（独立线程刷新，避免拖慢推送）----------------
def get_media():
    with _lock:
        hit = _cache.get("media")
    return hit[1] if hit else None


def media_loop(interval=3):
    while True:
        try:
            v = _media()
            with _lock:
                _cache["media"] = (time.time(), v)
        except Exception:
            pass
        time.sleep(interval)


# ---------------- 状态汇总 ----------------
def build_status():
    pw = cached("power", 5, _power) or {}
    fg = cached("fg", 2, _foreground) or {}
    md = get_media()
    return {
        "online": True,
        "ts": int(time.time()),
        "battery": pw.get("battery"),
        "charging": bool(pw.get("charging")),
        "app": fg.get("app", ""),
        "title": fg.get("title", ""),
        "host": socket.gethostname(),
        "media": md or None,
    }


# ---------------- 推送到服务器 ----------------
def push_loop(url, every=2):
    """主动把状态 POST 到宝塔上的接口，复用连接，稳定 2 秒一次。"""
    import http.client
    import urllib.parse

    u = urllib.parse.urlsplit(url)
    host = u.hostname
    port = u.port or (443 if u.scheme == "https" else 80)
    path = u.path or "/"
    if u.query:
        path += "?" + u.query

    conn = None
    fails = 0

    while True:
        try:
            body = json.dumps(build_status(), ensure_ascii=False).encode("utf-8")
            if conn is None:
                if u.scheme == "https":
                    conn = http.client.HTTPSConnection(host, port, timeout=6)
                else:
                    conn = http.client.HTTPConnection(host, port, timeout=6)

            conn.request("POST", path, body, {
                "Content-Type": "application/json; charset=utf-8",
                "User-Agent": "MeowClock/1.0",
                "Connection": "keep-alive",
                "Content-Length": str(len(body)),
            })
            resp = conn.getresponse()
            resp.read()
            if resp.status != 200:
                raise RuntimeError("HTTP %s" % resp.status)

            if fails >= 3:
                print("  [推送] 已恢复", flush=True)
            fails = 0
        except Exception as e:
            fails += 1
            try:
                if conn:
                    conn.close()
            except Exception:
                pass
            conn = None
            if fails == 1 or fails % 30 == 0:
                print("  [推送] 失败 %d 次：%s" % (fails, e), flush=True)
        time.sleep(every)


# ---------------- HTTP ----------------
class Handler(SimpleHTTPRequestHandler):
    server_version = "MeowClock/1.0"
    protocol_version = "HTTP/1.1"

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=PAGES, **kw)

    def log_message(self, fmt, *args):
        pass

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _html(self, text, code=200):
        body = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _status(self):
        return build_status()

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self._cors()
        self.end_headers()

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/status":
            return self._json(self._status())
        if path == "/media":
            return self._json(get_media() or {})
        if path == "/ping":
            return self._json({"ok": True, "host": socket.gethostname()})
        if path == "/guide":
            return self._html(guide_html(self.server.server_address[1]))
        if path in ("/", ""):
            self.path = "/index.html"
        try:
            return super().do_GET()
        except Exception:
            pass

    def do_POST(self):
        path = self.path.split("?")[0]
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8", "ignore") or "{}")
        except Exception:
            data = {}

        if path != "/cmd":
            return self._json({"ok": False, "err": "not found"}, 404)

        cmd = str(data.get("cmd") or "")
        ok = True
        msg = ""
        try:
            if cmd == "lock":
                ctypes.windll.user32.LockWorkStation()
                msg = "已锁屏"
            elif cmd == "toast":
                msg = "toast"
            elif cmd in ("open", "ping"):
                msg = "ok"
            else:
                ok = False
                msg = "unknown cmd"
        except Exception as e:
            ok = False
            msg = str(e)
        return self._json({"ok": ok, "cmd": cmd, "msg": msg})


def main():
    port = 8766
    silent = "--silent" in sys.argv
    push_url = ""
    args = sys.argv[1:]
    for i, a in enumerate(args):
        if a == "--push" and i + 1 < len(args):
            push_url = args[i + 1]
        elif a.startswith("--"):
            continue
        else:
            try:
                port = int(a)
            except Exception:
                pass

    try:
        srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    except OSError as e:
        print("端口 %d 启动失败：%s" % (port, e))
        print("可能已经有实例在跑，或者换个端口：python -X utf8 pc_bridge.py 8770")
        input("按回车退出...")
        return

    srv.daemon_threads = True
    ips = local_ips()

    print("")
    print("  咩咩桌面钟 · 电脑服务已启动")
    print("  ------------------------------------------")
    for ip in ips:
        mark = "  ← 手机连电脑热点时用这个" if ip == "192.168.137.1" else ""
        print("  http://%s:%d/%s" % (ip, port, mark))
    print("  ------------------------------------------")
    print("  本机引导页：http://127.0.0.1:%d/guide" % port)
    print("  手机请打开上面任意一个地址（不是 GitHub 那个）")
    if push_url:
        print("  正在推送到：%s（每 2 秒）" % push_url)
    print("")

    threading.Thread(target=media_loop, args=(3,), daemon=True).start()

    if push_url:
        threading.Thread(target=push_loop, args=(push_url, 2), daemon=True).start()

    def open_guide():
        time.sleep(0.8)
        try:
            webbrowser.open("http://127.0.0.1:%d/guide" % port)
        except Exception:
            pass

    if not silent:
        threading.Thread(target=open_guide, daemon=True).start()

    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
        srv.shutdown()


if __name__ == "__main__":
    main()