"""Bounded watchdog response using the host's owner-approved protection policy."""
import asyncio
from datetime import datetime, timezone

from app.core.context import AgentContext
from app.services.host_operations import host_operation

FLOODS = {'security_ingress_bps', 'security_ingress_pps', 'security_http_flood'}
# Brute force from a named source is handled at the host first and reported after.
BLOCKABLE = {'security_ssh_brute_force', 'security_http_brute_force'}
_attempts = {'security_ssh_brute_force': 'failed SSH logins', 'security_http_brute_force': 'HTTP 401 credential rejections'}


class Contained(str):
    """The owner-facing line, carrying whether the source is now dropped at the host."""

    def __new__(cls, text, *, blocked=False):
        line = super().__new__(cls, text)
        line.blocked = blocked
        return line


def handled_first(facts):
    return facts.get('event') in BLOCKABLE and bool(facts.get('source_ip'))


class SecurityResponder:
    async def __call__(self, facts):
        event = facts.get('event')
        if event not in FLOODS and not handled_first(facts):
            return None
        identity = facts.get('incident_id', '')
        if len(identity) != 32 or any(c not in '0123456789abcdef' for c in identity):
            return None
        context = AgentContext(user_id=1, session_id=0, request_id=identity,
            triggered_by='agent', trigger_payload={}, output_mode='silent', model='', system_prompt='',
            conversation_history=[], db=None, agent_id='orion', tool_call_id='watchdog-protection')
        if event in FLOODS:
            request = {'action':'security_response', 'timeout':30}
        else:
            request = {'action':'block_source', 'address':facts['source_ip'], 'timeout':30}
        reply = await host_operation(request, context)
        operation_id = reply.get('operation_id')
        for _ in range(25):
            if reply.get('status') not in {'started', 'scheduled', 'running', 'accepted'} or not operation_id:
                break
            await asyncio.sleep(1)
            reply = await host_operation({'action':'operation_status', 'operation_id':operation_id}, context)
        if event in BLOCKABLE:
            return block_report(facts, reply)
        if reply.get('status') != 'ok':
            return 'Automatic host protection was not confirmed (' + str(reply.get('status', 'unknown')) + '). ' + str(reply.get('reason', ''))[:300]
        reports = []
        for port in reply.get('protections', []):
            reports.append('UDP/' + str(port['port']) + ': ' + str(port['state'])
                + ('; firewall rule added and verified' if port.get('changed') and port['state'] == 'blocked' else ''))
        reports.append(str(reply.get('limitation', '')))
        return 'Automatic host response: ' + '; '.join(reports)


def block_report(facts, reply):
    """One owner-facing line: what was done first, then the evidence that triggered it."""
    address = facts['source_ip']
    evidence = (f"{facts.get('count', '?'):,} {_attempts[facts['event']]} in {facts.get('window_seconds', '?')}s"
                if isinstance(facts.get('count'), int) else 'Repeated authentication failures')
    status = reply.get('status')
    if status == 'ok':
        until = reply.get('until')
        expiry = (datetime.fromtimestamp(until, timezone.utc).strftime('%d %b %H:%M UTC')
                  if type(until) is int else 'its policy expiry')
        already = ' (already blocked)' if reply.get('changed') is False else ''
        return Contained(f"Blocked {address} at the host firewall until {expiry}{already}. "
                         f"{evidence}. All SSH and web traffic from it is dropped; it has no SSH login in the past week.",
                         blocked=True)
    reason = str(reply.get('reason', ''))[:300]
    if reply.get('owner_risk'):
        return (f"Left {address} unblocked: {reason} {evidence}. "
                f"If that was not you, treat it as a possible compromise.")
    if status == 'skipped':
        return f"Left {address} unblocked: {reason} {evidence}."
    return f"Could not block {address} ({status or 'unknown'}). {reason} {evidence}."
