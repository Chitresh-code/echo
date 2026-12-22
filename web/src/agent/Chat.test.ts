import { describe, expect, it } from 'vitest'
import { apply, fromTurns, learnedItems } from './Chat'
import { folds, summary, type Part } from './Steps'

const usage = { inputTokens: 1, outputTokens: 2, cacheReadInputTokens: 0, cacheWriteInputTokens: 0 }

describe('apply', () => {
  it('names the skill on its tool row', () => {
    let m = apply({ role: 'agent', parts: [] }, { event: 'tool', data: { id: 't1', name: 'skills' } })
    m = apply(m, { event: 'tool', data: { id: 't2', name: 'shell' } })
    m = apply(m, { event: 'skill', data: { id: 't1', name: 'weekly-report' } })
    expect(m.parts).toEqual([
      { kind: 'tool', id: 't1', name: 'skills', skill: 'weekly-report' },
      { kind: 'tool', id: 't2', name: 'shell' },
    ])
  })

  it('keeps what the turn learned', () => {
    const m = apply({ role: 'agent', parts: [] }, { event: 'done', data: { stopReason: 'end_turn', usage, learned: ['weekly-report'] } })
    expect(m.learned).toEqual(['weekly-report'])
    expect(apply({ role: 'agent', parts: [] }, { event: 'done', data: { stopReason: 'end_turn', usage } }).learned).toBeUndefined()
  })

  it('lists remembered items once each beside the changed skills, and keeps what was put back', () => {
    const remembered = [
      { kind: 'skill' as const, name: 'weekly-report' },
      { kind: 'skill' as const, name: 'deploy' },
      { kind: 'agents_md' as const, name: 'AGENTS.md' },
      { kind: 'note' as const, name: 'Release day' },
    ]
    const held_back = [{ path: 'AGENTS.md', restored: true }]
    const m = apply({ role: 'agent', parts: [] }, { event: 'done', data: { stopReason: 'end_turn', usage, learned: ['weekly-report'], remembered, held_back } })
    expect(m.heldBack).toEqual(held_back)
    expect(learnedItems(m).map((i) => [i.label, i.path])).toEqual([
      ['weekly-report', '.agent/skills/weekly-report/SKILL.md'],
      ['deploy', '.agent/skills/deploy/SKILL.md'],
      ['AGENTS.md', 'AGENTS.md'],
      ['note “Release day”', undefined],
    ])
    expect(learnedItems({ role: 'agent', parts: [] })).toEqual([])
  })

  it('puts what a call acted on and whether it failed on its row', () => {
    let m = apply({ role: 'agent', parts: [] }, { event: 'tool', data: { id: 't1', name: 'shell' } })
    m = apply(m, { event: 'tool_detail', data: { id: 't1', detail: 'npm test' } })
    m = apply(m, { event: 'tool_result', data: { id: 't1', ok: false } })
    m = apply(m, { event: 'tool_result', data: { id: 'unknown', ok: true } })
    expect(m.parts).toEqual([{ kind: 'tool', id: 't1', name: 'shell', detail: 'npm test', ok: false }])
  })

  it('turns a subagent call into a block that collects its work', () => {
    let m = apply({ role: 'agent', parts: [] }, { event: 'tool', data: { id: 's1', name: 'subagent' } })
    m = apply(m, { event: 'tool_result', data: { id: 's1', ok: true } }) // the "dispatched" acknowledgement
    m = apply(m, { event: 'delegate', data: { id: 's1', task: 'Find TODOs' } })
    m = apply(m, { event: 'delegate', data: { id: 's2', task: 'No row yet' } })
    m = apply(m, { event: 'delegate_tool', data: { delegate: 's1', id: 'c1', name: 'shell', detail: 'grep TODO' } })
    m = apply(m, { event: 'delegate_tool_result', data: { delegate: 's1', id: 'c1', ok: true } })
    m = apply(m, { event: 'delegate_done', data: { id: 's1', ok: true } })
    expect(m.parts).toEqual([
      { kind: 'delegate', id: 's1', task: 'Find TODOs', ok: true, tools: [{ kind: 'tool', id: 'c1', name: 'shell', detail: 'grep TODO', ok: true }] },
      { kind: 'delegate', id: 's2', task: 'No row yet', tools: [] },
    ])
  })

  it('hides the rows the plan already shows', () => {
    let m = apply({ role: 'agent', parts: [] }, { event: 'tool', data: { id: 't1', name: 'todo_write' } })
    m = apply(m, { event: 'tool', data: { id: 't2', name: 'strands_manage_background_task' } })
    expect(m.parts).toEqual([])
  })

  it('keeps one plan per message, updated where it first appeared', () => {
    let m = apply({ role: 'agent', parts: [] }, { event: 'todos', data: { items: [{ text: 'Read', status: 'in_progress' }] } })
    m = apply(m, { event: 'text', data: { text: 'Reading.' } })
    m = apply(m, { event: 'todos', data: { items: [{ text: 'Read', status: 'completed' }] } })
    expect(m.parts).toEqual([
      { kind: 'plan', items: [{ text: 'Read', status: 'completed' }] },
      { kind: 'text', text: 'Reading.' },
    ])
  })
  it('leaves the message as it is for a title, which renames the workspace instead', () => {
    const m = { role: 'agent' as const, parts: [] }
    expect(apply(m, { event: 'title', data: { name: 'Flaky test fix' } })).toBe(m)
  })

  it('adds an approval card and marks it answered', () => {
    const request = { id: 'a1', tool: 'shell', server: null, hints: null, subagent: null, input: { command: 'ls' } }
    let m = apply({ role: 'agent', parts: [] }, { event: 'approval_needed', data: request })
    m = apply(m, { event: 'approval_done', data: { id: 'a1', decision: 'deny' } })
    m = apply(m, { event: 'approval_done', data: { id: 'other', decision: 'allow' } })
    expect(m.parts).toEqual([{ kind: 'approval', ...request, decision: 'deny' }])
  })
})

describe('mcp_unavailable', () => {
  it('becomes a line with the reason and, for the user, the detail', () => {
    let m = apply({ role: 'agent', parts: [] }, { event: 'mcp_unavailable', data: { server: 'notes', reason: 'it exited while starting', detail: 'no module named x' } })
    m = apply(m, { event: 'mcp_unavailable', data: { server: 'old', reason: 'it needs connecting in Connectors' } })
    expect(m.parts).toEqual([
      { kind: 'unavailable', server: 'notes', reason: 'it exited while starting', detail: 'no module named x' },
      { kind: 'unavailable', server: 'old', reason: 'it needs connecting in Connectors', detail: '' },
    ])
  })
})

describe('fromTurns', () => {
  const turn = (usage: unknown, events: { event: string; data: unknown }[]) =>
    ({ id: 't', prompt: 'p', model: null, effort: null, status: 'done', usage, truncated: false, started_at: '2026-11-27T10:00:00Z', ended_at: '2026-11-27T10:00:05Z', events }) as never
  const base = { inputTokens: 10, outputTokens: 5, cacheReadInputTokens: 0, cacheWriteInputTokens: 0 }

  it('prefers the stored final usage, which counts work after the reply', () => {
    const done = { event: 'done', data: { stopReason: 'end_turn', usage: { ...base, costMicros: 100 } } }
    const [, reply] = fromTurns([turn({ ...base, inputTokens: 30, costMicros: 300 }, [done])])
    expect(reply.role === 'agent' && reply.usage?.costMicros).toBe(300)
    const [, older] = fromTurns([turn(null, [done])])
    expect(older.role === 'agent' && older.usage?.costMicros).toBe(100)
  })
})

describe('a finished turn folds its steps', () => {
  const tool = (id: string, ok = true): Part => ({ kind: 'tool', id, name: 'shell', ok })
  const approval = (decision?: 'allow' | 'always' | 'deny' | 'timeout'): Part => ({ kind: 'approval', id: 'a', tool: 'shell', server: null, hints: null, subagent: null, input: {}, decision })

  it('but never what the agent wrote, a refused approval or a missing server', () => {
    const kept: Part[] = [{ kind: 'text', text: 'Hi' }, approval('deny'), approval('timeout'), approval(), { kind: 'unavailable', server: 's', reason: 'r', detail: '' }]
    const folded: Part[] = [tool('1'), { kind: 'delegate', id: 'd', task: 't', tools: [] }, { kind: 'plan', items: [] }, approval('allow'), approval('always')]
    expect(kept.filter(folds)).toEqual([])
    expect(folded.filter(folds)).toEqual(folded)
  })

  it('and counts them, the failed ones too', () => {
    expect(summary([tool('1'), tool('2', false), { kind: 'delegate', id: 'd', task: 't', tools: [] }], 72)).toBe('Worked for 1 min 12 s, 3 steps, 1 failed')
    expect(summary([tool('1')])).toBe('Worked, 1 step')
    expect(summary([{ kind: 'plan', items: [] }], 9)).toBe('Worked for 9 s')
  })
})

it('a stored turn has its changed files on its own reply', () => {
  const changed = { files: [{ path: 'a.ts', status: 'M', added: 1, removed: 0 }], total: 1, overlapped: false }
  const turn = (id: string, events: object[]) => ({ id, prompt: 'go', model: null, effort: null, status: 'done', usage: null, truncated: false, started_at: '2026-12-01T00:00:00Z', ended_at: '2026-12-01T00:00:02Z', events })
  const [, first, , second] = fromTurns([turn('t1', [{ event: 'done', data: { stopReason: 'end_turn', usage } }, { event: 'changed', data: changed }]), turn('t2', [])] as never)
  expect(first).toMatchObject({ turn: 't1', changed })
  expect(second).not.toHaveProperty('changed')
})
