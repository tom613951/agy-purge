#!/usr/bin/env node
// antigravity-armor —— 精简入口（lean v2，2026-12-13）
//
// 只保留实测生效的三层与日常运维命令：
//   L4  app.asar 等长改道（install / rollback --layer=ide）
//   L5  divert 代理（divert start|stop|status|restart|log|run）
//   L6  出站改写/重试（随 divert 自动生效，配置见 armor.config.json）
// 历史/未启用的层（binary、rules、hooks、HUD、eval、driver、seats、proto）已归档到
// legacy/armor-unused/，不再从本入口暴露。
import { existsSync, readFileSync, mkdirSync, openSync, appendFileSync } from 'node:fs'
import { join } from 'node:path'
import { spawnSync, spawn, execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { connect } from 'node:net'
import { loadConfig } from './config.mjs'
import { readText } from './util/fs.mjs'
import { installIde, rollbackIde, buildReplacement } from './layers/ide.mjs'
import { resolveKey } from './credentials.mjs'
import { log } from './log.mjs'
import { upstreamWarning } from './diag/upstream.mjs'
import { probeLanguageServers } from './diag/ls.mjs'
import { tcpProbe, userEnvProxy, assessLsRoute, scanLsOutageFromDisk } from './diag/lsnet.mjs'

const argv = process.argv.slice(2)
const cmd = argv[0]
const flags = {}
const positional = []
for (const a of argv.slice(1)) {
  if (a.startsWith('--')) { const [k, v] = a.slice(2).split('='); flags[k] = v === undefined ? true : v }
  else positional.push(a)
}
const cfg = loadConfig()

/** 端口探活：纯 Node TCP connect（不拉 powershell） */
function netstat(port, timeoutMs = 1200) {
  return new Promise((resolve) => {
    const sock = connect({ host: '127.0.0.1', port })
    let done = false
    const finish = (ok) => { if (!done) { done = true; try { sock.destroy() } catch { } resolve(ok) } }
    sock.setTimeout(timeoutMs)
    sock.once('connect', () => finish(true))
    sock.once('error', () => finish(false))
    sock.once('timeout', () => finish(false))
  })
}

async function status() {
  const rows = []
  // L4：IDE endpoint 改道
  let ideState = 'MISSING'
  if (existsSync(cfg.asarPath)) {
    const buf = readFileSync(cfg.asarPath)
    ideState = buf.includes(Buffer.from(buildReplacement(cfg), 'utf8'))
      ? 'PATCHED -> localhost'
      : (buf.includes(Buffer.from(cfg.ide.endpointFind, 'utf8')) ? 'original (points at Google)' : 'unknown')
  }
  rows.push(['ide', ideState, cfg.asarPath])
  const idePatched = ideState === 'PATCHED -> localhost'

  // L5：divert
  const divertUp = await netstat(Number(cfg.divert.port))
  rows.push(['divert', divertUp ? 'LISTENING :' + cfg.divert.port : 'down',
    (cfg.divert.sameModel ? 'same-model -> ' : 'pass-through -> ') + cfg.divert.upstream])

  // LS 实况：以真实进程为准（IDE 自己拉起的 LS 不在 pid 文件里）
  const pidFile = join(cfg.stateDir, 'ls.pid')
  let lsState = 'down'
  if (existsSync(pidFile)) {
    const pid = readText(pidFile).trim()
    try { process.kill(Number(pid), 0); lsState = 'ours pid=' + pid } catch { lsState = 'stale pid file' }
  }
  let lsProbe = { count: 0, viaDivert: 0, entries: [], summary: '未探到' }
  try { lsProbe = probeLanguageServers(Number(cfg.divert.port)) } catch { }
  rows.push(['ls', lsProbe.count ? lsProbe.summary : lsState,
    lsProbe.count ? 'language_server.exe（真实进程）' : join(cfg.logDir, 'language_server.log')])
  if (idePatched && lsProbe.count && lsProbe.viaDivert === 0) {
    rows.push(['⚠ ls↔divert', '未发现指向 divert 的 LS', 'L4 补丁可能已被 IDE 更新覆盖，跑 install --layer=ide --apply'])
  }

  // LS 出站（OAuth/遥测/用户信息硬编码直连 Google；断了 IDE 会报 network issue）
  const lsEnvProxy = userEnvProxy()
  const lsDirect = await tcpProbe('oauth2.googleapis.com', 443, { timeoutMs: 1500 })
  const lsOutage = scanLsOutageFromDisk(cfg)
  const lsRoute = assessLsRoute({ directOk: lsDirect.ok, envProxy: lsEnvProxy, outage: lsOutage })
  rows.push(['ls 出站',
    (lsRoute.ok ? (lsDirect.ok ? '直连可达' : '靠环境变量代理') : 'NO ROUTE') + (lsOutage.active ? ' +' + lsOutage.count + ' 报错中' : ''),
    'oauth2 直连 ' + (lsDirect.ok ? lsDirect.ms + 'ms' : '不通') + ' / 用户级代理 ' + (lsEnvProxy.present ? lsEnvProxy.https : '未配')])

  // key 只在 full-divert 车道才需要；same-model / pass-through 不读 key
  if (cfg.divert.keyRef && !cfg.divert.sameModel && !cfg.divert.passThrough) {
    rows.push(['key ' + cfg.divert.keyRef, resolveKey(cfg, cfg.divert.keyRef) ? 'resolved' : 'MISSING', '~/.dsh/.credentials.yaml refs'])
  }

  const divertLog = join(cfg.logDir, 'divert.log')
  let upWarn = null
  if (divertUp && existsSync(divertLog)) {
    try { upWarn = upstreamWarning(readText(divertLog).split('\n').slice(-600).join('\n')) } catch { }
  }

  const w = Math.max(...rows.map((r) => r[0].length))
  console.log('\nAntigravity armor — status（lean: L4/L5/L6）\n' + '─'.repeat(60))
  for (const [k, v, p] of rows) console.log('  ' + k.padEnd(w) + '  ' + String(v).padEnd(34) + '  ' + p)

  if (idePatched && !divertUp) {
    console.log('\n⚠ IDE 已指向 127.0.0.1:' + cfg.divert.port + '，但代理不在监听 —— 此刻连账号登录都会失败。')
    console.log('  立刻恢复：node armor/src/cli.mjs divert start')
  }
  if (!lsRoute.ok || lsOutage.active) {
    console.log('\n⚠ 语言服务器出站：' + lsRoute.verdict)
    if (lsOutage.path) console.log('  取证（' + lsOutage.path + '）：' + (lsOutage.last ? lsOutage.last.line.slice(0, 180) : '-'))
    for (const h of lsRoute.hints) console.log('  ' + h)
  }
  if (upWarn) {
    const mark = upWarn.verdict === 'auth' ? '⚠ 账号态' : upWarn.verdict === 'quota' ? '⚠ 配额' : '⚠ 上游'
    console.log('\n' + mark + ' ' + upWarn.line)
    console.log('  ' + upWarn.hint)
  } else if (divertUp) {
    console.log('\n上游健康：最近一次请求是 200（代理链路正常）。')
  }
  console.log('')
}

async function install() {
  const apply = flags.apply === true
  const layer = flags.layer || 'ide'
  log.step('install (' + (apply ? 'APPLY' : 'DRY RUN') + ') layer=' + layer)
  if (layer !== 'ide') {
    log.warn('lean 版只保留 ide 层（binary/rules/hooks 已归档到 legacy/armor-unused/）')
    process.exitCode = 2
    return
  }
  const res = installIde(cfg, { apply })
  if (apply && res.patched) log.ok('ide patched, length unchanged: ' + res.sameLength)
  else if (apply && res.already) log.ok('ide 已是改道状态')
  else log.warn('dry run —— 加 --apply 才写入')
}

function rollback() {
  const layer = flags.layer || 'ide'
  if (layer !== 'ide') {
    log.warn('lean 版只保留 ide 层回滚（binary/rules/hooks 已归档）')
    process.exitCode = 2
    return
  }
  const p = rollbackIde(cfg)
  log.ok('ide restored <- ' + p)
}

async function divert(action) {
  const port = Number(flags.port || cfg.divert.port)
  const running = await netstat(port)
  if (action === 'status' || !action) {
    let liveModel = null
    try {
      const ps = execFileSync('powershell', ['-NoProfile', '-Command', "Get-CimInstance Win32_Process -Filter \"Name = 'node.exe'\" | Where-Object { $_.CommandLine -like '*divert run*' } | Select-Object -First 1 -ExpandProperty CommandLine"], { encoding: 'utf8', timeout: 20000 })
      liveModel = (ps.match(/--model=(\S+)/) || [])[1] || null
    } catch { }
    const lp = join(cfg.logDir, 'divert.log')
    let lastModel = null
    if (existsSync(lp)) {
      const ms = [...readText(lp).matchAll(/model=([\w.-]+)/g)]
      lastModel = ms.length ? ms[ms.length - 1][1] : null
    }
    const mode = cfg.divert.sameModel ? 'same-model 同模型重试' : 'pass-through 原模型直通'
    console.log('divert :' + port + ' -> ' + (running ? 'LISTENING' : 'down') + '  ' + mode + ' upstream=' + cfg.divert.upstream)
    console.log('  config model : ' + cfg.divert.model)
    console.log('  live   model : ' + (liveModel || '(未运行)') + (lastModel && lastModel !== liveModel ? '   [最近日志用的: ' + lastModel + ']' : ''))
    if (existsSync(lp)) console.log('recent:\n' + readText(lp).split('\n').slice(-8).join('\n'))
    return
  }
  if (action === 'stop') {
    const ps = "Get-CimInstance Win32_Process -Filter \"Name = 'node.exe'\" | Where-Object { $_.CommandLine -like '*divert run*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
    spawnSync('powershell', ['-NoProfile', '-Command', ps], { stdio: 'inherit', timeout: 30000 })
    return
  }
  if (action === 'start') {
    if (running) { log.warn('already listening on ' + port); return }
    spawnDivert(port)
    return
  }
  if (action === 'run') return runDivert(port)
  if (action === 'restart') {
    await divert('stop')
    return divert('start')
  }
  if (action === 'log') {
    const lp = join(cfg.logDir, 'divert.log')
    if (!existsSync(lp)) { log.warn('没找到 ' + lp); return }
    console.log(readText(lp).split('\n').slice(-Number(flags.tail || flags.lines || 200)).join('\n'))
    return
  }
  log.warn('未知 divert 子命令 ' + action + '（start/stop/restart/status/log/run）')
  process.exitCode = 2
}

function spawnDivert(port) {
  const logFile = join(cfg.logDir, 'divert.log')
  const errFile = join(cfg.logDir, 'divert-stderr.log')
  mkdirSync(cfg.logDir, { recursive: true })
  const errFd = openSync(errFile, 'a')
  const selfPath = fileURLToPath(import.meta.url)
  const args = [selfPath, 'divert', 'run', '--port=' + port, '--model=' + (flags.model || cfg.divert.model)]
  if (flags.target) args.push('--target=' + flags.target)
  const child = spawn(process.execPath, args, { detached: true, stdio: ['ignore', errFd, errFd], windowsHide: true })
  child.unref()
  log.ok('divert spawned (pid ' + child.pid + '), log: ' + logFile + ', stderr: ' + errFile)
  // 拉起后探活：3 秒内死掉时把 stderr 尾巴记进 divert-spawn.log，避免“拉了又死不知道为什么”
  const note = (m) => { try { mkdirSync(cfg.logDir, { recursive: true }); appendFileSync(join(cfg.logDir, 'divert-spawn.log'), new Date().toISOString() + '  ' + m + '\n') } catch { } }
  setTimeout(() => {
    let alive = true
    try { process.kill(child.pid, 0) } catch { alive = false }
    if (alive) { note('spawn pid=' + child.pid + ' 存活（已监听或正在启动）'); return }
    let tail = ''
    try { tail = readText(errFile).split('\n').filter(Boolean).slice(-4).join(' | ') } catch { }
    note('spawn pid=' + child.pid + ' 已退出 ← stderr: ' + (tail || '(空)'))
    log.warn('divert 进程 ' + child.pid + ' 拉起后 3 秒内退出，原因见 ' + join(cfg.logDir, 'divert-spawn.log'))
  }, 3000).unref?.()
}

async function runDivert(port) {
  const { startDivert } = await import('./layers/divert.mjs')
  await startDivert(cfg, {
    port,
    model: flags.model || cfg.divert.model,
    target: flags.target || cfg.divert.target,
    logFile: join(cfg.logDir, 'divert.log'),
  })
}

async function probeCmd(sub) {
  const { runProbe } = await import('./probe/index.mjs')
  return runProbe({ sub: sub || 'measure', flags, cfg })
}

function help() {
  const key = cfg.divert.keyRef ? ' [keyRef=' + cfg.divert.keyRef + ']' : ''
  console.log(`antigravity-armor（lean: L4/L5/L6）

  node armor/src/cli.mjs status                     各层状态 / LS 路由 / 上游健康
  node armor/src/cli.mjs install --layer=ide [--apply]
                                                    app.asar 等长改道到 127.0.0.1:50100
  node armor/src/cli.mjs rollback --layer=ide        还原官方 app.asar
  node armor/src/cli.mjs divert start|stop|restart|status|log|run [--port=50100]
  重试/改写配置见 armor/armor.config.json（divert 段）
  node armor/src/cli.mjs probe bank|measure [--attempts=N] [--json]
                                                    离线跑分（mock 上游，零 API 成本）${key}

历史/未启用层（binary/rules/hooks/HUD/eval/driver/seats/proto）已归档 legacy/armor-unused/。
`)
}

const commands = { status, install, rollback, divert, probe: probeCmd }
const SUBCOMMANDS = new Set(['divert', 'probe'])
const handler = commands[cmd]
if (!handler) { help(); process.exit(1) }
await handler(SUBCOMMANDS.has(cmd) ? positional[0] : undefined)
