"""Owner-facing room presentation over durable Coordinator records.

No provider calls, admissions or state changes belong in this projection.
Private consultations are deliberately excluded from the public transcript.
"""


def event_view(event):
    payload = event.payload
    if payload.get("attachments"):
        # The sender already has its photos and documents. Echoing their contents made one stream line
        # of many megabytes, which a phone refuses; the stored event keeps them for the model.
        payload = {**payload, "attachments": [{k: v for k, v in item.items() if k not in {"image", "text"}}
                                              for item in payload["attachments"]]}
    return {"schema_version": 1, "room_id": event.room_id, "sequence": event.sequence,
        "run_id": event.run_id, "step_id": event.step_id, "speaker": event.speaker,
        "kind": event.kind, "payload": payload,
        "created_at": event.created_at.isoformat() + "Z"}


def history(rows, events, steps):
    private = {step.id for step in steps if step.mode == 'consult'}
    rows = [row for row in rows if row.get('coordinationStepId') not in private]
    by_id = {row['id']: row for row in rows}
    sequenced, partials = {}, {}
    delivered = {event.step_id for event in events if event.kind in {'message', 'consult_result'}}
    started = {event.step_id: event.sequence for event in events if event.kind == 'speaker_started'}
    stopped = {}
    for event in events:
        if event.kind == 'run_stopped' and event.payload.get('status') == 'reconciling':
            stopped[event.run_id] = event
        elif event.kind in {'round_finished', 'resume_requested'}:
            stopped.pop(event.run_id, None)
    for event in events:
        if event.step_id in private:
            continue
        data = event.payload
        if event.kind == 'membership':
            sequenced[f'notice:{event.sequence}'] = {'id': f'room:{event.room_id}:{event.sequence}',
                'role': 'assistant', 'content': '', 'tools': [], 'isStreaming': False, 'isError': False,
                'roomSequence': event.sequence, 'roomNotice': data, 'createdAt': event.created_at.isoformat() + 'Z'}
        elif event.kind in {'user_message', 'automation_input', 'message'}:
            row = by_id.get(str(data.get('message_id')))
            if row:
                row = {**row, 'roomSequence': event.sequence, 'roomOrder': started.get(event.step_id, event.sequence),
                    'createdAt': event.created_at.isoformat() + 'Z'}
                # A regenerate references an existing owner original, not a second bubble.
                sequenced[row['id']] = row
        elif event.step_id and event.step_id not in delivered and event.kind in {
                'speaker_started', 'delta', 'tool', 'tool_result', 'file', 'contribution_stopped'}:
            row = partials.setdefault(event.step_id, {'id': 'coord:' + event.step_id,
                'coordinationStepId': event.step_id, 'speaker': event.speaker, 'role': 'assistant',
                'content': '', 'tools': [], 'files': [], 'isStreaming': False, 'isError': False,
                'roomSequence': event.sequence, 'createdAt': event.created_at.isoformat() + 'Z'})
            if event.kind == 'delta':
                row['content'] += data['text']
            elif event.kind == 'tool':
                row['tools'].append({**data['data'], 'afterChars': len(row['content'])})
            elif event.kind == 'tool_result':
                for tool in row['tools']:
                    if tool['id'] == data['data']['id']:
                        tool['result'] = data['data']['result']
            elif event.kind == 'file':
                row['files'].append(data['data'])
            elif event.kind == 'contribution_stopped':
                row['isError'], row['errorNote'] = True, data['reason']
    unbound = [row for row in rows if row['id'] not in sequenced]
    statuses = {step.id: step.status for step in steps}
    last = {event.step_id: event.sequence for event in events if event.step_id}
    for step_id, row in list(partials.items()):
        if statuses.get(step_id) == 'succeeded':
            # Finished on purpose without a message (a watch that decided to stay silent):
            # nothing was lost, so do not paint it as a crash.
            del partials[step_id]
            continue
        if statuses.get(step_id) not in {'running', 'queued'}:
            row['isError'] = True
            if statuses.get(step_id) in {'cancelled', 'failed'}:
                # Its events are all in this row. Clients replay only newer ones, so an old
                # "command running" line cannot come back. Its place in the chat stays.
                row['roomOrder'], row['roomSequence'] = row['roomSequence'], last[step_id]
            row.setdefault('errorNote', 'This contribution stopped before final delivery. Partial output is retained.')
    for stop in stopped.values():
        sequenced[f'hold:{stop.sequence}'] = {'id': f'coord:hold:{stop.run_id}',
            'role': 'assistant', 'content': '', 'tools': [], 'isStreaming': False, 'isError': True,
            'errorNote': stop.payload.get('reason') or 'The outcome is being verified.',
            'roomSequence': stop.sequence, 'roomOrder': stop.sequence, 'createdAt': stop.created_at.isoformat() + 'Z'}
    return unbound + sorted([*sequenced.values(), *partials.values()], key=lambda row: row.get('roomOrder', row['roomSequence']))
