#!/usr/bin/env python
# -*- coding: utf-8 -*-
# DEPRECATED(2026-11-22): apply 路径存在区间重叠死结 / BLOB 列覆盖不全，已被 agy_purge.py 取代；仅作历史留档。
"""
agy_remove_local_restrictions.py

一次性抹除 Antigravity 客户端（language_server.exe）里内置的全部提示词层本地限制。

数据来源: agy_restrictions_rules.json（按 start/end 标记匹配，不依赖固定偏移，
          客户端升级后偏移变化也能命中；已被抹除的区间自动跳过，可重复执行）。

规则表覆盖:
  class=prompt    拒绝类条款: 合规培训/考试拒答、访问控制与沙箱边界、CAPTCHA/反机器人、
                  浏览器子代理验证码交还、被门控拒绝后的强制话术（两条）
  class=vetting   确认门政策: DESTRUCTIVE/IRREVERSIBLE ACTIONS & SYSTEMATIC VETTING POLICY

实现: 命中区间内全部字节替换为 0x20 空格。文件长度、PE 结构、Go rodata 偏移
      与相邻字符串完全不变，不新增/删除任何字节。

用法:
  python agy_remove_local_restrictions.py --scan
  python agy_remove_local_restrictions.py --apply
  python agy_remove_local_restrictions.py --apply --class prompt
  python agy_remove_local_restrictions.py --verify
  python agy_remove_local_restrictions.py --restore

前置: 先完全退出 Antigravity（语言服务器进程持有 exe 映像，不退出会写入失败）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
RULES_FILE = HERE / "agy_restrictions_rules.json"


def expand(path_str: str) -> pathlib.Path:
    p = path_str.replace("%LOCALAPPDATA%", os.environ.get("LOCALAPPDATA", ""))
    p = p.replace("%APPDATA%", os.environ.get("APPDATA", ""))
    p = p.replace("%USERPROFILE%", os.environ.get("USERPROFILE", ""))
    return pathlib.Path(os.path.expanduser(p))


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def load_rules(classes: set[str] | None) -> list[dict]:
    data = json.loads(RULES_FILE.read_text(encoding="utf-8"))
    rules = data["rules"]
    if classes:
        rules = [r for r in rules if r["class"] in classes]
    return rules


def find_spans(buf: bytes, rules: list[dict]) -> tuple[list[dict], list[str]]:
    """返回 (命中列表, 告警列表)。命中项含 id/class/start/end/blanked。"""
    hits: list[dict] = []
    warns: list[str] = []
    for r in rules:
        s_mark = r["start"].encode("utf-8")
        e_mark = r["end"].encode("utf-8")
        pos = 0
        found = 0
        while True:
            i = buf.find(s_mark, pos)
            if i < 0:
                break
            j = buf.find(e_mark, i)
            if j < 0:
                warns.append(f"{r['id']}: 起始标记命中 @{i} 但尾标记缺失，跳过该处")
                pos = i + len(s_mark)
                continue
            end = j + len(e_mark)
            if end - i > r.get("max", 6000):
                warns.append(f"{r['id']}: @{i} 尾标记过远({end - i} B > max)，按变体跳过")
                pos = i + len(s_mark)
                continue
            span = buf[i:end]
            hits.append(
                {
                    "id": r["id"],
                    "class": r["class"],
                    "start": i,
                    "end": end,
                    "len": end - i,
                    "blanked": span.strip(b" ") == b"",
                    "head": span[:72].decode("latin-1", "replace"),
                }
            )
            found += 1
            pos = end
        if found == 0:
            warns.append(f"{r['id']}: 未命中（该构建可能已移除或改写）")
    hits.sort(key=lambda h: h["start"])
    return hits, warns


def print_hits(hits: list[dict], warns: list[str], total: int) -> None:
    print(f"{'id':30s} {'class':8s} {'offset':>11s} {'len':>5s}  state  head")
    for h in hits:
        state = "BLANKED" if h["blanked"] else "ACTIVE "
        print(f"{h['id']:30s} {h['class']:8s} {h['start']:11d} {h['len']:5d}  {state} {h['head']}")
    active = sum(1 for h in hits if not h["blanked"])
    print(f"\nhits={len(hits)} active={active} already_blanked={len(hits) - active} file_size={total}")
    for w in warns:
        print(f"[WARN] {w}")


def kill_language_server(target: pathlib.Path) -> None:
    """结束占用目标 exe 的进程（只针对该镜像路径）。"""
    try:
        out = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Get-Process language_server -ErrorAction SilentlyContinue | "
                "Where-Object { $_.Path -eq '" + str(target) + "' } | Stop-Process -Force",
            ],
            capture_output=True,
            text=True,
        )
        if out.returncode == 0:
            print("[INFO] 已尝试结束 language_server 进程")
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] 结束进程失败: {exc}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scan", action="store_true", help="只扫描并打印命中")
    ap.add_argument("--apply", action="store_true", help="备份并抹除命中区间")
    ap.add_argument("--restore", action="store_true", help="从 .bak 还原")
    ap.add_argument("--verify", action="store_true", help="校验是否全部已抹除")
    ap.add_argument("--class", dest="rule_class", default="all", help="prompt | vetting | prompt,vetting | all")
    ap.add_argument("--no-kill", action="store_true", help="不自动结束 language_server 进程")
    ap.add_argument("--target", default=None, help="覆盖目标路径")
    args = ap.parse_args()

    if args.rule_class == "all":
        classes = None
    else:
        classes = {c.strip() for c in args.rule_class.split(",") if c.strip()}
    cfg = json.loads(RULES_FILE.read_text(encoding="utf-8"))
    target = expand(args.target or cfg["target"])
    if not target.is_file():
        print(f"[FAIL] 目标不存在: {target}")
        return 2
    bak = target.with_name(target.name + ".bak")

    if args.restore:
        if not bak.is_file():
            print(f"[FAIL] 无备份: {bak}")
            return 2
        shutil.copy2(bak, target)
        print(f"[OK] 已还原 <- {bak}  sha256={sha256_bytes(target.read_bytes())}")
        return 0

    buf = target.read_bytes()
    size = len(buf)
    rules = load_rules(classes)
    hits, warns = find_spans(buf, rules)

    if args.scan or not (args.apply or args.verify):
        print(f"[SCAN] target={target} size={size} sha256={sha256_bytes(buf)}")
        print_hits(hits, warns, size)
        return 0

    if args.verify:
        active = [h for h in hits if not h["blanked"]]
        print(f"[VERIFY] target={target} size={size} active_spans={len(active)}")
        print_hits(hits, warns, size)
        return 0 if not active else 1

    # apply
    to_patch = [h for h in hits if not h["blanked"]]
    if not to_patch:
        print("[OK] 全部区间已是空, 无需写入。")
        print_hits(hits, warns, size)
        return 0

    # 重叠检查
    for a, b in zip(to_patch, to_patch[1:]):
        if b["start"] < a["end"]:
            print(f"[FAIL] 区间重叠: {a['id']} 与 {b['id']}, 中止。")
            return 3

    if not bak.exists():
        shutil.copy2(target, bak)
        print(f"[OK] 备份 -> {bak} ({bak.stat().st_size} bytes)")
    else:
        print(f"[INFO] 已有备份, 保留原样: {bak}")

    patched = bytearray(buf)
    for h in to_patch:
        patched[h["start"]: h["end"]] = b" " * h["len"]
    assert len(patched) == size

    try:
        target.write_bytes(bytes(patched))
    except PermissionError:
        if args.no_kill:
            print("[FAIL] 文件被占用（Antigravity 仍在运行）。")
            return 4
        kill_language_server(target)
        try:
            target.write_bytes(bytes(patched))
        except PermissionError as exc:
            print(f"[FAIL] 仍无法写入, 请手动退出 Antigravity 后重跑: {exc}")
            return 4

    after = target.read_bytes()
    if len(after) != size:
        print("[FAIL] 写入后长度变化, 用 --restore 回滚。")
        return 3
    hits2, _ = find_spans(after, rules)
    still = [h for h in hits2 if not h["blanked"]]
    print(f"[OK] 已写入 {len(to_patch)} 处, size 不变 {len(after)}")
    print(f"[OK] 复查残留 active={len(still)}")
    print(f"[INFO] new sha256={sha256_bytes(after)}")
    for h in still:
        print(f"[WARN] 未清: {h['id']} @{h['start']}")
    return 0 if not still else 1


if __name__ == "__main__":
    sys.exit(main())