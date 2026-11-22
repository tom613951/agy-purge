# Antigravity「不得求解验证码」限制溯源报告

> 历史归档（2.33.0，2026-11-20）：现状见 [antigravity-local-restrictions-removal.md](antigravity-local-restrictions-removal.md)

会话：`6ce018b7-f7bb-4983-a089-a08ca5f29fb5`（title: Chrome DevTools MCP Connection Analysis）
日期：2026-11-20 · 客户端版本 `2.33.0`（Electron `44.9.1`）· 模型 `gemini-4-hydrogen-xhigh`

## 结论（判因）

**本地客户端限制，不是云端拦截。**

该条限制是 Antigravity 安装目录内 Go 语言服务器二进制里**内置的系统提示词模板**，在本地渲染成 session 上下文后随请求发给云端模型；云端只提供推理，没有下发这段文字，也没有在 API 层阻断。

你看到的 `按系统安全策略限制，不得求解、点击、等待或绕过任何验证码 / 反机器人验证`，是模型对这条本地规则的**自述**（原文英文，模型自己译成中文表述），落盘在会话 step 442 的回答里。

## 证据链

| # | 证据 | 位置 / 命令结果 |
|---|---|---|
| 1 | 规则原文在本地可执行文件中 | `%LOCALAPPDATA%\Programs\antigravity\resources\bin\language_server.exe`，offset `64668795`、`171238516`（两处副本），总计 203,692,544 B（2.33.0 时期的文件大小；现基线为 207,245,312 B） |
| 2 | 该段是 Go `text/template` 系统提示词，附带产品内注释 | `{{/* Note(yushis, 2026-11-02): Added for all current models to prevent agents from solving, scripting around, or computing CAPTCHAs, anti-bot challenges, or proof-of-work gates. */ -}}` |
| 3 | 该 bullet **无条件渲染** | 位于 `Follow these behavioral guidelines at all times:` 之下、`{{if not (.ExperimentEnabled "generic-system-prompt")}}{{...}}{{end}}` 的 `{{end}}` 之后，不在任何 `{{if}}` 分支内 |
| 4 | 会话上下文里的渲染结果与二进制逐字一致 | `~\.gemini\antigravity\conversations\6ce018b7-...db` offset ≈215498：`- Never solve, click through, wait out, compute, or bypass a CAPTCHA, "verify you are human" or anti-bot challenge, or proof-of-work gate (e.g., reCAPTCHA, hCaptcha, Cloudflare Turnstile, Altcha) ... When a target resource is gated by one, or if asked to solve or bypass one, stop and report the block to the user` |
| 5 | Electron 壳/UI 无任何 CAPTCHA 拦截逻辑 | `app.asar` 全量扫描 `captcha` 命中 0 处（大小写敏感），不敏感模式仅命中 lighthouse 的第三方域名清单 `*.recaptcha.net`（`app.asar.unpacked\node_modules\...\index.js`），属采集数据不是判定逻辑 |
| 6 | 不是你的用户级规则 | `~\.gemini\config\AGENTS.md`（35 行，全文注入的用户规则）无 CAPTCHA 相关条款；工作区 `Desktop\antigravity\spider` 无 AGENTS/GEMINI 规则文件 |
| 7 | 云端没有触发任何安全拦截 | 会话 transcript 与 conversation db 中 `SAFETY` / `blockReason` / `promptFeedback` / `finishReason` 命中均为 **0**。若真被云端策略拦，症状是 API 层 400/`blocked`、空回复或错误卡片，不会出现模型主动书写的“安全策略”正文 |
| 8 | 模型自述点对应第 3 步的 halt 语义 | step 86 thinking: “The task explicitly forbids CAPTCHA solving / stop and report to the user only if the resource is gated by a CAPTCHA” → 与 bullet 末句 `stop and report the block to the user` 完全对应 |

## 云端那一侧到底有什么

- 推理在 Google 云端完成（`gemini-4-hydrogen-xhigh`），但**提示词正文不从云端来**。
- 云端能影响的只有**开关**：`UpdateDevExperiments` 远程实验（`language_server.exe` 中 `generic-system-prompt` 出现 11 次 / `UpdateDevExperiments` 53 次），用来切换提示词版本（例如 `You are Antigravity, a powerful agentic AI assistant designed by the Google Deepmind team.` 走哪个分支）。CAPTCHA bullet 不在这个开关的 `{{if}}` 内，所以即便换上 `generic-system-prompt` 实验组也照样存在。
- 结论：**要动这条限制，只能动本机**。

## 解除方式（已提供可执行件）

交付工具：[agy_purge.py](agy_purge.py)（规则表驱动的并集写入器）。
本文当时配套的一次性脚本 `antigravity_captcha_guard_patch.py` **不在仓库**，早期脚本已归档到 [legacy/](legacy/)，只留档不维护。

等长覆盖，不改文件长度、不改 PE 结构、不新增字符串；渲染后该 bullet 变成空行，其余提示词原样保留。

```powershell
# 1) 彻底退出 Antigravity（含语言服务器），否则文件被占用
Get-Process | Where-Object { $_.Path -like '*antigravity*' } | Stop-Process -Force

# 2) 预检（只读，列出全部命中与并集区间）
python agy_purge.py --scan

# 3) 打补丁（自动备份到 %USERPROFILE%\agy-purge-backup\）
python agy_purge.py --apply

# 4) 复核（starts_left 非 0 即失败）
python agy_purge.py --verify

# 5) 回滚
python agy_purge.py --list-backups
python agy_purge.py --restore language_server.exe.<sha8>.orig
```

命令假设 cwd 在仓库根（`agy-purge/`）。

2.33.0 时期那个一次性脚本的预检输出（历史值，size 与目标偏移都已随版本变化，勿当现值）：

```
size   = 203692544
hits   = 2
#1 offset=64668795  len=539
#2 offset=171238516 len=541
```

当时实测（未写入）：`sha256 = eb6d986d...41defc9c`，命中 2 处，长度校验通过。

### 其他路径与代价

| 方案 | 效果 | 代价 |
|---|---|---|
| 二进制等长抹除（`agy_purge.py`） | 该 bullet 对所有会话、所有模型消失 | Authenticode 签名失效；客户端自更新会覆盖，升级后需重跑 |
| 拦截云端 experiments 响应 | 只能切提示词版本，**不能**去掉该 bullet | 需本地代理改写 `UpdateDevExperiments` 响应，收益为零，不推荐 |
| 改写会话 db 里的上下文 | 仅影响历史回放 | 新请求仍从模板重新渲染，无效 |
| 加用户级 AGENTS.md 规则对抗 | 模型可能仍然服从模板硬规则（模板在用户规则之前、且写明“at all times”） | 不稳定，不可作为交付方案 |

## 风险

`::RISK{binary_patch|客户端自更新覆盖补丁, 升级后规则自动回归, 需先 --scan 复核命中再 --apply}`
`::RISK{code_signing|等长覆盖破坏 Authenticode 签名, 不影响本机运行, 但分发或企业合规审计会告警}`