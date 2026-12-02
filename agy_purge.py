#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
agy_purge.py —— Antigravity 本地限制移除（并集写入 / 原子替换 / 自证版）

本文件为 2026-11-22 重写版，修掉并集/原子写入/verify 恒真三处缺陷。

相比 legacy/agy_remove_local_restrictions.py，修掉三类硬缺陷：
  1) 同 start 规则不再判「区间重叠」中止：写盘对象是候选区间的**并集**；
  2) 207 MB 写入改为「同目录临时文件 + os.replace() 原子替换」，中断不会留半个 PE；
  3) verify 不再恒真：同时检查 (a) 各规则 start 标记是否已消失/已抹成空格，
     (b) grepset 关键词普查，(c) 文件长度 + MZ/PE + 区间外字节零改动（对原始件）。

用法:
  python agy_purge.py --scan                     # 只报告候选区间与并集统计
  python agy_purge.py --apply                    # 备份 + 并集抹除 + 原子替换 + 自证
  python agy_purge.py --verify                   # 复核当前目标
  python agy_purge.py --census                   # 关键词普查（grepset）
  python agy_purge.py --list-backups
  python agy_purge.py --restore <备份名或 sha8>
可选:
  --target PATH        覆盖目标（默认取规则表 target）
  --rules PATH         基础规则表（默认同目录 agy_rules_2.37.0.json，207 条；缺失即报错，不回退旧表）
  --extra PATH         可选的补充规则表（默认 None：规则已合并进主表，无需再指定）
  --grepset PATH       关键词清单（默认同目录 agy_grepset.json）
  --class a,b          只处理指定 class
  --no-backup          不额外备份（默认会备份到 %USERPROFILE%\\agy-purge-backup）
  --force              目标被占用时也继续（默认先探测独占打开）

台账落在备份目录（%USERPROFILE%\\agy-purge-backup\\ledger.jsonl），不写进仓库。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import shutil
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
# 默认语义表：最新构建的规则表（2.37.0）。缺失时直接报错，绝不静默回退到含失效 offset 的旧表。
DEFAULT_RULES = HERE / "agy_rules_2.37.0.json"
DEFAULT_EXTRA = None
DEFAULT_GEPSET = HERE / "agy_grepset.json"
BACKUP_DIR = pathlib.Path(os.environ.get("USERPROFILE", os.path.expanduser("~"))) / "agy-purge-backup"
LEDGER = BACKUP_DIR / "ledger.jsonl"


# ---------- 基础工具 ----------

def expand(s: str) -> pathlib.Path:
    for k, v in (
        ("%LOCALAPPDATA%", os.environ.get("LOCALAPPDATA", "")),
        ("%APPDATA%", os.environ.get("APPDATA", "")),
        ("%USERPROFILE%", os.environ.get("USERPROFILE", "")),
    ):
        if k in s and not v:
            sys.exit(f"[FAIL] 环境变量 {k} 未设置，无法解析 target")
        s = s.replace(k, v)
    return pathlib.Path(os.path.expanduser(s))


def sha256_file(p: pathlib.Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def pe_check(buf: bytes) -> bool:
    if buf[:2] != b"MZ":
        return False
    lfanew = int.from_bytes(buf[0x3C:0x40], "little")
    return 0 < lfanew < len(buf) - 4 and buf[lfanew:lfanew + 4] == b"PE\x00\x00"


def load_rules(base: pathlib.Path, extra: pathlib.Path | None, classes: set[str] | None):
    data = json.loads(base.read_text(encoding="utf-8"))
    rules = list(data["rules"])
    cfg_target = data.get("target")
    if extra and extra.is_file():
        ex = json.loads(extra.read_text(encoding="utf-8"))
        add = ex.get("rules", [])
        have = {r["id"] for r in rules}
        conflicts = [r["id"] for r in add if r["id"] in have]
        if conflicts:
            print(f"[WARN] 补充规则 id 与基础表重复，已忽略: {conflicts}")
        rules += [r for r in add if r["id"] not in have]
        print(f"[INFO] 合并补充规则 {len(add)} 条（来源 {extra}）")
    if classes:
        rules = [r for r in rules if r["class"] in classes]
    return rules, cfg_target


def find_spans(buf: bytes, rules: list[dict]):
    """返回 (hits, warns)。语义与仓库原版一致：start 之后最近一次 end，跨度受 max 约束。"""
    hits, warns = [], []
    for r in rules:
        # 偏移模式：规则自带 offset/len（等长抹除下偏移永久稳定），不受非 ASCII 标记编码影响
        if r.get("offset") is not None and r.get("len"):
            i, end = int(r["offset"]), int(r["offset"]) + int(r["len"])
            if not (0 <= i < end <= len(buf)):
                warns.append(f"{r['id']}: offset 越界，跳过")
                continue
            span = buf[i:end]
            if span.strip(b" ") == b"":
                continue
            hits.append({"id": r["id"], "class": r["class"], "start": i, "end": end,
                         "len": end - i, "blanked": False,
                         "head": span[:64].decode("latin-1", "replace")})
            continue
        s = r["start"].encode("utf-8")
        if r.get("end") is None:
            # 行模式：end 缺省 → 抹到该行行尾（含换行）
            pos, found = 0, 0
            while True:
                i = buf.find(s, pos)
                if i < 0:
                    break
                lo = buf.rfind(b"\n", max(0, i - 4000), i)
                lo = lo + 1 if lo >= 0 else i   # 窗口内无换行时从标记处起，禁止回退到 0（否则会吞 BLOB/PE 头部）
                nl = buf.find(b"\n", i)
                end = len(buf) if nl < 0 else nl + 1
                seg = buf[lo:end]
                # 二进制守卫：`\n`(0x0a) 同时是 protobuf wire tag；行模式若区间含不可打印控制字节就直接跳过，
                # 避免把会话库 BLOB 的 wire tag / 长度 varint 抹成空格。
                if r.get("bin_ok") is not True and any(
                        (c < 0x20 and c not in (9, 10, 13)) or c == 0x7f for c in seg):
                    warns.append(f"{r['id']}: 行模式区间含二进制控制字节，跳过")
                    pos = i + len(s)
                    continue
                if end - lo > r.get("max", 2000):
                    warns.append(f"{r['id']}: 行跨度过大，跳过")
                    pos = i + len(s)
                    continue
                span = buf[lo:end]
                if span.strip(b" ") == b"":
                    pos = end
                    continue
                hits.append({"id": r["id"], "class": r["class"], "start": lo, "end": end,
                             "len": end - lo, "blanked": False,
                             "head": span[:64].decode("latin-1", "replace")})
                found += 1
                pos = end
            if found == 0:
                warns.append(f"{r['id']}: 本构建零命中（可能已抹除，或条款被改写/移位）")
            continue
        e = r["end"].encode("utf-8")
        cap = r.get("max", 6000)
        pos, found = 0, 0
        while True:
            i = buf.find(s, pos)
            if i < 0:
                break
            j = buf.find(e, i)
            if j < 0:
                warns.append(f"{r['id']}: start@{i} 尾标记缺失")
                pos = i + len(s)
                continue
            end = j + len(e) - int(r.get("end_skip") or 0)
            if end <= i:
                warns.append(f"{r['id']}: start@{i} end_skip 过大，跳过")
                pos = i + len(s)
                continue
            if end - i > cap:
                warns.append(f"{r['id']}: start@{i} 跨度 {end - i} B > max {cap}，跳过（不视为完成）")
                pos = i + len(s)
                continue
            span = buf[i:end]
            hits.append({
                "id": r["id"], "class": r["class"], "start": i, "end": end, "len": end - i,
                "blanked": span.strip(b" ") == b"", "head": span[:64].decode("latin-1", "replace"),
            })
            found += 1
            pos = end
        if found == 0:
            warns.append(f"{r['id']}: 本构建零命中（可能已抹除，或条款被改写/移位）")
    hits.sort(key=lambda h: h["start"])
    return hits, warns


def union_spans(hits: list[dict]) -> list[dict]:
    ordered = sorted(hits, key=lambda h: (h["start"], -h["end"]))
    out: list[dict] = []
    for h in ordered:
        if out and h["start"] <= out[-1]["end"]:
            prev = out[-1]
            prev["end"] = max(prev["end"], h["end"])
            prev["len"] = prev["end"] - prev["start"]
            if h["id"] not in prev["ids"]:
                prev["ids"].append(h["id"])
            prev["classes"] = sorted({*prev["classes"], h["class"]})
        else:
            n = dict(h)
            n["ids"], n["classes"] = [h["id"]], [h["class"]]
            out.append(n)
    return out


def is_locked(p: pathlib.Path) -> bool:
    try:
        with open(p, "rb+"):
            return False
    except PermissionError:
        return True


def atomic_write(target: pathlib.Path, data: bytes) -> None:
    """同目录临时文件 + os.replace（同卷 rename 原子），中断不会留下半个 PE。"""
    fd, tmp = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp-patched", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def backup_target(target: pathlib.Path, sha8: str) -> pathlib.Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    dst = BACKUP_DIR / f"{target.name}.{sha8}.orig"
    if not dst.exists():
        shutil.copy2(target, dst)
    return dst


def starts_left(buf: bytes, rules: list[dict]) -> list[tuple[str, int]]:
    """任何仍然存在的 start 标记 = 该条款尚未被抹（比 active 计数更严）。"""
    out = []
    for r in rules:
        if r.get("offset") is not None and r.get("len"):
            continue
        s = r["start"].encode("utf-8")
        n = buf.count(s)
        if n:
            out.append((r["id"], n))
    return out


def smoke_test(target: pathlib.Path, timeout: int = 30) -> tuple[bool, str]:
    """跑 `-stamp`：验证 PE 能装载、Go init（含 protobuf 描述符注册）不 panic。

    这条守卫是必需的不是可选的：2.34.0 上有一类「看起来像提示词、实际坐在序列化
    描述符区里」的字节，抹掉它会让 protobuf filedesc.unmarshalSeed 直接 panic
    （`slice bounds out of range`），而文件长度/PE 头完全正常。
    """
    import subprocess
    try:
        p = subprocess.run([str(target), "-stamp"], capture_output=True, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return False, f"无法执行: {exc}"
    out = p.stdout or b""
    ok = p.returncode == 0 and b"Built on" in out
    detail = (out + (p.stderr or b"")).decode("latin-1", "replace").strip()
    return ok, detail[:400]


def keyword_census(buf: bytes, grepset: dict) -> list[tuple[str, str, int]]:
    rows = []
    for rid, phrases in grepset.items():
        for ph in phrases:
            rows.append((rid, ph, buf.count(ph.encode("utf-8"))))
    return rows


def print_hits(hits, warns, size):
    print(f"{'rule id':34s} {'class':8s} {'offset':>11s} {'len':>6s}  state")
    for h in hits:
        print(f"{h['id']:34s} {h['class']:8s} {h['start']:11d} {h['end']-h['start']:6d}  "
              f"{'BLANKED' if h['blanked'] else 'ACTIVE'}")
    active = sum(1 for h in hits if not h["blanked"])
    print(f"\nhits={len(hits)} active={active} size={size}")
    for w in warns:
        print(f"[WARN] {w}")


# ---------- 主流程 ----------

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scan", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--census", action="store_true")
    ap.add_argument("--restore", default=None, metavar="BACKUP|sha8")
    ap.add_argument("--list-backups", action="store_true")
    ap.add_argument("--seed", default=None, metavar="PATH",
                    help="用 PATH 的字节覆盖 target（例如从 .bak 重置为原始件后再 apply），原子替换")
    ap.add_argument("--target", default=None)
    ap.add_argument("--rules", default=str(DEFAULT_RULES))
    ap.add_argument("--extra", default=None, help="可选补充规则表（默认 None；规则已合并进主表）")
    ap.add_argument("--grepset", default=str(DEFAULT_GEPSET))
    ap.add_argument("--class", dest="classes", default=None)
    ap.add_argument("--no-backup", action="store_true")
    ap.add_argument("--no-smoke", action="store_true",
                    help="写完不跑 `-stamp` 烟测（默认会跑，失败自动回滚）")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--quiet-warns", action="store_true")
    args = ap.parse_args()

    if args.list_backups:
        if not BACKUP_DIR.is_dir():
            print("(无备份目录)")
            return 0
        for f in sorted(BACKUP_DIR.iterdir()):
            print(f"{f.name}\t{f.stat().st_size}\t{time.strftime('%Y-%m-%d %H:%M', time.localtime(f.stat().st_mtime))}")
        return 0

    classes = None
    if args.classes:
        allowed = {"prompt", "vetting", "mandates"}
        classes = {c.strip() for c in args.classes.split(",") if c.strip()}
        bad = classes - allowed
        if bad or not classes:
            print(f"[FAIL] 非法 --class: {sorted(bad) or '空'}；允许 {sorted(allowed)}")
            return 2

    rules, cfg_target = load_rules(pathlib.Path(args.rules),
                                   pathlib.Path(args.extra) if args.extra else None, classes)
    target = expand(args.target or cfg_target)
    if not target.is_file():
        print(f"[FAIL] 目标不存在: {target}")
        return 2
    grepset = {}
    gp = pathlib.Path(args.grepset)
    if gp.is_file():
        grepset = json.loads(gp.read_text(encoding="utf-8"))

    if args.restore:
        if not BACKUP_DIR.is_dir():
            print("[FAIL] 无备份目录")
            return 2
        cands = [f for f in BACKUP_DIR.iterdir() if args.restore in f.name]
        if len(cands) != 1:
            print(f"[FAIL] --restore 需要唯一匹配，实际 {len(cands)} 个: {[c.name for c in cands]}")
            return 2
        src = cands[0]
        cur_sha = sha256_file(target)
        print(f"[INFO] 当前 {target.name} sha256={cur_sha}")
        print(f"[INFO] 备份 {src.name} sha256={sha256_file(src)}")
        safety = BACKUP_DIR / f"{target.name}.{cur_sha[:8]}.before-restore"
        if not safety.exists():
            shutil.copy2(target, safety)
            print(f"[OK] 已另存还原前状态 -> {safety.name}")
        data = src.read_bytes()
        if not pe_check(data):
            print("[FAIL] 备份不是有效 PE，拒绝还原")
            return 3
        atomic_write(target, data)
        print(f"[OK] 已还原 <- {src.name}  sha256={sha256_file(target)}")
        return 0

    if args.seed:
        seed = expand(args.seed)
        if not seed.is_file():
            print(f"[FAIL] seed 不存在: {seed}")
            return 2
        data = seed.read_bytes()
        if not pe_check(data):
            print("[FAIL] seed 不是有效 PE，拒绝写入")
            return 2
        if is_locked(target) and not args.force:
            print("[FAIL] 目标被占用，先退出客户端（或 --force）")
            return 4
        cur = sha256_file(target)
        safety = backup_target(target, cur[:8])
        print(f"[OK] 当前目标已备份 -> {safety} (sha256={cur})")
        atomic_write(target, data)
        print(f"[OK] 已用 seed 覆盖: {target.name} sha256={sha256_file(target)}")
        return 0

    buf = target.read_bytes()
    size = len(buf)
    if not pe_check(buf):
        print(f"[FAIL] 目标不是有效 PE（MZ/PE 校验失败），拒绝操作: {target}")
        return 2

    hits, warns = find_spans(buf, rules)
    active = [h for h in hits if not h["blanked"]]
    intervals = union_spans(active)

    if args.census:
        if not grepset:
            print(f"[WARN] 没有 grepset（{gp}），跳过关键词普查")
        print(f"[CENSUS] target={target} size={size} sha256={sha256_file(target)}")
        for rid, ph, n in keyword_census(buf, grepset):
            flag = "" if n == 0 else "  <-- 仍在"
            print(f"  {rid:34s} {ph!r:46s} {n}{flag}")
        return 0

    if args.scan or not (args.apply or args.verify):
        print(f"[SCAN] target={target} size={size} sha256={sha256_file(target)}")
        print(f"[SCAN] rules={len(rules)} hits={len(hits)} intervals(active)={len(intervals)} "
              f"bytes={sum(h['len'] for h in intervals)}")
        print_hits(hits, warns, size)
        if intervals:
            print("\n[UNION] 将抹除的并集区间:")
            for h in intervals:
                print(f"  {h['start']:11d}..{h['end']:11d} ({h['len']:6d} B)  {h['ids']}")
        return 0

    if args.verify:
        left_starts = starts_left(buf, rules)
        ok = not active and not left_starts
        print(f"[VERIFY] target={target} size={size} active={len(active)} "
              f"starts_left={len(left_starts)} rules={len(rules)} -> {'PASS' if ok else 'FAIL'}")
        print_hits(hits, warns, size)
        for rid, n in left_starts:
            print(f"  [FAIL] start 标记仍在: {rid} x{n}")
        if grepset:
            left = [(rid, ph, n) for rid, ph, n in keyword_census(buf, grepset) if n]
            print(f"\n[VERIFY] grepset 关键词仍在 {len(left)} 项:")
            for rid, ph, n in left:
                print(f"  {rid:34s} {ph!r} x{n}")
        return 0 if ok else 1

    # ---- apply ----
    if not intervals:
        print(f"[OK] 无待抹除区间（{len(rules)} 条规则，active=0）。")
        print_hits(hits, warns, size)
        return 0

    if is_locked(target) and not args.force:
        print(f"[FAIL] 目标被占用（Antigravity / language_server 正在运行）。先退出客户端，或加 --force")
        return 4

    before_sha = sha256_file(target)
    print(f"[INFO] target sha256={before_sha} size={size}")
    print(f"[INFO] 待抹除并集区间 {len(intervals)} 个 / {sum(h['len'] for h in intervals)} B")

    bak = None
    if not args.no_backup:
        bak = backup_target(target, before_sha[:8])
        print(f"[OK] 备份 -> {bak}  sha256={sha256_file(bak)}")

    patched = bytearray(buf)
    for h in intervals:
        patched[h["start"]:h["end"]] = b" " * h["len"]
    if len(patched) != size:
        print("[FAIL] 长度将变化，中止")
        return 3

    # 区间外零改动自检
    changed_outside = 0
    mask = bytearray(size)
    for h in intervals:
        mask[h["start"]:h["end"]] = b"\x01" * h["len"]
    for off in range(0, size, 1 << 22):
        seg = patched[off:off + (1 << 22)]
        orig_seg = buf[off:off + (1 << 22)]
        if seg == orig_seg:
            continue
        for k in range(len(seg)):
            if seg[k] != orig_seg[k] and not mask[off + k]:
                changed_outside += 1
    if changed_outside:
        print(f"[FAIL] 区间外有 {changed_outside} 字节差异，中止（不写盘）")
        return 3

    atomic_write(target, bytes(patched))
    after_sha = sha256_file(target)
    print(f"[OK] 已原子替换，size={size}（不变） new sha256={after_sha}")

    if not args.no_smoke:
        ok, detail = smoke_test(target)
        if not ok:
            print("[FAIL] 烟测失败（`-stamp` 未通过），准备自动回滚")
            print(f"       {detail}")
            if bak is None:
                print("[HALT] 本次没有备份（--no-backup），请手工从备份目录恢复")
                return 5
            atomic_write(target, bak.read_bytes())
            print(f"[OK] 已回滚 -> sha256={sha256_file(target)}")
            print("[FAIL] 该规则集把非提示词字节（protobuf 描述符/初始化数据）抹坏了；"
                  "把这些规则从表里删掉再试")
            return 5
        print("[OK] 烟测通过（-stamp exit=0）")

    nb = target.read_bytes()
    hits2, warns2 = find_spans(nb, rules)
    still = [h for h in hits2 if not h["blanked"]]
    left_starts = starts_left(nb, rules)
    left = [(rid, ph, n) for rid, ph, n in keyword_census(nb, grepset) if n] if grepset else []
    print(f"[VERIFY] active={len(still)} starts_left={len(left_starts)} grepset_left={len(left)}")
    for rid, n in left_starts:
        print(f"  [WARN] start 标记仍在: {rid} x{n}")
    for rid, ph, n in left:
        print(f"  [WARN] 关键词仍在: {rid} {ph!r} x{n}")

    rec = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "target": str(target), "size": size,
        "rules": len(rules), "interval_count": len(intervals),
        "blanked_bytes": sum(h["len"] for h in intervals),
        "sha_before": before_sha, "sha_after": after_sha,
        "backup": str(bak) if bak else None,
        "active_after": len(still), "starts_left": len(left_starts),
        "grepset_left": len(left),
        "rule_ids": sorted({i for h in intervals for i in h["ids"]}),
    }
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    with open(LEDGER, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"[LEDGER] {LEDGER}")
    print(f"[LEDGER] | {time.strftime('%Y-%m-%d')} | {size:,} B | {len(rules)} | "
          f"{len(intervals)} 区间 / {rec['blanked_bytes']} B | `{before_sha[:8]}…` | `{after_sha[:8]}…` | "
          f"active={len(still)} starts_left={len(left_starts)} grepset_left={len(left)} |")
    return 0 if not still and not left_starts and not left else 1


if __name__ == "__main__":
    sys.exit(main())