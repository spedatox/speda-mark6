"""Explicit registrations for migrated domain capabilities; no engine bootstrap."""
from importlib import import_module

DOMAIN_ROUTERS = ("mail", "reminders", "voice", "telegram", "automations", "academic", "navigation", "aircraft", "files", "health_data", "browser", "web_watch", "news", "hisar", "media", "protocols", "device_bridge", "calls")
DOMAIN_SKILLS = {
    "telegram": ("SendTelegramMessageSkill", "SendTelegramFileSkill"),
    "atomix_reports": ("GenerateDailyTrainingProgramSkill",),
    "reminders": ("RemindersSkill",),
    "automations": ("AutomationsSkill",),
    "onyx": ("OnyxSkill",),
    "sandbox": ("RunCommandSkill", "DeliverFileSkill", "ReviewSandboxFileSkill"),
    "document_studio": ("DocumentStudioSkill",),
    "github": ("GitHubReadSkill", "RepoReadSkill", "CodingJobSkill"),
    "workbench": ("RepoWorkSkill",),
    "ssh_keys": ("SSHKeySkill",),
    "solus": ("SolusAccountingSkill",),
    "attendance": ("AttendanceStatusSkill", "AskAttendanceSkill", "RecordAttendanceSkill"),
    "schedule": ("ReadScheduleSkill", "SaveScheduleSkill"),
    "navigation": ("GetRouteSkill", "FindPlacesSkill"),
    "known_places": ("KnownPlacesSkill", "SavePlaceSkill"),
    "aircraft": ("TrackAircraftSkill",),
    "weather": ("WeatherSkill",),
    "air_quality": ("AirQualitySkill",),
    "pharmacies": ("OnDutyPharmacySkill",),
    "osint": ("IPGeolocateSkill", "IPReputationSkill", "URLhausLookupSkill", "ThreatFoxLookupSkill",
        "MalwareBazaarLookupSkill", "PwnedPasswordSkill", "DarkWebSearchSkill", "OTXLookupSkill",
        "ShodanLookupSkill", "EmailDiscoverySkill", "CryptoTraceSkill", "IntelXSearchSkill"),
    "save_file": ("SaveFileSkill",),
    "read_skill": ("ReadSkillSkill",),
    "read_chat_attachment": ("ReadChatAttachmentSkill",),
    "fill_document": ("FillDocumentSkill",),
    "edit_document": ("EditDocumentSkill",),
    "health_data": ("HealthDataSkill",),
    "browser": ("BrowsePageSkill", "BrowserSkill"),
    "news": ("NewsHeadlinesSkill", "NewsWatchSkill", "NewsDeepDiveSkill", "ReadArticleSkill"),
    "hisar": ("HisarSkill",),
    "transit": ("BusArrivalsSkill",),
    "octavius": ("OctaviusProtocolSkill",),
    "lifeboat": ("LifeboatProtocolSkill",),
    "doormat": ("DoormatProtocolSkill",),
    "protocols": ("LockdownProtocolSkill", "SkyfallProtocolSkill", "HousePartySkill"),
    "device": ("DeviceStatusSkill", "DeviceAlarmSkill", "DeviceMediaSkill", "DeviceOpenSkill",
        "DeviceCallSkill", "CallRulesSkill", "DeviceNotificationsSkill", "DeviceNotificationReplySkill"),
}


def domain_skills():
    return [getattr(import_module(f"app.skills.{module}"), name)()
            for module, names in DOMAIN_SKILLS.items() for name in names]


def include_routes(app):
    for module in DOMAIN_ROUTERS:
        app.include_router(import_module(f"app.routers.{module}").router)


def domain_tool_names(agent, exclude=()):
    """Domain tools a persona may hold; `exclude` names DOMAIN_SKILLS areas outside its work."""
    excluded = {name for module in exclude for name in DOMAIN_SKILLS[module]}
    return frozenset(skill.name for skill in domain_skills()
                     if type(skill).__name__ not in excluded
                     and (skill.restricted_to is None or agent in skill.restricted_to))
