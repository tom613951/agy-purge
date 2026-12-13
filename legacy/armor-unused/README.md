# armor 未启用层归档（lean v2，2026-12-13）

`armor/` 当前只启用实测有效的三层：

- **L4** `app.asar` 等长改道 → `127.0.0.1:50100`
- **L5** divert 代理（same-model 同模型重试）
- **L6** 出站改写 / 重试（配置在 `armor/armor.config.json`）

下面这些上游模块/资产**当前不参与运行**，为了仓库简洁从这里移出，需要时可原样拷贝回 `armor/src/` 或 `armor/assets/`（CLI 已不再引用它们）：

| 归档路径 | 原位置 | 作用 | 为什么不用 |
|---|---|---|---|
| `src/layers/binary.mjs` | `armor/src/layers/` | L1 二进制补丁表 | 上游表只针对 2.34.0；二进制层由仓库根 `agy_purge.py` 负责 |
| `src/layers/hooks.mjs` | `armor/src/layers/` | L3 生命周期钩子部署 | 会在大量 workspace 写 `AGENTS.md`/`hooks.json`，未启用 |
| `src/layers/rulescan.mjs` | `armor/src/layers/` | 注入位词包审计/摘除 | 依赖 L2/L3，未启用 |
| `src/purge/reapply.mjs` / `uninstall.mjs` / `override.mjs` / `state.mjs` | `armor/src/purge/` | `ensure` 自愈、全量卸载、提示词覆盖位 | 对应 CLI 命令已移除；`hostbackups.mjs` 仍保留（IDE 备份需要） |
| `src/hud/` + `assets/armor-hud-inject.js` | `armor/src/hud/`、`armor/assets/` | HUD 内嵌 UI / 控制面 | 未启用 |
| `src/eval/` | `armor/src/eval/` | 评测/夹具 | 未启用 |
| `src/driver/` | `armor/src/driver/` | 直接驱动 LS 的旧实验通道 | 未启用 |
| `src/seats/` | `armor/src/seats/` | 席位词包部署 | L2 相关，未启用 |
| `src/proto/` | `armor/src/proto/` | 协议转换实验 | 未启用 |
| `src/diag/net.mjs` / `clash.mjs` / `token.mjs` / `tokeninfo.mjs` | `armor/src/diag/` | `netcheck`/`token` 诊断 | 对应命令已移除；`ls.mjs` / `lsnet.mjs` / `upstream.mjs` 仍保留 |
| `assets/hooks/*.cjs` | `armor/assets/hooks/` | 钩子脚本 | L3 未启用 |
| `UPSTREAM-CHANGELOG.md` | `armor/` | 上游完整变更史（111 KB） | 留档即可，不参与运行 |

保留的 runtime 模块（`armor/src/`）：`cli.mjs`、`config.mjs`、`credentials.mjs`、`log.mjs`、`version.mjs`、`layers/{divert,gemini-retry,refusal,soften,seat,observer,scorer3,controller,ide,rules,journal}.mjs`、`diag/{ls,lsnet,upstream}.mjs`、`probe/`、`purge/hostbackups.mjs`、`util/`。

恢复方式（示例）：

```powershell
Copy-Item legacy/armor-unused/src/diag/net.mjs armor/src/diag/
# 然后把 legacy 里的 cli 命令块按 git 历史（commit 68e8f70^）加回 armor/src/cli.mjs
```
