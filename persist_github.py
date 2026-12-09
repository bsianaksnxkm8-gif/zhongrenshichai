#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把本地 SQLite + 付款码快照存到 GitHub 分支，Redeploy 后可恢复。

双重备份：
1. 实时：runtime/snapshot.zip（启动恢复用）
2. 每日：本地 data/backups/YYYY-MM-DD.zip + GitHub runtime/daily/YYYY-MM-DD.zip
   按日留档，不被后续空库覆盖冲掉历史。
"""

from __future__ import annotations

import base64
import io
import json
import os
import threading
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path

GITHUB_TOKEN = (os.environ.get("GITHUB_TOKEN") or "").strip()
GITHUB_REPO = (os.environ.get("GITHUB_REPO") or "bsianaksnxkm8-gif/zhongrenshichai").strip()
GITHUB_BRANCH = (os.environ.get("GITHUB_DATA_BRANCH") or "persist-data").strip()
SNAPSHOT_PATH = (os.environ.get("GITHUB_SNAPSHOT_PATH") or "runtime/snapshot.zip").strip()
DAILY_PREFIX = (os.environ.get("GITHUB_DAILY_PREFIX") or "runtime/daily").strip().rstrip("/")
LOCAL_BACKUP_KEEP_DAYS = int(os.environ.get("LOCAL_BACKUP_KEEP_DAYS") or "60")

_timer: threading.Timer | None = None
_daily_timer: threading.Timer | None = None
_lock = threading.Lock()
_last_error = ""
_last_ok_at = 0.0
_last_action = ""
_last_daily_day = ""
_last_daily_ok_at = 0.0


def enabled() -> bool:
    return bool(GITHUB_TOKEN and GITHUB_REPO)


def status() -> dict:
    return {
        "enabled": enabled(),
        "repo": GITHUB_REPO,
        "branch": GITHUB_BRANCH,
        "path": SNAPSHOT_PATH,
        "daily_prefix": DAILY_PREFIX,
        "last_error": _last_error,
        "last_ok_at": _last_ok_at,
        "last_action": _last_action,
        "last_daily_day": _last_daily_day,
        "last_daily_ok_at": _last_daily_ok_at,
    }


def _api(method: str, url_path: str, body: dict | None = None) -> tuple[int, dict | list | str]:
    url = f"https://api.github.com{url_path}"
    data = None
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "zhongrenshichai-persist",
    }
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read()
            if not raw:
                return resp.status, {}
            try:
                return resp.status, json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError:
                return resp.status, raw.decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(err_body)
        except json.JSONDecodeError:
            parsed = {"message": err_body}
        return e.code, parsed


def _ensure_branch() -> None:
    """persist-data 分支不存在则从 main/master 创建。"""
    code, ref = _api("GET", f"/repos/{GITHUB_REPO}/git/ref/heads/{GITHUB_BRANCH}")
    if code == 200:
        return
    for base in ("main", "master"):
        code, base_ref = _api("GET", f"/repos/{GITHUB_REPO}/git/ref/heads/{base}")
        if code != 200 or not isinstance(base_ref, dict):
            continue
        sha = ((base_ref.get("object") or {}).get("sha")) or ""
        if not sha:
            continue
        c, _ = _api(
            "POST",
            f"/repos/{GITHUB_REPO}/git/refs",
            {"ref": f"refs/heads/{GITHUB_BRANCH}", "sha": sha},
        )
        if c in (200, 201):
            return
    raise RuntimeError(f"无法创建分支 {GITHUB_BRANCH}")


def _today() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")


def _local_backup_dir(db_path: Path) -> Path:
    d = db_path.parent / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def build_snapshot(db_path: Path, pay_dir: Path, cover_dir: Path | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        meta = {
            "saved_at": time.time(),
            "version": 2,
            "day": _today(),
        }
        zf.writestr("meta.json", json.dumps(meta, ensure_ascii=False))
        if db_path.is_file():
            zf.write(db_path, "bill.db")
        if pay_dir.is_dir():
            for fp in sorted(pay_dir.iterdir()):
                if fp.is_file():
                    zf.write(fp, f"paycodes/{fp.name}")
        if cover_dir is not None and cover_dir.is_dir():
            for fp in sorted(cover_dir.iterdir()):
                if fp.is_file():
                    zf.write(fp, f"covers/{fp.name}")
    return buf.getvalue()


def extract_snapshot(blob: bytes, db_path: Path, pay_dir: Path, cover_dir: Path | None = None) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    pay_dir.mkdir(parents=True, exist_ok=True)
    if cover_dir is not None:
        cover_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(blob), "r") as zf:
        names = set(zf.namelist())
        if "bill.db" in names:
            db_path.write_bytes(zf.read("bill.db"))
        for old in list(pay_dir.glob("*")):
            if old.is_file():
                try:
                    old.unlink()
                except OSError:
                    pass
        if cover_dir is not None:
            for old in list(cover_dir.glob("*")):
                if old.is_file():
                    try:
                        old.unlink()
                    except OSError:
                        pass
        for name in names:
            if name.endswith("/"):
                continue
            if name.startswith("paycodes/"):
                target = pay_dir / Path(name).name
                target.write_bytes(zf.read(name))
            elif cover_dir is not None and name.startswith("covers/"):
                target = cover_dir / Path(name).name
                target.write_bytes(zf.read(name))


def _put_github_file(path: str, blob: bytes, message: str) -> None:
    b64 = base64.b64encode(blob).decode("ascii")
    code, info = _api(
        "GET",
        f"/repos/{GITHUB_REPO}/contents/{path}?ref={GITHUB_BRANCH}",
    )
    sha = None
    if code == 200 and isinstance(info, dict):
        sha = info.get("sha")
    body = {
        "message": message,
        "content": b64,
        "branch": GITHUB_BRANCH,
    }
    if sha:
        body["sha"] = sha
    code2, resp = _api(
        "PUT",
        f"/repos/{GITHUB_REPO}/contents/{path}",
        body,
    )
    if code2 not in (200, 201):
        raise RuntimeError(str(resp))


def _prune_local_backups(backup_dir: Path) -> None:
    if LOCAL_BACKUP_KEEP_DAYS <= 0:
        return
    cutoff = time.time() - LOCAL_BACKUP_KEEP_DAYS * 86400
    for fp in backup_dir.glob("*.zip"):
        try:
            if fp.stat().st_mtime < cutoff and not fp.name.startswith("pre-restore-"):
                fp.unlink()
        except OSError:
            pass


def save_local_daily(db_path: Path, blob: bytes, day: str | None = None) -> Path:
    """本机按日备份（双重之一）。"""
    day = day or _today()
    backup_dir = _local_backup_dir(db_path)
    target = backup_dir / f"{day}.zip"
    target.write_bytes(blob)
    _prune_local_backups(backup_dir)
    return target


def push_daily_archive(blob: bytes, day: str | None = None) -> str:
    """GitHub 按日归档（双重之二）。同日可覆盖更新，跨日保留。"""
    global _last_daily_day, _last_daily_ok_at
    day = day or _today()
    path = f"{DAILY_PREFIX}/{day}.zip"
    _put_github_file(path, blob, f"daily archive {day}")
    _last_daily_day = day
    _last_daily_ok_at = time.time()
    print(f"[persist] 已写每日归档 {GITHUB_REPO}@{GITHUB_BRANCH}:{path}")
    return path


def ensure_daily_backup(
    db_path: Path,
    pay_dir: Path,
    cover_dir: Path | None = None,
    force: bool = False,
) -> None:
    """若今天尚未做每日双备份则补做。"""
    global _last_error, _last_action, _last_daily_day
    day = _today()
    local_path = _local_backup_dir(db_path) / f"{day}.zip"
    need_local = force or (not local_path.is_file())
    need_remote = force or (_last_daily_day != day)
    if not need_local and not need_remote:
        return
    blob = build_snapshot(db_path, pay_dir, cover_dir)
    if need_local:
        save_local_daily(db_path, blob, day)
        print(f"[persist] 本机每日备份 {local_path}")
    if need_remote and enabled():
        try:
            _ensure_branch()
            push_daily_archive(blob, day)
        except Exception as e:
            _last_error = str(e)
            _last_action = "daily_error"
            print(f"[persist] 每日云端归档失败: {e}")


def push_snapshot(db_path: Path, pay_dir: Path, cover_dir: Path | None = None) -> None:
    global _last_error, _last_ok_at, _last_action
    if not enabled():
        # 无 token 时仍写本机日备
        try:
            blob = build_snapshot(db_path, pay_dir, cover_dir)
            save_local_daily(db_path, blob)
        except Exception as e:
            print(f"[persist] 本机备份失败: {e}")
        return
    with _lock:
        try:
            _ensure_branch()
            blob = build_snapshot(db_path, pay_dir, cover_dir)
            _put_github_file(
                SNAPSHOT_PATH,
                blob,
                f"persist snapshot {time.strftime('%Y-%m-%d %H:%M:%S')}",
            )
            # 本机日备始终写；云端日备每天至少一次
            save_local_daily(db_path, blob)
            day = _today()
            if _last_daily_day != day:
                push_daily_archive(blob, day)
            _last_error = ""
            _last_ok_at = time.time()
            _last_action = "push"
            print(f"[persist] 已备份到 GitHub {GITHUB_REPO}@{GITHUB_BRANCH}:{SNAPSHOT_PATH}")
        except Exception as e:
            _last_error = str(e)
            _last_action = "push_error"
            print(f"[persist] 备份失败: {e}")


def _download_raw(download_url: str) -> bytes:
    req = urllib.request.Request(
        download_url,
        headers={
            "Authorization": f"Bearer {GITHUB_TOKEN}",
            "User-Agent": "zhongrenshichai-persist",
            "Accept": "application/vnd.github.raw",
        },
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.read()


def restore_snapshot(db_path: Path, pay_dir: Path, cover_dir: Path | None = None) -> bool:
    """启动时从 GitHub 拉快照。成功返回 True。"""
    global _last_error, _last_ok_at, _last_action
    if not enabled():
        return False
    with _lock:
        try:
            _ensure_branch()
            code, info = _api(
                "GET",
                f"/repos/{GITHUB_REPO}/contents/{SNAPSHOT_PATH}?ref={GITHUB_BRANCH}",
            )
            if code == 404:
                _last_action = "restore_miss"
                print("[persist] 远端尚无快照，跳过恢复")
                return False
            if code != 200 or not isinstance(info, dict):
                raise RuntimeError(str(info))
            raw = b""
            # 大文件优先 download_url，避免 contents 截断
            dl = info.get("download_url")
            size = int(info.get("size") or 0)
            if dl and size > 500_000:
                raw = _download_raw(str(dl))
            else:
                content = info.get("content") or ""
                encoding = info.get("encoding") or "base64"
                if encoding != "base64":
                    raise RuntimeError(f"unexpected encoding {encoding}")
                raw = base64.b64decode("".join(str(content).split()))
                if dl and (len(raw) < 100 or not raw.startswith(b"PK")):
                    raw = _download_raw(str(dl))
            if not raw.startswith(b"PK"):
                raise RuntimeError("snapshot 不是有效 zip")
            extract_snapshot(raw, db_path, pay_dir, cover_dir)
            _last_error = ""
            _last_ok_at = time.time()
            _last_action = "restore"
            print(f"[persist] 已从 GitHub 恢复快照 ({len(raw)} bytes)")
            return True
        except Exception as e:
            _last_error = str(e)
            _last_action = "restore_error"
            print(f"[persist] 恢复失败: {e}")
            return False


def schedule_push(
    db_path: Path,
    pay_dir: Path,
    cover_dir: Path | None = None,
    delay: float = 2.0,
) -> None:
    """防抖：频繁保存时合并成一次上传。"""
    global _timer

    def _run():
        push_snapshot(db_path, pay_dir, cover_dir)

    with _lock:
        if _timer is not None:
            _timer.cancel()
        _timer = threading.Timer(delay, _run)
        _timer.daemon = True
        _timer.start()


def start_daily_backup_loop(
    db_path: Path,
    pay_dir: Path,
    cover_dir: Path | None = None,
    interval_sec: float = 3600.0,
) -> None:
    """每小时检查一次：跨日则自动做双重日备。"""
    global _daily_timer

    def _tick():
        try:
            ensure_daily_backup(db_path, pay_dir, cover_dir, force=False)
        except Exception as e:
            print(f"[persist] 每日备份检查失败: {e}")
        finally:
            start_daily_backup_loop(db_path, pay_dir, cover_dir, interval_sec)

    # 启动时先尝试一次
    try:
        ensure_daily_backup(db_path, pay_dir, cover_dir, force=False)
    except Exception as e:
        print(f"[persist] 启动日备失败: {e}")

    t = threading.Timer(interval_sec, _tick)
    t.daemon = True
    t.start()
    _daily_timer = t
