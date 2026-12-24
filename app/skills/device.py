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


def _picked(args, *names):
    return {name: args[name] for name in names if args.get(name) not in (None, '', [])}


class DeviceAlarmSkill(DeviceSkill):
    name = 'device_alarm'
    capability = 'device.alarm'
    read_only = False
    search_keywords = 'phone alarm timer wake me up countdown snooze ring çalar saat zamanlayıcı kur uyandır'
    description = (
        "Sets, lists and cancels real alarms and timers on the owner's phone through SPEDA Go. They ring on the "
        "phone itself, with sound, even when it is locked, silent or offline. Use it for waking up, kitchen "
        "timers and 'ring me at'. Do not use it for a reminder that should be tracked until answered, or for "
        "scheduled agent work. set_alarm takes a wall-clock `time` in the phone's own time zone, optionally a "
        "`date` or repeating `days`; without either it rings at the next occurrence. set_timer takes `seconds`. "
        "The result carries the id and the exact moment it will ring; report that moment. Only alarms made here "
        "are listed, not those in the phone's Clock app."
    )
    input_schema = {'type': 'object', 'properties': {
        'action': {'type': 'string', 'enum': ['set_alarm', 'set_timer', 'list', 'cancel']},
        'time': {'type': 'string', 'pattern': '^([01][0-9]|2[0-3]):[0-5][0-9]$', 'description': 'set_alarm: 24-hour HH:MM.'},
        'date': {'type': 'string', 'pattern': '^[0-9]{4}-[0-9]{2}-[0-9]{2}$', 'description': 'set_alarm: YYYY-MM-DD, for one specific day.'},
        'days': {'type': 'array', 'items': {'type': 'integer', 'minimum': 1, 'maximum': 7}, 'maxItems': 7,
                 'description': 'set_alarm: repeat weekly on these days, 1 = Monday to 7 = Sunday. Not with date.'},
        'seconds': {'type': 'integer', 'minimum': 1, 'maximum': 86400, 'description': 'set_timer: length in seconds.'},
        'label': {'type': 'string', 'maxLength': 120, 'description': 'What the ringing screen says.'},
        'id': {'type': 'string', 'pattern': '^[a-f0-9]{8}$', 'description': 'cancel: the id from set or list.'},
        'device': _DEVICE_ARG}, 'required': ['action'], 'additionalProperties': False}

    def arguments(self, args):
        return _picked(args, 'action', 'time', 'date', 'days', 'seconds', 'label', 'id')


class DeviceMediaSkill(DeviceSkill):
    name = 'device_media'
    capability = 'device.media'
    read_only = False
    search_keywords = 'phone music media play pause next previous track song volume spotify müzik şarkı duraklat sonraki ses'
    description = (
        "Controls whatever is playing on the owner's phone: play, pause, next, previous, stop, and media volume "
        "in percent. Works while the phone is locked, on the media app used last. To start a particular song, "
        "artist or playlist use device_open with play. The result says whether audio was actually playing "
        "afterwards, so check `playing` before saying it worked: a phone with no recent media app ignores play."
    )
    input_schema = {'type': 'object', 'properties': {
        'action': {'type': 'string', 'enum': ['play', 'pause', 'next', 'previous', 'stop', 'volume', 'status']},
        'percent': {'type': 'integer', 'minimum': 0, 'maximum': 100, 'description': 'volume: the new media volume.'},
        'device': _DEVICE_ARG}, 'required': ['action'], 'additionalProperties': False}

    def arguments(self, args):
        return _picked(args, 'action', 'percent')


class DeviceOpenSkill(DeviceSkill):
    name = 'device_open'
    capability = 'device.open'
    read_only = False
    search_keywords = 'phone open app launch navigate directions maps link url play song spotify youtube yol tarifi uygulama aç çal'
    description = (
        "Opens something on the owner's phone: navigate (turn-by-turn directions to a destination), app (an "
        "installed app), url (a web page) or play (search for and play music in a music app). Android only lets "
        "SPEDA Go open screens directly while it is in front. Otherwise the phone shows a notification the owner "
        "taps. The result's `delivered` says which: `opened`, or `notification`, meaning nothing has opened yet "
        "and the owner must tap it. Never report `notification` as opened. An unknown app name returns the "
        "installed apps so you can pick the right one."
    )
    input_schema = {'type': 'object', 'properties': {
        'action': {'type': 'string', 'enum': ['navigate', 'app', 'url', 'play']},
        'destination': {'type': 'string', 'maxLength': 300, 'description': 'navigate: address, place name or "lat,lng".'},
        'mode': {'type': 'string', 'enum': ['driving', 'walking', 'bicycling'], 'description': 'navigate: defaults to driving.'},
        'app': {'type': 'string', 'maxLength': 160,
                'description': 'app: name as shown on the phone, or package id. play: optional music app to use.'},
        'url': {'type': 'string', 'maxLength': 2000, 'pattern': '^https?://', 'description': 'url: http or https address.'},
        'query': {'type': 'string', 'maxLength': 300, 'description': 'play: song, artist, album or playlist.'},
        'device': _DEVICE_ARG}, 'required': ['action'], 'additionalProperties': False}

    def arguments(self, args):
        return _picked(args, 'action', 'destination', 'mode', 'app', 'url', 'query')


# Caller ids: +1 202 555 01xx is reserved for fiction, so calling one back from the
# phone's history can never reach a real person. Each agent keeps its own, which lets
# the owner save it as a contact with a photo or a ringtone.
CALL_LINES = {agent: f'+1202555{100 + n:04d}' for n, agent in enumerate(
    ('speda', 'ultron', 'optimus', 'scourge', 'friday', 'orion', 'sentinel', 'atomix'), 1)}
UNLISTED_LINE = '+12025550199'
