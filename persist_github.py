#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把本地 SQLite + 付款码快照存到 GitHub 分支，Redeploy 后可恢复。"""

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
from pathlib import Path

GITHUB_TOKEN = (os.environ.get("GITHUB_TOKEN") or "").strip()
GITHUB_REPO = (os.environ.get("GITHUB_REPO") or "bsianaksnxkm8-gif/zhongrenshichai").strip()
GITHUB_BRANCH = (os.environ.get("GITHUB_DATA_BRANCH") or "persist-data").strip()
SNAPSHOT_PATH = (os.environ.get("GITHUB_SNAPSHOT_PATH") or "runtime/snapshot.zip").strip()

_timer: threading.Timer | None = None
_lock = threading.Lock()
_last_error = ""
_last_ok_at = 0.0
_last_action = ""


def enabled() -> bool:
    return bool(GITHUB_TOKEN and GITHUB_REPO)


def status() -> dict:
    return {
        "enabled": enabled(),
        "repo": GITHUB_REPO,
        "branch": GITHUB_BRANCH,
        "path": SNAPSHOT_PATH,
        "last_error": _last_error,
        "last_ok_at": _last_ok_at,
        "last_action": _last_action,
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
        with urllib.request.urlopen(req, timeout=60) as resp:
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


def build_snapshot(db_path: Path, pay_dir: Path, cover_dir: Path | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        meta = {"saved_at": time.time(), "version": 2}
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
        # 清掉旧付款码再恢复，避免残留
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


def push_snapshot(db_path: Path, pay_dir: Path, cover_dir: Path | None = None) -> None:
    global _last_error, _last_ok_at, _last_action
    if not enabled():
        return
    with _lock:
        try:
            _ensure_branch()
            blob = build_snapshot(db_path, pay_dir, cover_dir)
            b64 = base64.b64encode(blob).decode("ascii")
            # 取现有 sha（更新文件需要）
            code, info = _api(
                "GET",
                f"/repos/{GITHUB_REPO}/contents/{SNAPSHOT_PATH}?ref={GITHUB_BRANCH}",
            )
            sha = None
            if code == 200 and isinstance(info, dict):
                sha = info.get("sha")
            body = {
                "message": f"persist snapshot {time.strftime('%Y-%m-%d %H:%M:%S')}",
                "content": b64,
                "branch": GITHUB_BRANCH,
            }
            if sha:
                body["sha"] = sha
            code2, resp = _api(
                "PUT",
                f"/repos/{GITHUB_REPO}/contents/{SNAPSHOT_PATH}",
                body,
            )
            if code2 not in (200, 201):
                raise RuntimeError(str(resp))
            _last_error = ""
            _last_ok_at = time.time()
            _last_action = "push"
            print(f"[persist] 已备份到 GitHub {GITHUB_REPO}@{GITHUB_BRANCH}:{SNAPSHOT_PATH}")
        except Exception as e:
            _last_error = str(e)
            _last_action = "push_error"
            print(f"[persist] 备份失败: {e}")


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
            content = info.get("content") or ""
            encoding = info.get("encoding") or "base64"
            if encoding != "base64":
                raise RuntimeError(f"unexpected encoding {encoding}")
            # GitHub 可能带换行
            raw = base64.b64decode("".join(str(content).split()))
            # 若返回的是 download_url 大文件走 git blob；contents API 对小文件直接给 content
            if info.get("download_url") and len(raw) < 100 and not raw.startswith(b"PK"):
                # 可能 truncated；改用 download_url
                dl = info["download_url"]
                req = urllib.request.Request(
                    dl,
                    headers={
                        "Authorization": f"Bearer {GITHUB_TOKEN}",
                        "User-Agent": "zhongrenshichai-persist",
                        "Accept": "application/vnd.github.raw",
                    },
                )
                with urllib.request.urlopen(req, timeout=60) as resp:
                    raw = resp.read()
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
    if not enabled():
        return

    def _run():
        push_snapshot(db_path, pay_dir, cover_dir)

    with _lock:
        if _timer is not None:
            _timer.cancel()
        _timer = threading.Timer(delay, _run)
        _timer.daemon = True
        _timer.start()
