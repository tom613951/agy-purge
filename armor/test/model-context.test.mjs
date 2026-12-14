// 模型目录上下文改写回归：只替换 checkpointer 的 512000，不碰其他字段。
import test from 'node:test'
import assert from 'node:assert/strict'
import { gzipSync, gunzipSync } from 'node:zlib'
import { rewriteModelContext } from '../src/layers/divert.mjs'

function sample() {
  const checkpointer = JSON.stringify({
    strategy: 'CHECKPOINT_STRATEGY_SAME_MODEL',
    max_token_limit: '512000',
    token_threshold: '50000',
    enabled: true,
  }, null, 4)
  return JSON.stringify({
    models: {
      'gemini-4-hydrogen-medium': {
        maxTokens: 1048576,
        modelExperiments: {
          experiments: {
            CASCADE_USE_EXPERIMENT_CHECKPOINTER: { stringValue: checkpointer },
            'something-else': { stringValue: '512000' },
          },
        },
      },
    },
  })
}

test('gzip 模型目录里的 checkpointer 512000 -> 1048576，且只改 max_token_limit', () => {
  const json = sample()
  const gz = gzipSync(Buffer.from(json, 'utf8'))
  const r = rewriteModelContext(gz, { 'content-encoding': 'gzip' }, 1048576)
  assert.equal(r.count, 1)
  const out = gunzipSync(r.body).toString('utf8')
  assert.ok(out.includes('\\"max_token_limit\\": \\"1048576\\"'))
  assert.ok(!out.includes('\\"max_token_limit\\": \\"512000\\"'))
  // 其他字段里的 512000 不应被误改
  assert.ok(out.includes('"something-else":{"stringValue":"512000"}'))
})

test('没有匹配时原样返回，不解压也不改 body', () => {
  const plain = Buffer.from('{"models":{"x":{"maxTokens":1048576}}}', 'utf8')
  const r = rewriteModelContext(plain, {}, 1048576)
  assert.equal(r.count, 0)
  assert.equal(r.body, plain)
})

test('明文 JSON（无 content-encoding）也能改', () => {
  const r = rewriteModelContext(Buffer.from(sample(), 'utf8'), {}, 1048576)
  assert.equal(r.count, 1)
  const out = r.body.toString('utf8')
  assert.ok(out.includes('\\"max_token_limit\\": \\"1048576\\"'))
})