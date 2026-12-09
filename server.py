#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""众人拾柴 · 公网/局域网小站（标准库，无额外依赖）"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import socket
import sqlite3
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parent
# Render 持久盘可挂到 /var/data；也可用 GitHub 快照恢复（见 persist_github）
DATA_DIR = Path(os.environ.get("DATA_DIR") or (ROOT / "data"))
PAY_DIR = DATA_DIR / "paycodes"
COVER_DIR = DATA_DIR / "covers"
DB_PATH = DATA_DIR / "bill.db"
STATIC_FILE = ROOT / "index.html"
HOST = os.environ.get("SPLIT_BILL_HOST", "0.0.0.0")
# 云平台（Render/Railway/Fly）用 PORT；本机可用 SPLIT_BILL_PORT
PORT = int(os.environ.get("PORT") or os.environ.get("SPLIT_BILL_PORT") or "8766")

try:
    import persist_github
except ImportError:  # pragma: no cover
    persist_github = None  # type: ignore
PAY_NOTE_HINT = "支付备注请填：你的名字+赞助（例：小明赞助）"
MAX_PAY_BYTES = 8 * 1024 * 1024
ALLOWED_PAY_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
MAX_COVER_BYTES = 8 * 1024 * 1024
ALLOWED_COVER_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif"}

ADMIN_USER = "pinn"
ADMIN_PASS = "8888888"

DEFAULT_GALLERIES = [
    {"name": "2026-12-05 陆嘉静重置 150p", "price": 20},
    {"name": "2026-12-02 紫灵白衣 180p+12V", "price": 5},
    {"name": "2026-11-29 陆雪琪睡衣2.0 187p+13V", "price": 5},
    {"name": "2026-11-25 陆夫人 156p+9V", "price": 5},
    {"name": "2026-11-23 伊芙BBC 142p+9V", "price": 5},
    {"name": "2026-11-20 苏菇 150p+16V", "price": 5},
    {"name": "2026-11-13 凤冰 178p+8V", "price": 5},
    {"name": "2026-11-07 贺小凉 100p+19V 真实版", "price": 5},
    {"name": "2026-8-21 云霄2.0", "price": 5},
]

_lock = threading.RLock()
_sessions: dict[str, dict] = {}  # token -> {name, role, exp}


def _hash_pw(password: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}:{password}".encode("utf-8")).hexdigest()


def _uid() -> str:
    return "g_" + uuid.uuid4().hex[:12]


def _now() -> float:
    return time.time()


def _connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def get_meta(key: str, default):
    with _lock:
        conn = _connect()
        try:
            row = conn.execute(
                "SELECT value FROM meta WHERE key = ?", (key,)
            ).fetchone()
            if not row:
                return default
            return json.loads(row["value"])
        finally:
            conn.close()


def set_meta(key: str, value) -> None:
    with _lock:
        conn = _connect()
        try:
            conn.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value, ensure_ascii=False)),
            )
            conn.commit()
        finally:
            conn.close()


def get_paycodes() -> list:
    items = get_meta("paycodes", [])
    return items if isinstance(items, list) else []


def save_paycodes(items: list) -> None:
    set_meta("paycodes", items)
    _persist_later()


def _persist_later() -> None:
    if persist_github is not None:
        persist_github.schedule_push(DB_PATH, PAY_DIR, COVER_DIR)


def _decode_image_payload(data: dict, max_bytes: int) -> tuple[bytes, str] | tuple[None, str]:
    filename = str(data.get("filename") or "img.png")
    b64 = str(data.get("data") or "")
    if "," in b64 and b64.lower().startswith("data:"):
        b64 = b64.split(",", 1)[1]
    try:
        raw = base64.b64decode(b64, validate=False)
    except Exception:
        return None, "图片数据无效"
    if not raw or len(raw) > max_bytes:
        return None, f"图片为空或超过 {max_bytes // (1024 * 1024)}MB"
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_COVER_EXT:
        ext = ".png"
    return raw, ext


def init_db() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PAY_DIR.mkdir(parents=True, exist_ok=True)
    COVER_DIR.mkdir(parents=True, exist_ok=True)
    with _lock:
        conn = _connect()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                  name TEXT PRIMARY KEY,
                  role TEXT NOT NULL,
                  salt TEXT NOT NULL,
                  pw_hash TEXT NOT NULL,
                  created_at REAL NOT NULL,
                  last_ip TEXT,
                  last_login_at REAL
                );
                CREATE TABLE IF NOT EXISTS meta (
                  key TEXT PRIMARY KEY,
                  value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS access_logs (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  name TEXT NOT NULL,
                  ip TEXT NOT NULL,
                  proxy_ip TEXT,
                  action TEXT NOT NULL,
                  user_agent TEXT,
                  created_at REAL NOT NULL
                );
                """
            )
            # 兼容旧库补列
            cols = {
                r[1]
                for r in conn.execute("PRAGMA table_info(users)").fetchall()
            }
            if "last_ip" not in cols:
                conn.execute("ALTER TABLE users ADD COLUMN last_ip TEXT")
            if "last_login_at" not in cols:
                conn.execute("ALTER TABLE users ADD COLUMN last_login_at REAL")
            log_cols = {
                r[1]
                for r in conn.execute("PRAGMA table_info(access_logs)").fetchall()
            }
            if "proxy_ip" not in log_cols:
                conn.execute("ALTER TABLE access_logs ADD COLUMN proxy_ip TEXT")
            row = conn.execute(
                "SELECT 1 FROM users WHERE name = ?", (ADMIN_USER,)
            ).fetchone()
            if not row:
                salt = secrets.token_hex(8)
                conn.execute(
                    "INSERT INTO users(name, role, salt, pw_hash, created_at) VALUES (?,?,?,?,?)",
                    (ADMIN_USER, "admin", salt, _hash_pw(ADMIN_PASS, salt), _now()),
                )
            bill = conn.execute(
                "SELECT value FROM meta WHERE key = 'bill'"
            ).fetchone()
            if not bill:
                galleries = [
                    {
                        "id": _uid(),
                        "name": g["name"],
                        "price": g["price"],
                        "buyers": [ADMIN_USER],
                    }
                    for g in DEFAULT_GALLERIES
                ]
                payload = {
                    "people": [ADMIN_USER],
                    "galleries": galleries,
                    "paid": {},
                    "shipped": {},
                    "orders": [],
                }
                conn.execute(
                    "INSERT INTO meta(key, value) VALUES ('bill', ?)",
                    (json.dumps(payload, ensure_ascii=False),),
                )
            conn.commit()
        finally:
            conn.close()
    ensure_admin_in_all_galleries()


def ensure_admin_in_all_galleries() -> None:
    """默认把管理员 pinn 加入每部图集购入人。"""
    bill = get_bill()
    changed = False
    people = list(bill.get("people") or [])
    if ADMIN_USER not in people:
        people.append(ADMIN_USER)
        bill["people"] = people
        changed = True
    galleries = []
    for g in bill.get("galleries") or []:
        if not isinstance(g, dict):
            continue
        buyers = list(g.get("buyers") or [])
        if ADMIN_USER not in buyers:
            buyers.insert(0, ADMIN_USER)
            changed = True
        g = dict(g)
        g["buyers"] = buyers
        galleries.append(g)
    if changed:
        bill["galleries"] = galleries
        save_bill(bill)


def _clean_gallery(g) -> dict | None:
    if not isinstance(g, dict):
        return None
    buyers = g.get("buyers") or []
    if not isinstance(buyers, list):
        buyers = []
    row = {
        "id": g.get("id"),
        "name": g.get("name"),
        "price": g.get("price"),
        "buyers": [str(x) for x in buyers],
        "bought": bool(g.get("bought")),
    }
    if g.get("cover_url"):
        row["cover_url"] = str(g.get("cover_url"))
    if g.get("cover_file"):
        row["cover_file"] = str(g.get("cover_file"))
    return row


def _normalize_bill(bill: dict | None) -> dict:
    if not isinstance(bill, dict):
        bill = {}
    paid = bill.get("paid") or {}
    shipped = bill.get("shipped") or {}
    orders = bill.get("orders") or []
    if not isinstance(paid, dict):
        paid = {}
    if not isinstance(shipped, dict):
        shipped = {}
    if not isinstance(orders, list):
        orders = []
    # shipped: name -> [gallery_id, ...]
    clean_shipped = {}
    for k, v in shipped.items():
        if isinstance(v, list):
            clean_shipped[str(k)] = [str(x) for x in v]
        elif isinstance(v, dict) and isinstance(v.get("ids"), list):
            clean_shipped[str(k)] = [str(x) for x in v["ids"]]
    raw_galleries = bill.get("galleries") if isinstance(bill.get("galleries"), list) else []
    galleries = []
    for g in raw_galleries:
        cleaned = _clean_gallery(g)
        if cleaned is not None:
            galleries.append(cleaned)
    return {
        "people": [str(x) for x in (bill.get("people") or [])],
        "galleries": galleries,
        "paid": {str(k): float(v or 0) for k, v in paid.items()},
        "shipped": clean_shipped,
        "orders": orders,
    }


def get_bill() -> dict:
    with _lock:
        conn = _connect()
        try:
            row = conn.execute(
                "SELECT value FROM meta WHERE key = 'bill'"
            ).fetchone()
            raw = json.loads(row["value"]) if row else {}
            return _normalize_bill(raw)
        finally:
            conn.close()


def save_bill(bill: dict) -> None:
    cleaned = _normalize_bill(bill)
    with _lock:
        conn = _connect()
        try:
            conn.execute(
                "INSERT INTO meta(key, value) VALUES('bill', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (json.dumps(cleaned, ensure_ascii=False),),
            )
            conn.commit()
        finally:
            conn.close()
    _persist_later()


def find_user(name: str) -> dict | None:
    with _lock:
        conn = _connect()
        try:
            row = conn.execute(
                "SELECT name, role, salt, pw_hash FROM users WHERE name = ?",
                (name,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def create_user(name: str, password: str, role: str = "member") -> tuple[bool, str]:
    name = name.strip()
    if not name:
        return False, "名字不能为空"
    if len(name) > 32:
        return False, "名字太长"
    if name.lower() == ADMIN_USER.lower() and role != "admin":
        return False, "该名字已保留给管理员"
    if find_user(name):
        return False, "该名字已注册"
    salt = secrets.token_hex(8)
    with _lock:
        conn = _connect()
        try:
            conn.execute(
                "INSERT INTO users(name, role, salt, pw_hash, created_at) VALUES (?,?,?,?,?)",
                (name, role, salt, _hash_pw(password, salt), _now()),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            return False, "该名字已注册"
        finally:
            conn.close()
    bill = get_bill()
    people = list(bill.get("people") or [])
    if name not in people:
        people.append(name)
        bill["people"] = people
        save_bill(bill)
    return True, "注册成功"


def verify_login(name: str, password: str) -> tuple[bool, str, dict | None]:
    user = find_user(name.strip())
    if not user:
        return False, "账号不存在，请先注册", None
    if _hash_pw(password, user["salt"]) != user["pw_hash"]:
        return False, "密码错误", None
    return True, "ok", {"name": user["name"], "role": user["role"]}


def client_ip_from(handler: BaseHTTPRequestHandler) -> str:
    """取访问者 IP（优先反向代理头，否则直连地址）。"""
    xff = (handler.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
    if xff:
        return xff
    xri = (handler.headers.get("X-Real-IP") or "").strip()
    if xri:
        return xri
    return handler.client_address[0] if handler.client_address else ""


_IP_RE = re.compile(
    r"^(?:"
    r"(?:\d{1,3}\.){3}\d{1,3}"
    r"|"
    r"[0-9a-fA-F:]+"
    r")$"
)


def _looks_like_ip(value: str) -> bool:
    v = (value or "").strip()
    if not v or len(v) > 64:
        return False
    return bool(_IP_RE.match(v))


def record_access(
    name: str,
    proxy_ip: str,
    action: str,
    user_agent: str = "",
    browser_ip: str = "",
) -> None:
    """记录登录/注册：优先用浏览器自动探测的公网 IP，其次用请求侧 IP。"""
    name = (name or "").strip()
    proxy_ip = (proxy_ip or "").strip() or "unknown"
    browser_ip = (browser_ip or "").strip()
    # 经隧道时请求 IP 往往是节点 IP，浏览器探测的才是用户公网 IP
    ip = browser_ip if _looks_like_ip(browser_ip) else proxy_ip
    ua = (user_agent or "")[:300]
    with _lock:
        conn = _connect()
        try:
            conn.execute(
                "INSERT INTO access_logs(name, ip, proxy_ip, action, user_agent, created_at) "
                "VALUES (?,?,?,?,?,?)",
                (name, ip, proxy_ip, action, ua, _now()),
            )
            if action == "login":
                conn.execute(
                    "UPDATE users SET last_ip = ?, last_login_at = ? WHERE name = ?",
                    (ip, _now(), name),
                )
            conn.commit()
        finally:
            conn.close()
    _persist_later()


def list_access_logs(limit: int = 200) -> list[dict]:
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT id, name, ip, proxy_ip, action, user_agent, created_at "
                "FROM access_logs ORDER BY id DESC LIMIT ?",
                (max(1, min(limit, 1000)),),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def list_users_brief() -> list[dict]:
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT name, role, created_at, last_ip, last_login_at "
                "FROM users ORDER BY (last_login_at IS NULL), last_login_at DESC, name"
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def issue_token(user: dict) -> str:
    token = secrets.token_urlsafe(24)
    _sessions[token] = {
        "name": user["name"],
        "role": user["role"],
        "exp": _now() + 7 * 24 * 3600,
    }
    return token


def session_user(token: str | None) -> dict | None:
    if not token:
        return None
    info = _sessions.get(token)
    if not info:
        return None
    if info["exp"] < _now():
        _sessions.pop(token, None)
        return None
    return {"name": info["name"], "role": info["role"]}


def revoke_token(token: str | None) -> None:
    if token:
        _sessions.pop(token, None)


def list_lan_ips() -> list[str]:
    ips: list[str] = []
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip not in ips and not ip.startswith("127."):
            ips.insert(0, ip)
    except OSError:
        pass
    return ips


class Handler(BaseHTTPRequestHandler):
    server_version = "ZhongRenShiChai/1.0"

    def log_message(self, fmt: str, *args) -> None:
        print(f"[{self.log_date_time_string()}] {self.address_string()} {fmt % args}")

    def _cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")

    def _json(self, code: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self._cors()
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        body = self.rfile.read(length)
        try:
            return json.loads(body.decode("utf-8"))
        except json.JSONDecodeError:
            return {}

    def _token(self) -> str | None:
        auth = self.headers.get("Authorization") or ""
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        return None

    def _auth(self) -> dict | None:
        return session_user(self._token())

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._serve_index()
            return
        if path.startswith("/uploads/pay/"):
            self._serve_pay_file(path)
            return
        if path.startswith("/uploads/cover/"):
            self._serve_cover_file(path)
            return
        if path == "/api/health":
            payload = {
                "ok": True,
                "ips": list_lan_ips(),
                "port": PORT,
                "pay_note_hint": PAY_NOTE_HINT,
                "data_dir": str(DATA_DIR),
            }
            if persist_github is not None:
                payload["persist"] = persist_github.status()
            self._json(200, payload)
            return
        if path == "/api/me":
            user = self._auth()
            if not user:
                self._json(401, {"ok": False, "error": "未登录"})
                return
            self._json(200, {"ok": True, "user": user})
            return
        if path == "/api/bill":
            user = self._auth()
            if not user:
                self._json(401, {"ok": False, "error": "未登录"})
                return
            self._json(
                200,
                {
                    "ok": True,
                    "bill": get_bill(),
                    "user": user,
                    "paycodes": get_paycodes(),
                    "pay_note_hint": PAY_NOTE_HINT,
                },
            )
            return
        if path == "/api/paycodes":
            user = self._auth()
            if not user:
                self._json(401, {"ok": False, "error": "未登录"})
                return
            self._json(
                200,
                {
                    "ok": True,
                    "paycodes": get_paycodes(),
                    "pay_note_hint": PAY_NOTE_HINT,
                    "suggest_note": f"{user['name']}赞助",
                },
            )
            return
        if path == "/api/access-logs":
            user = self._auth()
            if not user or user["role"] != "admin":
                self._json(403, {"ok": False, "error": "需要管理员"})
                return
            self._json(200, {
                "ok": True,
                "logs": list_access_logs(300),
                "users": list_users_brief(),
            })
            return
        self._json(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        data = self._read_json()

        if path == "/api/register":
            name = str(data.get("name") or "").strip()
            password = str(data.get("password") or "")
            browser_ip = str(data.get("browser_ip") or "").strip()
            if len(password) < 4:
                self._json(400, {"ok": False, "error": "密码至少 4 位"})
                return
            ok, msg = create_user(name, password, "member")
            if ok:
                record_access(
                    name,
                    client_ip_from(self),
                    "register",
                    self.headers.get("User-Agent") or "",
                    browser_ip=browser_ip,
                )
            self._json(200 if ok else 400, {"ok": ok, "error": None if ok else msg, "message": msg})
            return

        if path == "/api/login":
            name = str(data.get("name") or "").strip()
            password = str(data.get("password") or "")
            browser_ip = str(data.get("browser_ip") or "").strip()
            ok, msg, user = verify_login(name, password)
            if not ok or not user:
                self._json(401, {"ok": False, "error": msg})
                return
            proxy_ip = client_ip_from(self)
            record_access(
                user["name"],
                proxy_ip,
                "login",
                self.headers.get("User-Agent") or "",
                browser_ip=browser_ip,
            )
            shown_ip = browser_ip if _looks_like_ip(browser_ip) else proxy_ip
            token = issue_token(user)
            self._json(200, {
                "ok": True,
                "token": token,
                "user": user,
                "ip": shown_ip,
            })
            return

        if path == "/api/logout":
            revoke_token(self._token())
            self._json(200, {"ok": True})
            return

        if path == "/api/bill/save":
            user = self._auth()
            if not user:
                self._json(401, {"ok": False, "error": "未登录"})
                return
            bill = data.get("bill")
            if not isinstance(bill, dict):
                self._json(400, {"ok": False, "error": "数据格式错误"})
                return
            if user["role"] != "admin":
                # 参与者：只允许把自己加入 buyers；结清由管理员记
                current = get_bill()
                merged = _member_merge(current, bill, user["name"])
                save_bill(merged)
                self._json(200, {"ok": True, "bill": merged})
                return
            # 管理员全量保存（含发货订单）
            galleries = bill.get("galleries") or []
            paid = bill.get("paid") or {}
            if not isinstance(galleries, list) or not isinstance(paid, dict):
                self._json(400, {"ok": False, "error": "账本字段错误"})
                return
            cleaned = _normalize_bill(bill)
            save_bill(cleaned)
            self._json(200, {"ok": True, "bill": cleaned})
            return

        if path == "/api/bill/reset-batch":
            user = self._auth()
            if not user or user["role"] != "admin":
                self._json(403, {"ok": False, "error": "需要管理员"})
                return
            bill = get_bill()
            people = list(bill.get("people") or [])
            if ADMIN_USER not in people:
                people.append(ADMIN_USER)
            bill["people"] = people
            bill["galleries"] = [
                {
                    "id": _uid(),
                    "name": g["name"],
                    "price": g["price"],
                    "buyers": [ADMIN_USER],
                }
                for g in DEFAULT_GALLERIES
            ]
            bill["paid"] = {}
            bill["shipped"] = {}
            # 历史订单保留
            if not isinstance(bill.get("orders"), list):
                bill["orders"] = []
            save_bill(bill)
            self._json(200, {"ok": True, "bill": get_bill()})
            return

        if path == "/api/paycodes/upload":
            user = self._auth()
            if not user or user["role"] != "admin":
                self._json(403, {"ok": False, "error": "需要管理员"})
                return
            label = str(data.get("label") or "收款码").strip() or "收款码"
            raw, ext_or_err = _decode_image_payload(data, MAX_PAY_BYTES)
            if raw is None:
                self._json(400, {"ok": False, "error": ext_or_err})
                return
            ext = ext_or_err if ext_or_err in ALLOWED_PAY_EXT else ".png"
            pid = "pay_" + uuid.uuid4().hex[:10]
            stored = f"{pid}{ext}"
            PAY_DIR.mkdir(parents=True, exist_ok=True)
            (PAY_DIR / stored).write_bytes(raw)
            items = get_paycodes()
            items.append({
                "id": pid,
                "label": label,
                "file": stored,
                "url": f"/uploads/pay/{stored}",
                "created_at": _now(),
            })
            save_paycodes(items)
            self._json(200, {
                "ok": True,
                "paycodes": items,
                "pay_note_hint": PAY_NOTE_HINT,
            })
            return

        if path == "/api/paycodes/delete":
            user = self._auth()
            if not user or user["role"] != "admin":
                self._json(403, {"ok": False, "error": "需要管理员"})
                return
            pid = str(data.get("id") or "").strip()
            items = get_paycodes()
            keep = []
            removed = None
            for it in items:
                if it.get("id") == pid:
                    removed = it
                else:
                    keep.append(it)
            if not removed:
                self._json(404, {"ok": False, "error": "未找到该付款码"})
                return
            fp = PAY_DIR / str(removed.get("file") or "")
            if fp.is_file():
                try:
                    fp.unlink()
                except OSError:
                    pass
            save_paycodes(keep)
            self._json(200, {"ok": True, "paycodes": keep})
            return

        if path == "/api/covers/upload":
            user = self._auth()
            if not user or user["role"] != "admin":
                self._json(403, {"ok": False, "error": "需要管理员"})
                return
            raw, ext_or_err = _decode_image_payload(data, MAX_COVER_BYTES)
            if raw is None:
                self._json(400, {"ok": False, "error": ext_or_err})
                return
            ext = ext_or_err if ext_or_err in ALLOWED_COVER_EXT else ".png"
            cid = "cov_" + uuid.uuid4().hex[:10]
            stored = f"{cid}{ext}"
            COVER_DIR.mkdir(parents=True, exist_ok=True)
            (COVER_DIR / stored).write_bytes(raw)
            _persist_later()
            self._json(200, {
                "ok": True,
                "cover": {
                    "id": cid,
                    "file": stored,
                    "url": f"/uploads/cover/{stored}",
                },
            })
            return

        if path == "/api/covers/delete":
            user = self._auth()
            if not user or user["role"] != "admin":
                self._json(403, {"ok": False, "error": "需要管理员"})
                return
            fname = str(data.get("file") or "").strip()
            if not re.fullmatch(r"cov_[a-f0-9]+\.(png|jpg|jpeg|webp|gif)", fname, re.I):
                self._json(400, {"ok": False, "error": "文件名无效"})
                return
            fp = COVER_DIR / fname
            if fp.is_file():
                try:
                    fp.unlink()
                except OSError:
                    pass
            _persist_later()
            self._json(200, {"ok": True})
            return

        self._json(404, {"ok": False, "error": "not found"})

    def _serve_index(self) -> None:
        raw = STATIC_FILE.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self._cors()
        self.end_headers()
        self.wfile.write(raw)

    def _serve_image_file(self, path: str, directory: Path, pattern: str) -> None:
        name = unquote(path.rsplit("/", 1)[-1])
        if not re.fullmatch(pattern, name, re.I):
            self._json(404, {"ok": False, "error": "invalid file"})
            return
        fp = directory / name
        if not fp.is_file():
            self._json(404, {"ok": False, "error": "file not found"})
            return
        raw = fp.read_bytes()
        ext = fp.suffix.lower()
        ctype = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".gif": "image/gif",
        }.get(ext, "application/octet-stream")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "public, max-age=3600")
        self._cors()
        self.end_headers()
        self.wfile.write(raw)

    def _serve_pay_file(self, path: str) -> None:
        self._serve_image_file(
            path, PAY_DIR, r"pay_[a-f0-9]+\.(png|jpg|jpeg|webp|gif)"
        )

    def _serve_cover_file(self, path: str) -> None:
        self._serve_image_file(
            path, COVER_DIR, r"cov_[a-f0-9]+\.(png|jpg|jpeg|webp|gif)"
        )


def _member_merge(current: dict, incoming: dict, me: str) -> dict:
    """参与者只能把自己加入 buyers；结清/发货只能由管理员操作。"""
    cur = _normalize_bill(current)
    out = {
        "people": list(cur.get("people") or []),
        "galleries": [],
        "paid": dict(cur.get("paid") or {}),
        "shipped": dict(cur.get("shipped") or {}),
        "orders": list(cur.get("orders") or []),
    }
    if me not in out["people"]:
        out["people"].append(me)

    cur_map = {g.get("id"): g for g in (cur.get("galleries") or []) if isinstance(g, dict)}
    inc_map = {g.get("id"): g for g in (incoming.get("galleries") or []) if isinstance(g, dict)}

    for gid, cg in cur_map.items():
        buyers = list(cg.get("buyers") or [])
        ig = inc_map.get(gid)
        if ig:
            ibuyers = list(ig.get("buyers") or [])
            # 只允许追加自己，不允许自行移除；paid 不可由参与者改写
            if me in ibuyers and me not in buyers:
                buyers.append(me)
        row = {
            "id": cg.get("id"),
            "name": cg.get("name"),
            "price": cg.get("price"),
            "buyers": buyers,
            "bought": bool(cg.get("bought")),
        }
        if cg.get("cover_url"):
            row["cover_url"] = cg.get("cover_url")
        if cg.get("cover_file"):
            row["cover_file"] = cg.get("cover_file")
        out["galleries"].append(row)
    return out


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PAY_DIR.mkdir(parents=True, exist_ok=True)
    COVER_DIR.mkdir(parents=True, exist_ok=True)
    # 先从 GitHub 拉快照，再 init（避免空库盖掉云端数据）
    if persist_github is not None and persist_github.enabled():
        print("[persist] GitHub 持久化已启用，正在尝试恢复…")
        persist_github.restore_snapshot(DB_PATH, PAY_DIR, COVER_DIR)
    else:
        print("[persist] 未配置 GITHUB_TOKEN，Redeploy 后本地库可能丢失")
    init_db()
    # 双重每日备份：本机 data/backups/ + GitHub runtime/daily/
    if persist_github is not None:
        try:
            persist_github.start_daily_backup_loop(DB_PATH, PAY_DIR, COVER_DIR)
        except Exception as e:
            print(f"[persist] 每日备份循环未启动: {e}")
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    ips = list_lan_ips() or ["127.0.0.1"]
    print("=" * 56)
    print("众人拾柴已启动")
    print(f"本机:   http://127.0.0.1:{PORT}/")
    print(f"数据目录: {DATA_DIR}")
    for ip in ips:
        print(f"局域网: http://{ip}:{PORT}/")
    if persist_github is not None:
        print(f"持久化: {persist_github.status()}")
    print("按 Ctrl+C 停止")
    print("=" * 56)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
