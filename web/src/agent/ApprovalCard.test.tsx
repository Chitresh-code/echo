import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, test } from 'vitest'
import { ApprovalCard, type ApprovalPart } from './ApprovalCard'

function show(part: Partial<ApprovalPart>): HTMLElement {
  const box = document.createElement('div')
  const card: ApprovalPart = { kind: 'approval', id: 'a', tool: 'remember', server: null, hints: null, subagent: null, input: {}, ...part }
  act(() => createRoot(box).render(<ApprovalCard agentId="w" part={card} live />))
  return box
}

test('a save in a turn that read outside content warns and can only be allowed once', () => {
  const box = show({ outside: true })
  expect(box.textContent).toContain('could have told it to save this')
  expect(box.textContent).not.toContain('Allow for this chat')
})

test('an ordinary card offers allowing for the chat', () => {
  const box = show({})
  expect(box.textContent).not.toContain('could have told it')
  expect(box.textContent).toContain('Allow for this chat')
})
