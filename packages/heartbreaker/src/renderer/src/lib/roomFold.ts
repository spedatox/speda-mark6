import type { ChatMessage, RoomEvent, RoomInfo, ToolBadge, FileMeta } from './types'

export const roomMessageId = (step: string) => `coord:${step}`

/** Sort sequenced rows without moving legacy originals or operational worker anchors. */
function orderedRoomRows(messages: ChatMessage[]): ChatMessage[] {
  const ordered = messages.filter(message => message.roomOrder != null)
    .sort((a, b) => a.roomOrder! - b.roomOrder!)
  let index = 0
  return messages.map(message => message.roomOrder != null ? ordered[index++] : message)
}

/** Count only server originals; membership notices and worker anchors are UI rows. */
export const historyMessageCount = (messages: ChatMessage[]) =>
  messages.filter(message => !message.roomNotice && !message.isWorkerAnchor &&
    (!message.id.startsWith('coord:') || message.serverMessageId != null)).length

export function membershipNotice(event: RoomEvent): ChatMessage {
  return { id: `room:${event.room_id}:${event.sequence}`, role: 'assistant', content: '', tools: [],
    isStreaming: false, isError: false, roomSequence: event.sequence, roomOrder: event.sequence, createdAt: event.created_at,
    roomNotice: event.payload as ChatMessage['roomNotice'] }
}

export function updateRoom(current: RoomInfo | null, next: RoomInfo): RoomInfo {
  if (current?.id === next.id && (current.version > next.version ||
      (current.version === next.version && current.sequence > next.sequence))) return current
  return next
}

const phoneOf = (event: RoomEvent) => typeof event.payload.phone === 'string' ? event.payload.phone : undefined

/** The live status line. A phone state this build knows is localized; anything else keeps the server's
 *  text. The phone state only ever describes a live `status`, so clearing that clears both. */
export const liveStatus = (message: Pick<ChatMessage, 'status' | 'phone'>, phoneStates: Record<string, string>) =>
  message.status && message.phone && Object.hasOwn(phoneStates, message.phone) ? phoneStates[message.phone] : message.status

/** Picks the durable events an open chat replays: membership, steps that waited on a command, and the
 *  end of those steps' runs. Run events name no step, so they are matched by run. */
export function roomFeed() {
  const steps = new Set<string>(), runs = new Set<string>()
  return (event: RoomEvent): boolean => {
    if (event.kind === 'step_waiting' && event.payload.mode !== 'consult' && event.step_id) {
      steps.add(event.step_id)
      if (event.run_id) runs.add(event.run_id)
    }
    if (event.kind === 'membership') return true
    if (event.step_id) return steps.has(event.step_id)
    return !!event.run_id && runs.has(event.run_id) && ['run_stopped', 'resume_requested', 'round_finished'].includes(event.kind)
  }
}

/** A stopped run speaks no more: end its unfinished replies, except any that resumed after this stop. */
function settleRun(messages: ChatMessage[], event: RoomEvent): ChatMessage[] {
  const open = (message: ChatMessage) => message.coordinationRunId === event.run_id &&
    (message.roomSequence ?? 0) < event.sequence && (message.isStreaming || !!message.status)
  if (!messages.some(open)) return messages
  return messages.map(message => open(message) ? { ...message, isStreaming: false, thinkingDone: true,
    status: undefined, phone: undefined, roomSequence: event.sequence } : message)
}

/** Fold the server's public speaking slot. Replays restart a step, never concatenate twice. */
export function foldRoomMessages(messages: ChatMessage[], event: RoomEvent, placeholderId: string, sessionId?: number): ChatMessage[] {
  if (event.kind === 'run_stopped' && event.run_id) {
    messages = settleRun(messages, event)
    if (event.payload.status !== 'reconciling') return messages
    const id = `coord:hold:${event.run_id}`
    if (messages.some(message => (message.id === id && (message.roomSequence ?? 0) >= event.sequence) ||
      (message.coordinationRunId === event.run_id && message.isError && message.errorNote === event.payload.reason))) return messages
    return orderedRoomRows([...messages.filter(message => message.id !== id && message.id !== placeholderId), {
      id, role: 'assistant', content: '', tools: [], isStreaming: false, isError: true,
      errorNote: String(event.payload.reason ?? 'The outcome is being verified.'),
      roomSequence: event.sequence, roomOrder: event.sequence, createdAt: event.created_at, sessionId,
    }])
  }
  if (event.run_id && (event.kind === 'resume_requested' || event.kind === 'round_finished')) {
    const held = (message: ChatMessage) => message.id === `coord:hold:${event.run_id}` && (message.roomSequence ?? 0) < event.sequence
    return messages.some(held) ? messages.filter(message => !held(message)) : messages
  }
  if (event.kind === 'membership') {
    const notice = membershipNotice(event)
    return messages.some(message => message.id === notice.id) ? messages : orderedRoomRows([...messages, notice])
  }
  if (event.kind === 'user_message') {
    const serverId = Number(event.payload.message_id)
    const index = messages.findIndex(message => message.role === 'user' &&
      (message.serverMessageId === serverId || message.id === String(serverId)))
    const optimistic = index >= 0 ? index : messages.map((message, at) => ({ message, at })).reverse().find(({ message }) =>
      message.role === 'user' && message.serverMessageId == null && !/^\d+$/.test(message.id) &&
      message.content === event.payload.text)?.at ?? -1
    if (event.payload.replay && optimistic >= 0) return messages
    const user: ChatMessage = { ...(optimistic >= 0 ? messages[optimistic] : {}),
      id: optimistic >= 0 ? messages[optimistic].id : String(serverId), serverMessageId: serverId,
      role: 'user', content: String(event.payload.text ?? ''), tools: [], isStreaming: false, isError: false,
      roomSequence: event.sequence, roomOrder: event.sequence, createdAt: event.created_at, sessionId }
    return orderedRoomRows(optimistic >= 0 ? messages.map((message, at) => at === optimistic ? user : message) : [...messages, user])
  }
  if (!event.step_id) return messages
  const step = event.step_id
  const index = messages.findIndex(message => message.coordinationStepId === step && !message.isWorkerAnchor)
  const existing = index >= 0 ? messages[index] : undefined
  if (existing && event.sequence <= (existing.roomSequence ?? 0)) return messages
  if (event.kind === 'speaker_started') {
    if (event.payload.mode === 'consult') return messages
    const next: ChatMessage = { ...existing, id: roomMessageId(step), role: 'assistant', speaker: event.speaker,
      coordinationStepId: step, coordinationRunId: event.run_id ?? undefined, sessionId, content: '', tools: [], files: [], thinking: undefined,
      thinkingDone: false, thinkingRedacted: false, isStreaming: true, isError: false,
      errorNote: undefined, status: undefined, phone: undefined, roomSequence: event.sequence, roomOrder: event.sequence, createdAt: event.created_at }
    // Replace a history row in place by step ID; preserve attached worker cards.
    if (index >= 0) return orderedRoomRows(messages.map((message, at) => at === index ? next : message).filter(message => message.id !== placeholderId))
    return orderedRoomRows([...messages.filter(message => message.id !== placeholderId), next])
  }
  if (!existing && event.kind === 'step_waiting') return [...messages, {
    id: roomMessageId(step), role: 'assistant', content: String(event.payload.text ?? ''), tools: [],
    speaker: event.speaker, coordinationStepId: step, coordinationRunId: event.run_id ?? undefined, sessionId, isStreaming: false, isError: false,
    status: String(event.payload.status ?? 'Command running'), phone: phoneOf(event), roomSequence: event.sequence, roomOrder: event.sequence,
  }]
  if (!existing) return messages
  let next = existing
  switch (event.kind) {
    case 'progress': next = { ...existing, status: String(event.payload.text ?? ''), phone: phoneOf(event) }; break
    case 'step_waiting': next = { ...existing, isStreaming: false, status: String(event.payload.status ?? 'Command running'), phone: phoneOf(event) }; break
    case 'operation_finished': next = { ...existing, status: `Command ${String(event.payload.status ?? 'finished')}`, phone: phoneOf(event) }; break
    case 'step_resumed': next = { ...existing, isStreaming: true, status: undefined, phone: undefined }; break
    case 'delta': next = { ...existing, content: existing.content + String(event.payload.text ?? '') }; break
    case 'message': next = { ...existing, content: String(event.payload.text ?? ''), isStreaming: false,
      serverMessageId: Number(event.payload.message_id), roomSequence: event.sequence, status: undefined, phone: undefined, thinkingDone: true }; break
    case 'thinking': {
      const data = event.payload.data as { text?: string; redacted?: boolean }
      next = { ...existing, thinking: (existing.thinking ?? '') + (data.text ?? ''),
        thinkingRedacted: existing.thinkingRedacted || !!data.redacted }; break
    }
    case 'tool': next = { ...existing, thinkingDone: true, tools: [...existing.tools,
      { ...(event.payload.data as ToolBadge), afterChars: existing.content.length }] }; break
    case 'tool_result': {
      const data = event.payload.data as { id: string; result: string }
      next = { ...existing, tools: existing.tools.map(tool => tool.id === data.id ? { ...tool, result: data.result } : tool) }; break
    }
    case 'file': next = { ...existing, files: [...(existing.files ?? []), event.payload.data as FileMeta] }; break
    case 'contribution_stopped': case 'contribution_skipped':
      next = { ...existing, isStreaming: false, isError: true, thinkingDone: true,
        errorNote: String(event.payload.reason ?? 'Contribution stopped'), status: undefined, phone: undefined }; break
  }
  return next === existing ? messages : messages.map((message, at) => at === index ? { ...next, roomSequence: event.sequence,
    coordinationRunId: event.run_id ?? next.coordinationRunId } : message)
}
