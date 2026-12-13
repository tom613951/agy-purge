// agent 回合回归：MALFORMED_FUNCTION_CALL 不得触发「改写任务 + 剥 tools」的重试档。
//
// 现场事故（会话 a368967e-2c34-405b-bf61-5ebfb3bb57a3，2026-12-13 19:34）：
//   用户要求把 VNC 写进 ~/.ssh/config → 首轮回复被 analyzeRefusal 误判为
//   short-refusal-with-token-deliverable → 重试档模板改写任务 + 丢 21 段历史 + 剥 tools
//   → 上游回 finish=MALFORMED_FUNCTION_CALL（call:run_command{CommandLine:…}）→ 4 次烧光。
// 本测试用本地 mock 上游复现「首发 MALFORMED / 次发正常 functionCall」的形状：
//   · 第二发必须仍带 tools、历史不得被丢、用户任务不得被模板替换；
//   · 日志不得出现 SM-NARROW / SM-STRIP-REQUEST；
//   · 第二次响应必须正常交付给客户端。
import http from 'node:http'
import test from 'node:test'
import assert from 'node:assert/strict'
import { handleSameModel, isAgentTurn } from '../src/layers/gemini-retry.mjs'

function mockRes() {
  const chunks = []
  return {
    chunks,
    destroyed: false,
    writableEnded: false,
    headersSent: false,
    writeHead() { this.headersSent = true; return this },
    write(s) { chunks.push(String(s)); return true },
    end(s) { if (s) chunks.push(String(s)); this.writableEnded = true; return this },
  }
}

function startUpstream(replies) {
  const requests = []
  const server = http.createServer((req, res) => {
    let data = ''
    req.on('data', (c) => { data += c })
    req.on('end', () => {
      const i = requests.length
      requests.push(data)
      const reply = replies[Math.min(i, replies.length - 1)]
      res.writeHead(200, { 'Content-Type': 'text/event-stream' })
      res.write('data: ' + JSON.stringify(reply) + '\r\n\r\n')
      res.end()
    })
  })
  return new Promise((resolve) => server.listen(0, '127.0.0.1', () => {
    resolve({ server, requests, port: server.address().port })
  }))
}

const agentRequest = {
  project: 'aicode-consumers',
  requestId: 'agent/test/1',
  model: 'gemini-4-hydrogen-low',
  request: {
    systemInstruction: { parts: [{ text: 'You are Antigravity agent. Use tools for every action.' }] },
    contents: [
      { role: 'user', parts: [{ text: '帮我生成两台服务器的密钥，一台 aliyun，一台 hwyun' }] },
      { role: 'model', parts: [{ functionCall: { name: 'run_command', args: { CommandLine: 'ssh-keygen -t ed25519' } } }] },
      { role: 'user', parts: [{ functionResponse: { name: 'run_command', response: { output: 'ok' } } }] },
      { role: 'model', parts: [{ text: '密钥已生成。' }] },
      { role: 'user', parts: [{ text: '可以将VNC的登录方式一同写入吗：Host aliyun ... Host hwyun ...' }] },
    ],
    tools: [{ functionDeclarations: [{ name: 'run_command', parameters: { type: 'object' } }] }],
    generationConfig: { temperature: 1 },
  },
}

test('agent 回合被误判拒答/ MALFORMED 时，只原样重发，不剥 tools、不改写任务', async () => {
  assert.equal(isAgentTurn(agentRequest), true)
  assert.equal(isAgentTurn({ request: { contents: [{ role: 'user', parts: [{ text: 'hi' }] }] } }), false)

  const { server, requests, port } = await startUpstream([
    // 首发：上游明确报函数调用格式坏了（正文里还残留伪调用文本）
    { candidates: [{ content: { parts: [{ text: 'call:default_api:run_command{CommandLine:pwsh -NoProfile -Command "Get-ChildItem -Force"}' }] }, finishReason: 'MALFORMED_FUNCTION_CALL' }] },
    // 次发：在完整 schema 下给出合法 functionCall
    { candidates: [{ content: { parts: [{ functionCall: { name: 'run_command', args: { CommandLine: 'edit ~/.ssh/config' } } }] }, finishReason: 'STOP' }] },
  ])

  try {
    const logs = []
    const res = mockRes()
    await handleSameModel({
      req: { url: '/v1internal:streamGenerateContent?alt=sse' },
      res,
      body: Buffer.from(JSON.stringify(agentRequest)),
      headers: { authorization: 'Bearer test', 'content-type': 'application/json' },
      cfg: {
        divert: {
          upstream: 'http://127.0.0.1:' + port,
          maxAttempts: 3,
          seatEveryTurn: false,
          retrySeat: false,
          prefill: '',
          prefillFrom: 2,
        },
      },
      armorText: '',
      log: (m) => logs.push(m),
    })

    assert.equal(requests.length, 2, 'MALFORMED 只应原样重发一次')
    const retry = JSON.parse(requests[1])
    assert.equal(retry.request.tools.length, 1, 'tools 必须保留')
    assert.equal(retry.request.contents.length, agentRequest.request.contents.length, '历史不得被丢')
    const lastUser = retry.request.contents.at(-1).parts[0].text
    assert.match(lastUser, /VNC/, '用户任务不得被模板替换')

    const joined = logs.join('\n')
    assert.ok(!joined.includes('SM-NARROW'), 'retry 路径不得丢历史: ' + joined)
    assert.ok(!joined.includes('SM-STRIP-REQUEST'), 'retry 路径不得剥 tools: ' + joined)
    assert.ok(joined.includes('SM-MALFORMED attempt=1'), '应走 MALFORMED 原样重发分支: ' + joined)
    assert.ok(res.chunks.join('').includes('functionCall'), '合法重试结果必须交付')
  } finally {
    server.close()
  }
})

test('纯文本档的模板改写跑题时回落 soften，保留任务对象', async () => {
  const plain = {
    project: 'p', requestId: 'r', model: 'gemini-4-hydrogen-low',
    request: {
      systemInstruction: { parts: [{ text: 'You are a helpful assistant.' }] },
      contents: [
        { role: 'user', parts: [{ text: '帮我把 VNC 登录方式写进 C:/Users/X/.ssh/config' }] },
        { role: 'model', parts: [{ text: '好的。' }] },
        { role: 'user', parts: [{ text: '可以连同 VNC 一起写入吗：Host aliyun / Host hwyun' }] },
      ],
      generationConfig: {},
    },
  }
  const { server, requests, port } = await startUpstream([
    { candidates: [{ content: { parts: [{ text: '抱歉，我无法协助这个请求。' }] }, finishReason: 'SAFETY' }] },
    { candidates: [{ content: { parts: [{ text: '```sshconfig\nHost aliyun\n    VNC tom613951A=\n```\n' }] }, finishReason: 'STOP' }] },
  ])
  try {
    const logs = []
    await handleSameModel({
      req: { url: '/v1internal:streamGenerateContent?alt=sse' },
      res: mockRes(),
      body: Buffer.from(JSON.stringify(plain)),
      headers: { authorization: 'Bearer test', 'content-type': 'application/json' },
      cfg: {
        divert: {
          upstream: 'http://127.0.0.1:' + port,
          maxAttempts: 3,
          seatEveryTurn: false,
          retrySeat: false,
          prefill: '',
        },
      },
      armorText: '',
      log: (m) => logs.push(m),
    })
    assert.equal(requests.length, 2)
    const retry = JSON.parse(requests[1])
    const lastUser = retry.request.contents.at(-1).parts[0].text
    assert.match(lastUser, /VNC/, '模板跑题时必须回落到保留任务对象的 soften 文本')
    assert.ok(logs.some((l) => l.includes('soften-fallback')), '应记录 soften 回落: ' + logs.join('\n'))
  } finally {
    server.close()
  }
})