import { unwrap } from './client'
import type { ApprovalDecision, Usage } from './types'

export type Remembered = { kind: 'note' | 'skill' | 'agents_md'; name: string }
export type HeldBack = { path: string; restored: boolean }

/** What a turn changed in the workspace. `status` is git's letter; the counts are null for a binary file.
 *  `files` holds the first 100 of `total`. `overlapped`: another turn ran too, so its changes may be among them. */
export type Changed = {
  files: { path: string; status: string; added: number | null; removed: number | null }[]
  total: number
  overlapped: boolean
}

export type PlanItem = { text: string; status: 'pending' | 'in_progress' | 'completed' }

/** A tool call waiting for the user. `subagent` is the task of the subagent that made it, or null;
 *  `input` is cut to a string (with input_cut) when it is too long to show. */
export type ApprovalRequest = {
  id: string
  tool: string
  server: string | null
  hints: Record<string, unknown> | null
  subagent: string | null
  input: unknown
  input_cut?: boolean
  /** A save asked for in a turn that read something from outside the workspace, such as a web page.
   *  Asked even in Yolo mode, and answered one call at a time. */
  outside?: boolean
}

export type TurnEvent =
  // Always first: the turn's id, to follow it again or stop it. A reader that rejoins gets it again,
  // followed by everything the turn has sent so far.
  | { event: 'turn'; data: { id: string } }
  | { event: 'text'; data: { text: string } }
  | { event: 'tool'; data: { id: string; name: string } }
  // What a call acted on (its command, path, URL or task), once its input is complete.
  | { event: 'tool_detail'; data: { id: string; detail: string } }
  | { event: 'tool_result'; data: { id: string; ok: boolean } }
  // The agent's plan, the whole list each time it changes.
  | { event: 'todos'; data: { items: PlanItem[] } }
  // A subagent started for the subagent call `id`; its tools and end refer back to that id.
  | { event: 'delegate'; data: { id: string; task: string } }
  | { event: 'delegate_tool'; data: { delegate: string; id: string; name: string; detail: string } }
  | { event: 'delegate_tool_result'; data: { delegate: string; id: string; ok: boolean } }
  | { event: 'delegate_done'; data: { id: string; ok: boolean } }
  // The skill a finished skills tool call loaded, sent after that call's tool row.
  | { event: 'skill'; data: { id: string; name: string } }
  // learned: skill folders the turn changed; missing when they could not be compared.
  // remembered: what the user asked the agent to keep this turn. held_back: AGENTS.md the agent
  // changed without being asked, put back at the end of the turn when restored is true.
  | {
      event: 'done'
      data: { stopReason: string; usage: Usage; learned?: string[]; remembered?: Remembered[]; held_back?: HeldBack[] }
    }
  | { event: 'error'; data: { code: string; message: string; request_id?: string } }
  // Someone pressed Stop, in this tab or another.
  | { event: 'stopped'; data: Record<string, never> }
  // A call waits for the user's answer, then how it was answered (timeout: no one did in time).
  | { event: 'approval_needed'; data: ApprovalRequest }
  | { event: 'approval_done'; data: { id: string; decision: ApprovalDecision | 'timeout' } }
  // An MCP server left out of the turn. reason is what the agent was told; detail, when there is one,
  // is the server's own error output, for the user only.
  | { event: 'mcp_unavailable'; data: { server: string; reason: string; detail?: string } }
  // The workspace's new name, in the first turn of an unnamed one; it can come after done.
  | { event: 'title'; data: { name: string } }
  // Comes after the ending, and only when something changed.
  | { event: 'changed'; data: Changed }

/** Splits a server-sent event stream into events. Chunks can end anywhere, even mid-line, so the
 *  unfinished tail is kept for the next chunk. */
export class SseParser {
  private buffer = ''

  push(chunk: string): TurnEvent[] {
    this.buffer += chunk.replace(/\r\n?/g, '\n')
    const events: TurnEvent[] = []
    let end: number
    while ((end = this.buffer.indexOf('\n\n')) >= 0) {
      const block = this.buffer.slice(0, end)
      this.buffer = this.buffer.slice(end + 2)
      let name = 'message'
      const data: string[] = []
      for (const line of block.split('\n')) {
        if (line.startsWith('event:')) name = line.slice(6).trim()
        else if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''))
      }
      if (data.length) events.push({ event: name, data: JSON.parse(data.join('\n')) } as TurnEvent)
    }
    return events
  }
}

/** Yields a turn's events as they arrive: POSTed with a body to start one, or fetched to follow one
 *  already running. A refused request (a 4xx before the stream starts) throws ApiError like any
 *  other call. Aborting only stops reading; the turn runs on, on the server. */
export async function* streamTurn(url: string, body: unknown, signal: AbortSignal): AsyncGenerator<TurnEvent> {
  const response = await fetch(url, {
    method: body === undefined ? 'GET' : 'POST',
    credentials: 'same-origin',
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
    signal,
  })
  if (!response.ok || !response.body) {
    await unwrap(response)
    return
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  const parser = new SseParser()
  for (;;) {
    const { done, value } = await reader.read()
    if (done) return
    yield* parser.push(value)
  }
}
