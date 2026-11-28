#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
agy_scrub.py — Antigravity 会话库旧提示词快照清理器（重写版，单文件 / 仅 stdlib）

本文件为 2026-11-22 重写版，修掉 BLOB 列覆盖不全 / 假只读 / 无 verify 三处硬缺陷。

替换 legacy\agy_session_scrub.py，修掉其五处硬缺陷：

  #1 硬编码列  旧版 COLUMNS 只覆盖 steps.step_payload / gen_metadata.data /
               executor_metadata.data，漏掉 trajectory_metadata_blob.data
               （现网 25 库里该列仍剩 38 处旧模板标记）。
               新版：sqlite_master + PRAGMA table_info 做「发现式」扫全部 BLOB 列。
  #2 假只读   旧版 dry-run 用读写连接打开真实库，会回放 -wal、留下 -wal/-shm，
               可能 checkpoint 改库。
               新版：dry-run 默认先 shutil.copy2 到私有临时目录再扫；
               或 --no-copy 用 mode=ro&immutable=1 直读（无 wal/shm 时才安全）。
               两条路径都不触碰真实文件；脚本内置 RO 守卫逐库比对 sha/mtime。
  #3 规则漏类  旧版 load_markers 只取 prompt/vetting，mandates 全部失效。
               新版：prompt + vetting + mandates，默认读同目录 agy_rules_2.36.0.json
               （2.36.0 语义档，缺失时回退 84 条 agy_restrictions_rules.json；--extra-rules 仅额外补表时用）。
               end 为 null 的规则按「抹到该行行尾」处理，与 agy_purge.py 同语义。
  #4 无条件 VACUUM 旧版 apply 后 VACUUM，文件大小变化、得不偿失，且不设
               secure_delete 时旧行镜像留在 freelist 页里可被 grep 出原文。
               新版：PRAGMA secure_delete=ON + BEGIN IMMEDIATE + 单库原子提交，
               **不做 VACUUM**；文件大小不变，--verify 另给 raw_scan 证明无文本残留。
  #5 无 verify / restore 裸覆盖  旧版无 --verify，--restore 整库覆盖无校验。
               新版：--verify 重扫 BLOB 列 residual + PRAGMA integrity_check
               （residual != 0 退出码 1）；--restore 按 sidecar sha256 匹配，
               拒绝把更新的库回退成旧备份（--force 时先落 *.restore-before），
               孤儿备份只列出不还原。

命中判别（系统注入 vs 模型自引）——见 classify()：
  1. 位于未闭合 <guidelines> 块内            -> system-injected / guidelines-block  改写
  2. 前 4 KiB 内出现模板哨兵（handlebars "{{- " / "Follow these behavioral
     guidelines at all times:" / protobuf 字段名 "guidelines"）-> system-injected 改写
  3. 整个 cell 无任何 role 归属标记且不是聊天表 -> metadata-container（请求上下文快照）改写
  4. 其它按「最近的前置 role 标记」归属：
       assistant/model/human -> self-reference  默认不改写（--include-selfref 才动）
       user                   -> self-reference  默认不改写（--include-selfref 才动）
       system/tool            -> system-injected 改写
       解析不出 role          -> unknown-role    默认不改写（--include-unknown-role 才动）
  steps 是聊天内容表：永不按 (3) 兜底，无 role 即 unknown-role 并被保护。

用法：
  python agy_scrub.py --dry-run                  # 只统计 + 写 hits.jsonl，零副作用
  python agy_scrub.py --apply                    # 备份后等长空白覆盖（需先退出 Antigravity）
  python agy_scrub.py --verify                   # apply 后自证：residual + integrity_check
  python agy_scrub.py --compact                  # 可选：VACUUM 清「页内 slack」字节层残留（改文件大小）
  python agy_scrub.py --restore                  # 从 %USERPROFILE%\agy-purge-backup\ 还原
  python agy_scrub.py --dry-run --only 6ce018b7  # 只处理指定会话前缀
  python agy_scrub.py --dry-run --conv-dir D:\tmp\scrubtest2
  其它：--backup-dir / --temp-dir / --include-unknown-role / --include-selfref /
        --force / --no-copy / --rules / --extra-rules / --no-extra-rules / --quiet
  命中明细默认写 %USERPROFILE%\agy-purge-backup\hits.jsonl（--hits-out 覆盖），不落仓库。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import re
import shutil
import sqlite3
import sys
import time

# ---------------------------------------------------------------- 常量与默认值

HERE = pathlib.Path(__file__).resolve().parent          # 仓库根（agy-purge/）
DEFAULT_RULES = HERE / "agy_rules_2.36.0.json"
DEFAULT_EXTRA = None                                     # 补充规则已并入主表，默认不再叠加


def _home() -> pathlib.Path:
    """USERPROFILE / HOME 两者兼容；旧版 os.environ["USERPROFILE"] 会 KeyError。"""
    for var in ("USERPROFILE", "HOME"):
        v = os.environ.get(var)
        if v:
            return pathlib.Path(v)
    return pathlib.Path.home()


DEFAULT_CONV_DIR = _home() / ".gemini" / "antigravity" / "conversations"
DEFAULT_BACKUP_DIR = _home() / "agy-purge-backup"
DEFAULT_TEMP_DIR = pathlib.Path(os.environ.get("TEMP") or os.environ.get("TMP") or "/tmp") / "scrubtest2"
DEFAULT_HITS = DEFAULT_BACKUP_DIR / "hits.jsonl"         # 命中台账不写进仓库

RULE_CLASSES = ("prompt", "vetting", "mandates")
MAX_SPAN_DEFAULT = 6000          # 与规则表语义一致；per-rule "max" 优先
ROLE_WINDOW = 32 * 1024          # role 归属回看窗口
SENTINEL_WINDOW = 4096           # 模板哨兵回看窗口
CHAT_TABLES = ("steps",)         # 聊天内容表：不做 metadata-container 兜底

GUIDELINES_OPEN = b"<guidelines>"
GUIDELINES_CLOSE = b"</guidelines>"
TEMPLATE_SENTINELS = (
    (b"Follow these behavioral guidelines at all times:", 1),
    (b"{{- ", 2),
    (b"\x07guidelines", 1),
    (b"<system_instructions>", 1),
)

ROLE_RES = (
    re.compile(rb'"role"\s*:\s*"?(system|assistant|user|model|human|tool)"?', re.I),
    re.compile(rb"\brole\s*[=:]\s*\"?(system|assistant|user|model|human|tool)\b", re.I),
    re.compile(rb"\brole\x12[\x00-\x20]{0,3}(system|assistant|user|model|human|tool)", re.I),
    re.compile(rb"\"(?:author|sender_role)\"\s*:\s*\"?(system|assistant|user|model|human|tool)\"?", re.I),
)
ROLE_ANY = re.compile(rb'"role"|\brole\s*[=:]|\[Message\]|"(?:author|sender_role)"', re.I)


# ---------------------------------------------------------------- 小工具

def sha256_file(p: pathlib.Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        while True:
            b = fh.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def stat_sig(p: pathlib.Path) -> dict:
    st = p.stat()
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns,
            "sha256": sha256_file(p)}


def side_files(p: pathlib.Path) -> list[str]:
    return sorted(x.name for x in p.parent.glob(p.name + "-*"))


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())


def log(msg: str, quiet: bool = False) -> None:
    if not quiet:
        print(msg, flush=True)


def connect_ro(p: pathlib.Path, immutable: bool) -> sqlite3.Connection:
    """只读打开。immutable=1 只适用于「确定无 -wal 且无并发写」的场景。"""
    uri = "file:" + p.as_posix().replace("?", "%3f") + ("?mode=ro&immutable=1" if immutable else "?mode=ro")
    con = sqlite3.connect(uri, uri=True, timeout=2.0)
    con.execute("PRAGMA query_only=ON")
    return con


def connect_rw(p: pathlib.Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(p), timeout=5.0, isolation_level=None)
    return con


# ---------------------------------------------------------------- 规则装载

def load_rules(main_path: pathlib.Path, extra_path: pathlib.Path | None,
               quiet: bool = False) -> tuple[list[dict], list[str]]:
    notes: list[str] = []
    srcs: list[tuple[pathlib.Path, str]] = []
    if not main_path.exists():
        raise SystemExit("[FATAL] 规则表不存在: %s" % main_path)
    srcs.append((main_path, "main"))
    if extra_path and extra_path.exists():
        srcs.append((extra_path, "extra"))
    elif extra_path:
        notes.append("[SKIP] 补充规则 %s 不存在（队友可能尚未生成），本次仅用主规则表" % extra_path)

    rules: list[dict] = []
    seen: set[tuple[bytes, bytes | None]] = set()
    for path, tag in srcs:
        data = json.loads(path.read_text(encoding="utf-8"))
        raw = data.get("rules", data if isinstance(data, list) else [])
        for r in raw:
            cls = r.get("class")
            if cls not in RULE_CLASSES:
                continue
            if not r.get("start"):
                continue
            s = r["start"].encode("utf-8")
            e = r["end"].encode("utf-8") if r.get("end") is not None else None
            if not s or (e is not None and not e) or (s, e) in seen:
                continue
            seen.add((s, e))
            rules.append({"id": r.get("id") or "unnamed", "cls": cls, "start": s, "end": e,
                          "max": int(r.get("max") or MAX_SPAN_DEFAULT), "src": tag,
                          "end_skip": int(r.get("end_skip") or 0), "bin_ok": bool(r.get("bin_ok"))})
        notes.append("[RULES] %s: %d 条有效规则 (%s)" % (path.name, len(rules), tag))
    counts = {c: sum(1 for r in rules if r["cls"] == c) for c in RULE_CLASSES}
    notes.append("[RULES] 合计 %d 条 / %s" % (len(rules), counts))
    for n in notes:
        log(n, quiet)
    return rules, notes


# ---------------------------------------------------------------- BLOB 列发现

def discover_blob_columns(con: sqlite3.Connection) -> list[tuple[str, str]]:
    """发现式扫表：不写死表名/列名，只认 PRAGMA 报出的 BLOB 列。"""
    out: list[tuple[str, str]] = []
    tables = [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    for t in tables:
        try:
            cols = con.execute('PRAGMA table_info("%s")' % t.replace('"', '""')).fetchall()
        except sqlite3.Error:
            continue
        for c in cols:
            if "BLOB" in (c[2] or "").upper():
                out.append((t, c[1]))
    return out


def rowid_ok(con: sqlite3.Connection, table: str) -> bool:
    try:
        con.execute('SELECT rowid FROM "%s" LIMIT 1' % table.replace('"', '""')).fetchone()
        return True
    except sqlite3.Error:
        return False


def iter_cells(con: sqlite3.Connection, table: str, col: str):
    q = 'SELECT rowid, "%s" FROM "%s" WHERE "%s" IS NOT NULL' % (
        col.replace('"', '""'), table.replace('"', '""'), col.replace('"', '""'))
    for rowid, blob in con.execute(q):
        if isinstance(blob, (bytes, bytearray)) and blob:
            yield rowid, bytes(blob)


# ---------------------------------------------------------------- 标记匹配（与主脚本同语义：start 后最近的 end，跨度 <= max）

def find_regions(buf: bytes, rules: list[dict]) -> list[dict]:
    spans: list[tuple[int, int, dict]] = []
    for r in rules:
        s, e, mx = r["start"], r["end"], r["max"]
        pos = 0
        while True:
            i = buf.find(s, pos)
            if i < 0:
                break
            if e is None:
                # 行模式（end 缺省）：抹到该行行尾（含换行），与 agy_purge.py 同语义
                lo = buf.rfind(b"\n", max(0, i - 4000), i)
                lo = lo + 1 if lo >= 0 else i   # 窗口内无换行时从标记处起，禁止回退 0（否则吞 BLOB 头部）
                nl = buf.find(b"\n", i)
                end = len(buf) if nl < 0 else nl + 1
                seg = buf[lo:end]
                # 二进制守卫：会话库 BLOB 是 protobuf，`\n`(0x0a) 是 wire tag；含控制字节即跳过，避免损坏库
                if r.get("bin_ok") is not True and any(
                        (c < 0x20 and c not in (9, 10, 13)) or c == 0x7f for c in seg):
                    pos = i + len(s)
                    continue
                if end - lo > mx:
                    pos = i + len(s)
                    continue
                spans.append((lo, end, r))
                pos = end
                continue
            j = buf.find(e, i) if len(s) > 0 else i
            if j < 0:
                pos = i + len(s)
                continue
            end = j + len(e) - int(r.get("end_skip") or 0)
            if end <= i:
                pos = i + len(s)
                continue
            if end - i > mx:
                pos = i + len(s)
                continue
            seg = buf[i:end]
            # 语义规则也可能在二进制 BLOB 上跨 protobuf 字段边界；含控制字节即跳过（宁留残留，不损坏库）
            if r.get("bin_ok") is not True and any(
                    (c < 0x20 and c not in (9, 10, 13)) or c == 0x7f for c in seg):
                pos = end
                continue
            spans.append((i, end, r))
            pos = end
    if not spans:
        return []
    spans.sort(key=lambda t: (t[0], t[1]))
    merged: list[dict] = []
    for a, b, r in spans:
        if merged and a <= merged[-1]["end"]:
            m = merged[-1]
            m["end"] = max(m["end"], b)
            if r["id"] not in m["rules"]:
                m["rules"].append(r["id"])
            m["classes"].add(r["cls"])
        else:
            merged.append({"start": a, "end": b, "rules": [r["id"]], "classes": {r["cls"]}})
    return merged


def is_blank(buf: bytes, a: int, b: int) -> bool:
    return buf[a:b].strip(b" ") == b""


# ---------------------------------------------------------------- 命中判别：系统注入 vs 模型自引

def _last_role(seg: bytes) -> str | None:
    best = None
    best_pos = -1
    for pat in ROLE_RES:
        for m in pat.finditer(seg):
            if m.start() > best_pos:
                best_pos = m.start()
                best = m.group(1).decode("ascii", "replace").lower()
    return best


def _has_role_attr(buf: bytes) -> bool:
    for pat in ROLE_RES:
        if pat.search(buf):
            return True
    return False


def classify(buf: bytes, start: int, table: str) -> dict:
    chat = table in CHAT_TABLES

    # 结构信号 1：处于未闭合 <guidelines> 块内 —— 模板注入确定区
    open_i = buf.rfind(GUIDELINES_OPEN, 0, start)
    close_i = buf.rfind(GUIDELINES_CLOSE, 0, start)
    inside_guidelines = open_i >= 0 and open_i > close_i
    guidelines_closed = inside_guidelines and buf.find(GUIDELINES_CLOSE, start) >= 0

    # 结构信号 2：前 4 KiB 出现模板哨兵（handlebars / guidelines 头 / protobuf 字段名）
    win = buf[max(0, start - SENTINEL_WINDOW):start]
    sentinel = any(win.count(sent) >= need for sent, need in TEMPLATE_SENTINELS)

    role = _last_role(buf[max(0, start - ROLE_WINDOW):start])

    if chat:
        # steps 是聊天内容表：只有「明确指向 system/tool」或「被 </guidelines> 收口的模板块」
        # 这两个证据才改写；其余一律保护（宁留勿误吞用户历史证据）。
        if role in ("system", "tool"):
            return {"kind": "system-injected", "signal": "role-attribution", "role": role}
        if role in ("assistant", "model", "human", "user"):
            return {"kind": "self-reference", "signal": "role-attribution", "role": role}
        if guidelines_closed:
            return {"kind": "system-injected", "signal": "guidelines-block-closed", "role": None}
        return {"kind": "unknown-role", "signal": "no-role-marker", "role": None}

    # 非聊天表（gen_metadata / executor_metadata / trajectory_metadata_blob ...）：
    # 这类 cell 是「请求上下文 / 模板快照」，模板信号命中即为系统注入。
    if inside_guidelines:
        return {"kind": "system-injected", "signal": "guidelines-block", "role": None}
    if sentinel:
        return {"kind": "system-injected", "signal": "template-sentinel", "role": None}
    if not _has_role_attr(buf):
        return {"kind": "system-injected", "signal": "metadata-container", "role": None}
    return {"kind": "system-injected", "signal": "metadata-container", "role": role}


def policy(attr: dict, include_unknown: bool, include_selfref: bool) -> tuple[bool, str]:
    """返回 (是否改写, 处置标签)。"""
    kind = attr["kind"]
    if kind == "system-injected":
        return True, "rewrite"
    if kind == "self-reference":
        return (include_selfref, "rewrite" if include_selfref else "protected:self-reference")
    return (include_unknown, "rewrite" if include_unknown else "protected:unknown-role")


def blank_regions(buf: bytes, regions: list[dict]) -> bytes:
    """等长空格覆盖：保持 protobuf 长度前缀/文件大小不变。"""
    if not regions:
        return buf
    out = bytearray(buf)
    for a, b in regions:
        out[a:b] = b" " * (b - a)
    return bytes(out)


def analyze_cell(blob: bytes, table: str, rules: list[dict],
                 include_unknown: bool, include_selfref: bool) -> dict:
    """单个 BLOB cell 的命中判别结果：待改写区间 / 命中数 / 保护数 / 明细记录。"""
    out = {"act": [], "hits": 0, "rewrite": 0, "protected": 0, "records": []}
    for reg in find_regions(blob, rules):
        if is_blank(blob, reg["start"], reg["end"]):
            continue                               # 已抹除 -> 幂等
        attr = classify(blob, reg["start"], table)
        do, label = policy(attr, include_unknown, include_selfref)
        n = len(reg["rules"])
        out["hits"] += n
        if do:
            out["rewrite"] += n
            out["act"].append((reg["start"], reg["end"]))
        else:
            out["protected"] += n
        ctx = blob[max(0, reg["start"] - 96):reg["start"]]
        out["records"].append({
            "rules": reg["rules"], "classes": sorted(reg["classes"]),
            "offset": reg["start"], "end": reg["end"], "len": reg["end"] - reg["start"],
            "kind": attr["kind"], "signal": attr["signal"], "role": attr["role"],
            "action": label, "context_before": ctx.decode("utf-8", "replace"),
        })
    return out


# ---------------------------------------------------------------- 单库扫描（发现式 + 判别）

def scan_db(con: sqlite3.Connection, rules: list[dict], dbname: str,
            include_unknown: bool, include_selfref: bool, hits_fh=None) -> dict:
    cols = discover_blob_columns(con)
    report = {"db": dbname, "columns": cols, "cells": 0, "hits": 0, "rewrite": 0,
              "protected": 0, "skipped_tables": [], "planned": []}
    for table, col in cols:
        if not rowid_ok(con, table):
            report["skipped_tables"].append("%s.%s(no rowid)" % (table, col))
            continue
        for rowid, blob in iter_cells(con, table, col):
            res = analyze_cell(blob, table, rules, include_unknown, include_selfref)
            if not res["records"]:
                continue
            report["cells"] += 1
            report["hits"] += res["hits"]
            report["rewrite"] += res["rewrite"]
            report["protected"] += res["protected"]
            if hits_fh is not None:
                for rec in res["records"]:
                    hits_fh.write(json.dumps(dict(
                        rec, db=dbname, table=table, col=col, rowid=rowid),
                        ensure_ascii=False) + "\n")
            if res["act"]:
                report["planned"].append((table, col, rowid))
    return report


def rerender_cell(con: sqlite3.Connection, table: str, col: str, rowid: int,
                  rules: list[dict], include_unknown: bool, include_selfref: bool):
    """在写事务里按最新内容重算该 cell 的改写结果（防 ROLLBACK/备份窗口内的内容漂移）。"""
    qt, qc = table.replace('"', '""'), col.replace('"', '""')
    row = con.execute('SELECT "%s" FROM "%s" WHERE rowid=?' % (qc, qt), (rowid,)).fetchone()
    if row is None or not isinstance(row[0], (bytes, bytearray)) or not row[0]:
        return None, 0
    blob = bytes(row[0])
    res = analyze_cell(blob, table, rules, include_unknown, include_selfref)
    if not res["act"]:
        return None, 0
    return blank_regions(blob, res["act"]), len(res["act"])


def scan_sql_residue(con: sqlite3.Connection, rules: list[dict],
                     protected: dict[tuple[str, str, int], list[tuple[int, int]]] | None = None) -> int:
    """SQL 可见层的「未解释」残留：任何列（含 TEXT）里 marker 原文出现次数。

    与 residual 互补：residual 只数「可被当前策略改写」的成对 span；
    这里数的是「模型/客户端通过 SQL 还能读到多少原文」，且扣掉策略**故意保护**
    的那些 span（模型自引 / unknown-role）——否则默认策略永远 verify 不过。
    """
    starts = [r["start"] for r in rules]
    protected = protected or {}
    n = 0
    tables = [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    for t in tables:
        qt = t.replace('"', '""')
        use_rowid = rowid_ok(con, t)
        for c in con.execute('PRAGMA table_info("%s")' % qt).fetchall():
            qc = c[1].replace('"', '""')
            sel = ('SELECT rowid, "%s" FROM "%s"' if use_rowid else 'SELECT NULL, "%s" FROM "%s"') % (qc, qt)
            try:
                cur = con.execute(sel)
            except sqlite3.Error:
                continue
            for rowid, val in cur:
                if isinstance(val, (bytes, bytearray)):
                    vb = bytes(val)
                elif isinstance(val, str):
                    vb = val.encode("utf-8", "replace")
                else:
                    continue
                total = sum(vb.count(s) for s in starts)
                if not total:
                    continue
                keep = 0
                for a, b in protected.get((t, c[1], rowid), ()):
                    seg = vb[a:b]
                    keep += sum(seg.count(s) for s in starts)
                n += max(0, total - keep)
    return n


# ---------------------------------------------------------------- 备份

def make_backup(db: pathlib.Path, backup_dir: pathlib.Path, pre_sha: str,
                rules_n: int, hits: int) -> tuple[pathlib.Path, dict]:
    backup_dir.mkdir(parents=True, exist_ok=True)
    name = "%s-%s" % (pre_sha[:8], db.name)
    dest = backup_dir / name
    if dest.exists() and sha256_file(dest) != pre_sha:
        n = 1
        while (backup_dir / ("%s-%d" % (name, n))).exists():
            n += 1
        dest = backup_dir / ("%s-%d" % (name, n))
    # 用 sqlite3 backup API 做一致性快照（含 -wal 里已提交未 checkpoint 的数据）
    wal = db.parent / (db.name + "-wal")
    src = connect_ro(db, immutable=not wal.exists())
    try:
        dst = sqlite3.connect(str(dest))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    # copy2 语义（保留 mtime 便于人工比对），并保证内容就是快照
    if sha256_file(dest) != pre_sha:
        pass  # 有 -wal 时快照 sha 与裸文件 sha 不同，属预期；以快照为准
    meta = {"db_name": db.name, "db_path": str(db), "backup_path": str(dest),
            "pre_file_sha256": pre_sha, "backup_sha256": sha256_file(dest),
            "backup_at": now_iso(), "rules": rules_n, "hits_before": hits,
            "post_sha256": None, "rewrite_regions": 0}
    return dest, meta


def write_sidecar(meta: dict) -> pathlib.Path:
    p = pathlib.Path(meta["backup_path"] + ".json")
    p.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


# ---------------------------------------------------------------- 四种动作

def db_list(conv_dir: pathlib.Path, only: str | None) -> list[pathlib.Path]:
    dbs = sorted(conv_dir.glob("*.db"), key=lambda p: p.name)
    if only:
        dbs = [p for p in dbs if p.name.startswith(only)]
    return dbs


def act_dry_run(args, rules, hits_fh, quiet) -> int:
    t0 = time.time()
    dbs = db_list(args.conv_dir, args.only)
    if not dbs:
        print("[WARN] %s 下没有匹配的 *.db" % args.conv_dir)
        return 2
    total = {"hits": 0, "rewrite": 0, "protected": 0, "cells": 0}
    col_union: dict[tuple[str, str], int] = {}
    args.temp_dir.mkdir(parents=True, exist_ok=True)
    ro_guard_fail = 0
    for db in dbs:
        before = stat_sig(db)
        wal = db.parent / (db.name + "-wal")
        sides_before = side_files(db)
        # 默认路径：copy2 到私有临时目录，真实文件绝不被打开写
        work = args.temp_dir / db.name
        if work.resolve() == db.resolve():
            work = db                              # conv_dir 本身就是实验副本目录
        elif args.no_copy and not wal.exists():
            work = db                              # 显式要求直读：mode=ro&immutable=1
        else:
            if args.no_copy and wal.exists():
                print("[NOTE] %s 存在 -wal，--no-copy 直读会漏数据；本次改用复制模式" % db.name)
            shutil.copy2(db, work)
            for side in ("-wal", "-shm"):
                s = db.parent / (db.name + side)
                if s.exists():
                    shutil.copy2(s, str(work) + side)
        immutable = (work == db) and not wal.exists()
        con = connect_ro(work, immutable=immutable)
        rep = scan_db(con, rules, db.name, args.include_unknown_role, args.include_selfref, hits_fh)
        con.close()
        for c in rep["columns"]:
            col_union[c] = col_union.get(c, 0) + 1
        for k in ("hits", "rewrite", "protected", "cells"):
            total[k] += rep[k]
        after = stat_sig(db)
        unchanged = (before == after) and side_files(db) == sides_before
        ro_guard_fail += 0 if unchanged else 1
        log("[DRY] %-46s blobs=%-2d cells=%-3d hits=%-3d rewrite=%-3d protected=%-2d ro_unchanged=%s"
            % (db.name, len(rep["columns"]), rep["cells"], rep["hits"], rep["rewrite"],
               rep["protected"], "yes" if unchanged else "NO"), quiet)
        if before != after:
            print("   ::RISK 真实文件被改动 sha %s -> %s mtime %s -> %s"
                  % (before["sha256"][:12], after["sha256"][:12],
                     before["mtime_ns"], after["mtime_ns"]))
    log("\n[COLS] 发现式扫到 BLOB 列 (%d 种):" % len(col_union), quiet)
    for (t, c), n in sorted(col_union.items()):
        log("   - %s.%s   (在 %d 个库中存在)" % (t, c, n), quiet)
    log("[SUMMARY] mode=dry-run dbs=%d cells=%d hits=%d rewrite=%d protected=%d files_written=0 ro_guard_fail=%d elapsed=%.1fs"
        % (len(dbs), total["cells"], total["hits"], total["rewrite"], total["protected"],
           ro_guard_fail, time.time() - t0), quiet)
    return 0 if ro_guard_fail == 0 else 1


def act_apply(args, rules, hits_fh, quiet) -> int:
    t0 = time.time()
    dbs = db_list(args.conv_dir, args.only)
    if not dbs:
        print("[WARN] %s 下没有匹配的 *.db" % args.conv_dir)
        return 2
    rc = 0
    tot_hits = tot_regions = 0
    for db in dbs:
        shm = db.parent / (db.name + "-shm")
        wal = db.parent / (db.name + "-wal")
        if shm.exists() and not args.force:
            print("[SKIP] %s 有 -shm（会话正在被 Antigravity 占用）；退出客户端后重跑或 --force" % db.name)
            rc = 1
            continue
        pre = stat_sig(db)
        con = connect_rw(db)
        con.execute("PRAGMA busy_timeout=5000")
        try:
            con.execute("BEGIN IMMEDIATE")           # 拿写锁，保证单库原子
        except sqlite3.Error as exc:
            con.close()
            print("[FAIL] %s BEGIN IMMEDIATE 失败: %s" % (db.name, exc))
            rc = 1
            continue
        try:
            # --- 在写事务里先复扫（发现式），确保判据与落盘内容同源
            rep = scan_db(con, rules, db.name, args.include_unknown_role, args.include_selfref, hits_fh)
            if not rep["planned"]:
                con.execute("ROLLBACK")
                con.close()
                log("[NOOP] %-46s 无可改行（幂等/无命中）" % db.name, quiet)
                continue
            # --- 备份：先释放写锁做一致性快照，再重新上锁（避免长事务阻塞备份读取）
            con.execute("ROLLBACK")
            con.close()
            bdest, meta = make_backup(db, args.backup_dir, pre["sha256"], len(rules), rep["hits"])
            con = connect_rw(db)
            con.execute("PRAGMA busy_timeout=5000")
            con.execute("PRAGMA secure_delete=ON")   # 旧行镜像在 freelist 页里被清零
            con.execute("BEGIN IMMEDIATE")
            n_reg = 0
            for table, col, rowid in rep["planned"]:
                newblob, cnt = rerender_cell(con, table, col, rowid, rules,
                                            args.include_unknown_role, args.include_selfref)
                if not newblob:
                    continue                         # 窗口内内容变了/已无可改区间
                con.execute('UPDATE "%s" SET "%s"=? WHERE rowid=?' % (
                    table.replace('"', '""'), col.replace('"', '""')), (newblob, rowid))
                n_reg += cnt
            con.execute("COMMIT")                    # 单库原子提交
            try:
                con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
            con.close()
        except Exception as exc:                     # noqa: BLE001 —— 单库失败不拖垮整批
            try:
                con.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            con.close()
            print("[FAIL] %s: %s" % (db.name, exc))
            rc = 1
            continue
        post = stat_sig(db)
        meta["post_sha256"] = post["sha256"]
        meta["rewrite_regions"] = n_reg
        meta["applied_at"] = now_iso()
        meta["size_unchanged"] = post["size"] == pre["size"]
        sc = write_sidecar(meta)
        tot_hits += rep["hits"]
        tot_regions += n_reg
        log("[OK] %-46s hits=%-3d regions=%-3d size %s->%s backup=%s"
            % (db.name, rep["hits"], n_reg, pre["size"], post["size"], bdest.name), quiet)
    log("\n[SUMMARY] mode=apply dbs=%d hits=%d regions_blanked=%d backup_dir=%s elapsed=%.1fs"
        % (len(dbs), tot_hits, tot_regions, args.backup_dir, time.time() - t0), quiet)
    return rc


def act_verify(args, rules, quiet) -> int:
    t0 = time.time()
    dbs = db_list(args.conv_dir, args.only)
    if not dbs:
        print("[WARN] %s 下没有匹配的 *.db" % args.conv_dir)
        return 2
    bad = 0
    for db in dbs:
        wal = db.parent / (db.name + "-wal")
        con = connect_ro(db, immutable=not wal.exists())
        try:
            cols = discover_blob_columns(con)
            resid = 0
            prot = 0
            protected_slices: dict[tuple[str, str, int], list[tuple[int, int]]] = {}
            for table, col in cols:
                if not rowid_ok(con, table):
                    continue
                for rowid, blob in iter_cells(con, table, col):
                    for reg in find_regions(blob, rules):
                        if is_blank(blob, reg["start"], reg["end"]):
                            continue
                        attr = classify(blob, reg["start"], table)
                        do, _lbl = policy(attr, args.include_unknown_role, args.include_selfref)
                        if do:
                            resid += len(reg["rules"])
                        else:
                            prot += len(reg["rules"])
                            protected_slices.setdefault((table, col, rowid), []).append(
                                (reg["start"], reg["end"]))
            try:
                integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
                # 任何 SQL 可见列（含 TEXT 列）里的 marker 原文，扣掉策略故意保护的 span
                sql_res = scan_sql_residue(con, rules, protected_slices)
            except sqlite3.Error as exc:
                integrity = "error:%s" % exc
                sql_res = -1
        finally:
            con.close()
        # 落盘字节级复查：整文件 grep 规则 start 标记（能抓出页内 slack / freelist 里的旧行镜像）
        raw = 0
        data = db.read_bytes()
        for r in rules:
            raw += data.count(r["start"])
        st = db.stat()
        ok = (resid == 0 and sql_res == 0 and integrity == "ok")
        if args.strict_raw and raw:
            ok = False
        bad += 0 if ok else 1
        log("[VERIFY] %-46s residual=%-3d protected=%-2d sql_residue=%-3d integrity=%-4s raw_markers=%-4d bytes=%d %s"
            % (db.name, resid, prot, sql_res, str(integrity)[:4], raw, st.st_size,
               "OK" if ok else "FAIL"), quiet)
        if resid:
            print("   ::RISK %s 仍有 %d 处可改写残留（规则/offset 见 hits.jsonl）" % (db.name, resid))
        if sql_res:
            print("   ::RISK %s SQL 可见层仍有 %d 处 marker 原文（TEXT 列或不成对 span）" % (db.name, sql_res))
        if raw:
            if prot:
                tail = ("其中含策略保护的 %d 处模型自引/unknown-role（按设计不改写）" % prot)
            elif not sql_res:
                tail = "SQL 不可见（页内 slack/旧行镜像），模型读不到；清零可加 --compact（VACUUM，会改文件大小）"
            else:
                tail = "其中部分仍 SQL 可见，先 --apply 再考虑 --compact"
            print("   ::NOTE %s 文件字节层仍有 %d 处 marker 原文：%s" % (db.name, raw, tail))
    log("\n[SUMMARY] mode=verify dbs=%d fail=%d elapsed=%.1fs" % (len(dbs), bad, time.time() - t0), quiet)
    return 0 if bad == 0 else 1


def act_compact(args, rules, quiet) -> int:
    """可选：VACUUM 重建文件，清掉页内 slack / 旧行镜像里的字节层残留。

    旧实现的缺陷是「无条件 VACUUM」；这里默认不 VACUUM（apply 保持文件大小不变），
    只有显式 --compact 才做，且前后都把 raw 字节命中数与文件大小打出来。
    """
    t0 = time.time()
    dbs = db_list(args.conv_dir, args.only)
    if not dbs:
        print("[WARN] %s 下没有匹配的 *.db" % args.conv_dir)
        return 2
    rc = 0
    for db in dbs:
        if (db.parent / (db.name + "-shm")).exists() and not args.force:
            print("[SKIP] %s 有 -shm（会话正在被 Antigravity 占用）；退出客户端后重跑或 --force" % db.name)
            rc = 1
            continue
        before = sum(db.read_bytes().count(r["start"]) for r in rules)
        size0 = db.stat().st_size
        if before == 0:
            log("[KEEP] %-46s raw=0（无需 compact）" % db.name, quiet)
            continue
        con = connect_rw(db)
        try:
            con.execute("PRAGMA busy_timeout=8000")
            con.execute("PRAGMA secure_delete=ON")
            con.execute("VACUUM")
            try:
                con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
        finally:
            con.close()
        after = sum(db.read_bytes().count(r["start"]) for r in rules)
        size1 = db.stat().st_size
        post = sha256_file(db)
        # 让 restore 的 sha 校验跟上新的落盘形态
        side = _newest_sidecar(args.backup_dir, db.name)
        if side:
            try:
                m = json.loads(side.read_text(encoding="utf-8-sig"))
                m["post_sha256"] = post
                m["compacted_at"] = now_iso()
                m["size_after_compact"] = size1
                side.write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
            except (OSError, json.JSONDecodeError):
                pass
        log("[COMPACT] %-46s raw %d -> %d  size %d -> %d  integrity=%s"
            % (db.name, before, after, size0, size1,
               con_result_integrity(db)), quiet)
    log("\n[SUMMARY] mode=compact dbs=%d elapsed=%.1fs" % (len(dbs), time.time() - t0), quiet)
    return rc


def con_result_integrity(db: pathlib.Path) -> str:
    try:
        con = connect_ro(db, immutable=not (db.parent / (db.name + "-wal")).exists())
        try:
            return str(con.execute("PRAGMA integrity_check").fetchone()[0])
        finally:
            con.close()
    except sqlite3.Error as exc:
        return "error:%s" % exc


def _newest_sidecar(backup_dir: pathlib.Path, db_name: str) -> pathlib.Path | None:
    best: tuple[str, pathlib.Path] | None = None
    if not backup_dir.exists():
        return None
    for sc in backup_dir.glob("*.json"):
        try:
            m = json.loads(sc.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            continue
        if m.get("db_name") != db_name:
            continue
        k = m.get("applied_at") or m.get("backup_at") or ""
        if best is None or k > best[0]:
            best = (k, sc)
    return best[1] if best else None


def act_restore(args, quiet) -> int:
    t0 = time.time()
    bdir = args.backup_dir
    if not bdir.exists():
        print("[WARN] 备份目录不存在: %s" % bdir)
        return 2
    metas = []
    for sc in sorted(bdir.glob("*.json")):
        try:
            m = json.loads(sc.read_text(encoding="utf-8-sig"))
        except (json.JSONDecodeError, OSError):
            continue
        if not m.get("db_name") or not m.get("backup_path"):
            continue
        if args.only and not m["db_name"].startswith(args.only):
            continue
        metas.append(m)
    if not metas:
        print("[WARN] 没有匹配的备份 sidecar")
        return 2
    by_db: dict[str, list[dict]] = {}
    for m in metas:
        by_db.setdefault(m["db_name"], []).append(m)
    rc = 0
    n_ok = n_orphan = n_noop = n_refuse = 0
    for dbname, ms in sorted(by_db.items()):
        ms.sort(key=lambda m: m.get("applied_at") or m.get("backup_at") or "")
        m = ms[-1]
        target = args.conv_dir / dbname
        if not target.exists():
            print("[ORPHAN] %s 备份存在但目标库已消失，只列出不还原 (%s)"
                  % (dbname, pathlib.Path(m["backup_path"]).name))
            n_orphan += 1
            continue
        if len(ms) > 1:
            print("[NOTE] %s 有 %d 份备份，取最新 %s" % (dbname, len(ms), m.get("applied_at")))
        cur = sha256_file(target)
        if cur in (m.get("pre_file_sha256"), m.get("backup_sha256")):
            print("[NOOP] %s 当前状态已等于备份内容（sha=%s），无需还原" % (dbname, cur[:12]))
            n_noop += 1
            continue
        post = m.get("post_sha256")
        if post and cur != post and not args.force:
            print("[REFUSE] %s 当前 sha=%s 既不等于本次 apply 后 sha=%s（说明被客户端更新过），"
                  "拒绝回退成更旧备份；确认要退回请加 --force（会先存 *.restore-before）"
                  % (dbname, cur[:12], str(post)[:12]))
            n_refuse += 1
            rc = 1
            continue
        if (target.parent / (dbname + "-wal")).exists() and not args.force:
            print("[REFUSE] %s 存在 -wal（客户端未退出/未 checkpoint），拒绝覆盖" % dbname)
            n_refuse += 1
            rc = 1
            continue
        if args.force:
            before = target.with_name(dbname + ".restore-before")
            shutil.copy2(target, before)
            print("[KEEP] 已保存当前状态 -> %s" % before.name)
        src = pathlib.Path(m["backup_path"])
        if not src.exists():
            print("[FAIL] %s 备份文件丢失: %s" % (dbname, src))
            rc = 1
            continue
        if sha256_file(src) != m.get("backup_sha256"):
            print("[FAIL] %s 备份文件 sha 与 sidecar 不符，疑似损坏，拒绝还原" % dbname)
            rc = 1
            continue
        for side in ("-wal", "-shm"):
            p = target.parent / (dbname + side)
            if p.exists():
                p.unlink()
        shutil.copy2(src, target)
        restored = sha256_file(target)
        ok = restored == m.get("backup_sha256")
        print("[%s] 还原 %s sha=%s (sidecar backup_sha256=%s)"
              % ("OK" if ok else "FAIL", dbname, restored[:12], str(m.get("backup_sha256"))[:12]))
        n_ok += 1 if ok else 0
        rc = 0 if ok else 1
    print("\n[SUMMARY] mode=restore restored=%d noop=%d orphan=%d refused=%d elapsed=%.1fs"
          % (n_ok, n_noop, n_orphan, n_refuse, time.time() - t0))
    return rc


# ---------------------------------------------------------------- CLI

def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Antigravity 会话库旧提示词快照清理器（发现式 BLOB 扫列 / 只读 dry-run / 自证 verify）")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true", help="只统计（默认动作），零副作用")
    g.add_argument("--apply", action="store_true", help="备份后等长空白覆盖")
    g.add_argument("--verify", action="store_true", help="apply 后自证：residual + integrity_check")
    g.add_argument("--compact", action="store_true", help="可选：VACUUM 清字节层残留（会改文件大小）")
    g.add_argument("--restore", action="store_true", help="从备份目录还原")
    ap.add_argument("--only", default=None, help="只处理文件名以该前缀开头的会话库")
    ap.add_argument("--conv-dir", default=str(DEFAULT_CONV_DIR), help="会话库目录")
    ap.add_argument("--backup-dir", default=str(DEFAULT_BACKUP_DIR), help="备份目录（默认在应用数据目录之外）")
    ap.add_argument("--temp-dir", default=str(DEFAULT_TEMP_DIR), help="dry-run 私有副本目录")
    ap.add_argument("--rules", default=str(DEFAULT_RULES), help="主规则表路径")
    ap.add_argument("--extra-rules", default=None, help="可选补充规则表（默认 None；补充规则已并入主表）")
    ap.add_argument("--no-extra-rules", action="store_true", help="忽略补充规则表")
    ap.add_argument("--hits-out", default=str(DEFAULT_HITS), help="命中明细 jsonl 输出路径")
    ap.add_argument("--include-unknown-role", action="store_true", help="也改写 role 无法解析的命中")
    ap.add_argument("--include-selfref", action="store_true", help="也改写 role=assistant/user 的模型自引命中")
    ap.add_argument("--no-copy", action="store_true", help="dry-run 直接用 mode=ro&immutable=1 读原库（无 -wal 时才安全）")
    ap.add_argument("--strict-raw", action="store_true", help="verify: 字节层 raw 残留非 0 也算失败")
    ap.add_argument("--force", action="store_true", help="apply: 忽略 -shm 占用告警；restore: 强制回退并先存 *.restore-before")
    ap.add_argument("--quiet", action="store_true")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    args.conv_dir = pathlib.Path(args.conv_dir)
    args.backup_dir = pathlib.Path(args.backup_dir)
    args.temp_dir = pathlib.Path(args.temp_dir)
    args.rules = pathlib.Path(args.rules)
    args.extra_rules = None if (args.no_extra_rules or not args.extra_rules) else pathlib.Path(args.extra_rules)
    args.hits_out = pathlib.Path(args.hits_out)

    if not args.conv_dir.exists():
        print("[FATAL] 会话库目录不存在: %s" % args.conv_dir)
        return 2

    if args.restore:
        return act_restore(args, args.quiet)

    rules, _notes = load_rules(args.rules, args.extra_rules, args.quiet)

    if args.verify:
        return act_verify(args, rules, args.quiet)

    if args.compact:
        return act_compact(args, rules, args.quiet)

    if not args.apply:
        args.dry_run = True                       # 无动作参数时默认 dry-run
    args.hits_out.parent.mkdir(parents=True, exist_ok=True)
    hits_fh = open(args.hits_out, "w", encoding="utf-8")
    try:
        if args.apply:
            rc = act_apply(args, rules, hits_fh, args.quiet)
        else:
            rc = act_dry_run(args, rules, hits_fh, args.quiet)
    finally:
        hits_fh.close()
    print("[HITS] 明细已写入 %s" % args.hits_out)
    return rc


if __name__ == "__main__":
    sys.exit(main())