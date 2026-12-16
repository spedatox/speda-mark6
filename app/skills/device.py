"""Tools that execute on the owner's phone through the SPEDA Go device bridge.

Each call is a durable operation (see app/services/device_bridge.py): the turn
waits briefly for the phone, then suspends and resumes when the phone reports.
Results are device observations, not owner assertions.
"""
import json

from app.skills.base import Skill


class DeviceSkill(Skill):
    resumable_operations = True
    memoize = False
    capability = ''
    timeout = 60

    def _bridge(self, context):
        coordination = getattr(context, 'coordination', None)
        return getattr(coordination, 'device_bridge', None)

    def available(self, context):
        bridge = self._bridge(context)
        return bool(bridge and context.room_id and bridge.capable(context.user_id, self.capability))

    def _target(self, bridge, args, context):
        enrollments = bridge.capable(context.user_id, self.capability)
        wanted = args.get('device')
        if wanted:
            return wanted if wanted in enrollments else None
        return enrollments[0] if enrollments else None

    def arguments(self, args):
        return {}

    async def execute(self, args, context):
        bridge = self._bridge(context)
        target = self._target(bridge, args, context) if bridge else None
        if target is None:
            return json.dumps({'status': 'unavailable', 'code': 'no_capable_phone',
                'message': 'No enabled phone currently grants this capability.'})
        return await context.coordination.operation_waits.submit(
            {'tool': self.name, 'arguments': self.arguments(args), 'timeout': self.timeout},
            context, executor=bridge.executor(target))


_DEVICE_ARG = {'type': 'string', 'pattern': '^[a-f0-9]{32}$',
               'description': 'Optional enrollment id of a specific phone; defaults to the most recently active one.'}


class DeviceStatusSkill(DeviceSkill):
    name = 'device_status'
    capability = 'device.status'
    read_only = True
    search_keywords = 'phone battery charging network wifi mobile data ringer silent do not disturb screen device status'
    description = (
        "Reads the owner's phone as it is right now through SPEDA Go: battery level and charging, network "
        "(Wi-Fi, mobile, offline), ringer mode, Do Not Disturb and whether the screen is on. Use it when the "
        "answer depends on the phone's live state, such as whether it is charging or silenced. Do not use it for "
        "location (that arrives with each turn) or health data. Returns the phone's own report, or a pending "
        "status if the phone has not answered yet."
    )
    input_schema = {'type': 'object', 'properties': {'device': _DEVICE_ARG}, 'additionalProperties': False}
