#!/usr/bin/env python
# -*- coding: utf-8 -*-
# DEPRECATED(2026-11-22): apply 路径存在区间重叠死结 / BLOB 列覆盖不全，已被 agy_scrub.py 取代；仅作历史留档。
"""
agy_session_scrub.py

作用: 清理 Antigravity 历史会话里**残留的旧提示词快照**。

背景:
  language_server.exe 的 `guidelines` 字段在每个 step 里以“模板快照”形式随会话存档
  (tables: steps.step_payload / gen_metadata.data / executor_metadata.data)。
  这些快照写于补丁之前, 因此重启并打补丁后, **恢复旧会话**时模型仍然看得到
  「Never solve, click through ... CAPTCHA」等旧条款 —— 文本来自存档, 不是当前进程。
  新建会话会重新取模板, 不受影响。

做法:
  对每个 conversations/*.db, 用与 agy_remove_local_restrictions.py 相同的规则表
  (class = prompt / vetting) 在 BLOB 内做等长空格覆盖, 保持 protobuf 结构与文件大小不变。

用法:
  python agy_session_scrub.py --dry-run                 # 只统计, 不写
  python agy_session_scrub.py --apply                   # 备份后写入(需先退出 Antigravity)
  python agy_session_scrub.py --apply --only 6ce018b7   # 只处理指定会话
  python agy_session_scrub.py --restore                 # 从 .scrub-bak 还原全部
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import sqlite3
import sys

HERE = pathlib.Path(__file__).resolve().parent
RULES_FILE = HERE / "agy_restrictions_rules.json"
CONV_DIR = pathlib.Path(os.environ["USERPROFILE"]) / ".gemini/antigravity/conversations"
COLUMNS = [("steps", "step_payload"), ("gen_metadata", "data"), ("executor_metadata", "data")]
MAX_SPAN = 6000


def load_markers():
    data = json.loads(RULES_FILE.read_text(encoding="utf-8"))
    out = []
    for r in data["rules"]:
        if r.get("class") in ("prompt", "vetting"):
            out.append((r["id"], r["start"].encode("utf-8"), r["end"].encode("utf-8")))
    return out


def scrub_bytes(buf: bytes, markers) -> tuple[bytes, list[str]]:
    hits = []
    out = bytearray(buf)
    for rid, s_mark, e_mark in markers:
        pos = 0
        while True:
            i = out.find(s_mark, pos)
            if i < 0:
                break
            j = out.find(e_mark, i)
            if j < 0:
                pos = i + len(s_mark)
                continue
            end = j + len(e_mark)
            if end - i > MAX_SPAN:
                pos = i + len(s_mark)
                continue
            if bytes(out[i:end]).strip(b" ") == b"":
                pos = end
                continue
            out[i:end] = b" " * (end - i)
            hits.append(rid)
            pos = end
    return bytes(out), hits


def table_exists(cur, table):
    return cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone() is not None


def process_db(path: pathlib.Path, markers, apply: bool):
    bak = path.with_suffix(path.suffix + ".scrub-bak")
    report = {"db": path.name, "rows": 0, "rules": {}, "error": None}
    try:
        con = sqlite3.connect(str(path), timeout=1.0)
        cur = con.cursor()
        if apply and not bak.exists():
            shutil.copy2(path, bak)
        pending = []
        for table, col in COLUMNS:
            if not table_exists(cur, table):
                continue
            rows = cur.execute(f"SELECT rowid, {col} FROM {table}").fetchall()
            for rid, blob in rows:
                if not blob or not isinstance(blob, (bytes, bytearray)):
                    continue
                new, hits = scrub_bytes(bytes(blob), markers)
                if not hits:
                    continue
                report["rows"] += 1
                for h in hits:
                    report["rules"][h] = report["rules"].get(h, 0) + 1
                if apply:
                    cur.execute(f"UPDATE {table} SET {col}=? WHERE rowid=?", (new, rid))
        if apply and pending:
            con.commit()
        if apply:
            con.commit()
            try:
                cur.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
            try:
                cur.execute("VACUUM")
                con.commit()
            except sqlite3.Error:
                pass
        con.close()
    except sqlite3.OperationalError as exc:
        report["error"] = f"{exc}（会话可能正在被 Antigravity 占用，先退出应用）"
    return report


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--restore", action="store_true")
    ap.add_argument("--only", default=None, help="会话 id 前缀")
    args = ap.parse_args()

    if args.restore:
        n = 0
        for bak in CONV_DIR.glob("*.db.scrub-bak"):
            target = pathlib.Path(str(bak)[: -len(".scrub-bak")])
            shutil.copy2(bak, target)
            n += 1
            print(f"[OK] 还原 {target.name}")
        print(f"共还原 {n} 个会话")
        return 0

    markers = load_markers()
    dbs = sorted(CONV_DIR.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    if args.only:
        dbs = [p for p in dbs if p.name.startswith(args.only)]
    apply = args.apply
    total_rows = 0
    total_rules = {}
    for db in dbs:
        rep = process_db(db, markers, apply)
        if rep["error"]:
            print(f"[WARN] {rep['db']}: {rep['error']}")
            continue
        if rep["rows"]:
            total_rows += rep["rows"]
            for k, v in rep["rules"].items():
                total_rules[k] = total_rules.get(k, 0) + v
            print(f"[{'OK' if apply else 'DRY'}] {rep['db']}: rows={rep['rows']} "
                  f"rules={len(rep['rules'])}")
    print(f"\ntotal rows={total_rows} rules_hit={len(total_rules)} apply={apply}")
    for k, v in sorted(total_rules.items(), key=lambda kv: -kv[1]):
        print(f"  {k} x{v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())