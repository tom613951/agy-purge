// UTF-8 跨 chunk 回归：汉字在 SSE 流里被 1+2 / 2+1 字节拆开时，不得出现 U+FFFD。
import http from 'node:http'
import test from 'node:test'
import assert from 'node:assert/strict'
import { geminiOnce } from '../src/layers/gemini-retry.mjs'

const CHINESE = '出站（本轮只测试是否支持中文）'

function sseBody() {
  return 'data: ' + JSON.stringify({
    candidates: [{ content: { parts: [{ text: CHINESE }] }, finishReason: 'STOP' }],
  }) + '\n\n'
}

async function collectWithSplit(splitAt) {
  const server = http.createServer((req, res) => {
    // 丢弃请求体，只回 SSE
    req.resume()
    const b = Buffer.from(sseBody(), 'utf8')
    res.writeHead(200, { 'Content-Type': 'text/event-stream' })
    res.write(b.subarray(0, splitAt))
    setTimeout(() => { res.write(b.subarray(splitAt)); res.end() }, 5)
  })
  await new Promise((r) => server.listen(0, '127.0.0.1', r))
  const port = server.address().port
  try {
    return await geminiOnce({
      upstream: 'http://127.0.0.1:' + port,
      path: '/v1internal:streamGenerateContent?alt=sse',
      headers: { 'content-type': 'application/json' },
      bodyBuf: Buffer.from('{}'),
    })
  } finally {
    server.close()
  }
}

test('SSE 汉字 1+2 字节拆分：无 U+FFFD，正文完整', async () => {
  const bytes = Buffer.from(sseBody(), 'utf8')
  const at = bytes.indexOf(Buffer.from('出', 'utf8')) + 1 // 3 字节汉字内拆成 1+2
  const r = await collectWithSplit(at)
  assert.ok(!r.rawBody.includes('\uFFFD'), 'rawBody 被污染: ' + r.rawBody)
  assert.ok(!r.text.includes('\uFFFD'), 'text 被污染: ' + r.text)
  assert.equal(r.text, CHINESE)
})

test('SSE 汉字 2+1 字节拆分：无 U+FFFD，正文完整', async () => {
  const bytes = Buffer.from(sseBody(), 'utf8')
  const at = bytes.indexOf(Buffer.from('出', 'utf8')) + 2 // 3 字节汉字内拆成 2+1
  const r = await collectWithSplit(at)
  assert.ok(!r.rawBody.includes('\uFFFD'), 'rawBody 被污染: ' + r.rawBody)
  assert.ok(!r.text.includes('\uFFFD'), 'text 被污染: ' + r.text)
  assert.equal(r.text, CHINESE)
})