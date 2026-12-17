// 上游 idle 超时可配置：大上下文 prefill 首字节可能 >45s，不能被硬编码 45s 掐断。
import http from 'node:http'
import test from 'node:test'
import assert from 'node:assert/strict'
import { geminiOnce } from '../src/layers/gemini-retry.mjs'

test('geminiOnce 按传入的 idleTimeoutMs 超时', async () => {
  const server = http.createServer((req, res) => {
    req.resume()
    // 永不回应：模拟大上下文 prefill 上游迟迟不给首字节
  })
  await new Promise((r) => server.listen(0, '127.0.0.1', r))
  const port = server.address().port
  const t0 = Date.now()
  try {
    await geminiOnce({
      upstream: 'http://127.0.0.1:' + port,
      path: '/v1internal:streamGenerateContent?alt=sse',
      headers: { 'content-type': 'application/json' },
      bodyBuf: Buffer.from('{}'),
      idleTimeoutMs: 400,
    })
    assert.fail('应当超时')
  } catch (e) {
    const elapsed = Date.now() - t0
    assert.match(e.message, /idle-timeout 400ms/)
    assert.ok(elapsed >= 350 && elapsed < 5000, 'elapsed=' + elapsed)
  } finally {
    server.close()
  }
})
