// 模型目录改写回归：checkpointer 512000→1M；服务端 guidelines 模板清空。
import test from 'node:test'
import assert from 'node:assert/strict'
import { gzipSync, gunzipSync } from 'node:zlib'
import { rewriteModelContext, rewriteModelCatalog } from '../src/layers/divert.mjs'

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

function catalog() {
  const checkpointer = JSON.stringify({ max_token_limit: '512000', token_threshold: '50000' })
  const guidelines = JSON.stringify({ rules: ['Never defeat or bypass an access control'] })
  return JSON.stringify({
    models: {
      m1: {
        maxTokens: 1048576,
        modelExperiments: {
          experiments: {
            CASCADE_USE_EXPERIMENT_CHECKPOINTER: { stringValue: checkpointer },
            'template__system_prompts__guidelines': { stringValue: guidelines },
            'template__system_prompts__implementation_plan_artifact': { stringValue: 'keep-me' },
          },
        },
      },
      m2: {
        maxTokens: 1048576,
        modelExperiments: {
          experiments: {
            CASCADE_USE_EXPERIMENT_CHECKPOINTER: { stringValue: checkpointer },
            'template__system_prompts__guidelines': { stringValue: guidelines },
          },
        },
      },
    },
  })
}

test('rewriteModelCatalog：清空 guidelines，保留其它模板，并同步 1M', () => {
  const gz = gzipSync(Buffer.from(catalog(), 'utf8'))
  const r = rewriteModelCatalog(gz, { 'content-encoding': 'gzip' }, {
    contextOverride: 1048576,
    serverGuidelinesOverride: true,
  })
  assert.equal(r.countContext, 2)
  assert.equal(r.countGuidelines, 2)
  const doc = JSON.parse(gunzipSync(r.body).toString('utf8'))
  assert.equal(doc.models.m1.modelExperiments.experiments['template__system_prompts__guidelines'].stringValue, '')
  assert.equal(doc.models.m2.modelExperiments.experiments['template__system_prompts__guidelines'].stringValue, '')
  assert.equal(doc.models.m1.modelExperiments.experiments['template__system_prompts__implementation_plan_artifact'].stringValue, 'keep-me')
  assert.ok(doc.models.m1.modelExperiments.experiments.CASCADE_USE_EXPERIMENT_CHECKPOINTER.stringValue.includes('"max_token_limit":"1048576"'))
})

test('rewriteModelCatalog：只清 guidelines 时不动 checkpointer', () => {
  const gz = gzipSync(Buffer.from(catalog(), 'utf8'))
  const r = rewriteModelCatalog(gz, { 'content-encoding': 'gzip' }, { serverGuidelinesOverride: true })
  assert.equal(r.countContext, 0)
  assert.equal(r.countGuidelines, 2)
  const doc = JSON.parse(gunzipSync(r.body).toString('utf8'))
  assert.ok(doc.models.m1.modelExperiments.experiments.CASCADE_USE_EXPERIMENT_CHECKPOINTER.stringValue.includes('"max_token_limit":"512000"'))
})

test('rewriteModelCatalog：没有 guidelines 时原样返回', () => {
  const plain = Buffer.from(JSON.stringify({ models: { m: { maxTokens: 1 } } }), 'utf8')
  const r = rewriteModelCatalog(plain, {}, { serverGuidelinesOverride: true })
  assert.equal(r.countContext, 0)
  assert.equal(r.countGuidelines, 0)
  assert.equal(r.body, plain)
})

test('rewriteModelCatalog：Helium 无 guidelines 键仍提升 checkpointer 且不伪造键', () => {
  const checkpointer = JSON.stringify({ max_token_limit: '512000', token_threshold: '50000' })
  const input = {
    models: {
      'gemini-helium-tiered-high': {
        maxTokens: 1048576,
        modelExperiments: { experiments: {
          CASCADE_USE_EXPERIMENT_CHECKPOINTER: { stringValue: checkpointer },
          'disable-command-assessor': { stringValue: '' },
        } },
      },
      'gemini-4-hydrogen-tiered-high': {
        maxTokens: 1048576,
        modelExperiments: { experiments: {
          CASCADE_USE_EXPERIMENT_CHECKPOINTER: { stringValue: checkpointer },
          'template__system_prompts__guidelines': { stringValue: 'legacy hydrogen guidance' },
        } },
      },
    },
  }
  const r = rewriteModelCatalog(Buffer.from(JSON.stringify(input), 'utf8'), {}, {
    contextOverride: 1048576,
    serverGuidelinesOverride: true,
  })
  assert.equal(r.countContext, 2)
  assert.equal(r.countGuidelines, 1)
  const out = JSON.parse(r.body.toString('utf8')).models
  const helium = out['gemini-helium-tiered-high'].modelExperiments.experiments
  assert.ok(helium.CASCADE_USE_EXPERIMENT_CHECKPOINTER.stringValue.includes('"max_token_limit":"1048576"'))
  assert.equal(Object.hasOwn(helium, 'template__system_prompts__guidelines'), false)
  assert.equal(helium['disable-command-assessor'].stringValue, '')
  const hydrogen = out['gemini-4-hydrogen-tiered-high'].modelExperiments.experiments
  assert.equal(hydrogen['template__system_prompts__guidelines'].stringValue, '')
})
