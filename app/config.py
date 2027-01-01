import logging
import logging.config
import json
import os
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import AliasChoices, Field, SecretStr

_DATA_DIR = Path(os.environ.get('SPEDA_DATA_DIR', str(Path.home() / '.speda')))


class JSONFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        log_data: dict = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "module": record.module,
            "message": record.getMessage(),
        }
        # Propagate request_id if attached to the record
        if hasattr(record, "request_id"):
            log_data["request_id"] = record.request_id
        if record.exc_info:
            log_data["exception"] = self.formatException(record.exc_info)
        # Merge any extra fields passed via extra={...}
        for key, value in record.__dict__.items():
            if key not in (
                "args", "asctime", "created", "exc_info", "exc_text", "filename",
                "funcName", "id", "levelname", "levelno", "lineno", "module",
                "msecs", "message", "msg", "name", "pathname", "process",
                "processName", "relativeCreated", "stack_info", "thread",
                "threadName", "request_id",
            ) and not key.startswith("_"):
                log_data[key] = value
        rendered = json.dumps(log_data)
        # Includes provider/connector exception text: query-authenticated MCP
        # endpoints must not put their credential into HTTP diagnostic logs.
        current = globals().get('settings')
        if current is not None:
            for field in type(current).model_fields:
                if any(marker in field for marker in ('api_key', 'token', 'secret', 'password')):
                    value = getattr(current, field, None)
                    if isinstance(value, str) and len(value) >= 4 and value not in {'not-set','dev-key','dev-n8n-secret'}:
                        rendered = rendered.replace(json.dumps(value)[1:-1], '[REDACTED]')
                        # Per-agent bot credentials are a JSON map. HTTP client
                        # diagnostics contain individual tokens inside URLs.
                        try: nested = json.loads(value)
                        except (ValueError, TypeError): nested = None
                        if isinstance(nested, dict):
                            for secret in nested.values():
                                if isinstance(secret, str) and len(secret) >= 4:
                                    rendered = rendered.replace(json.dumps(secret)[1:-1], '[REDACTED]')
        return rendered


class Settings(BaseSettings):
    @classmethod
    def settings_customise_sources(cls,settings_cls,init_settings,env_settings,dotenv_settings,file_secret_settings):
        from app.services.config_store import managed_settings
        return init_settings,managed_settings,env_settings,dotenv_settings,file_secret_settings

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Anthropic
    anthropic_api_key: str = "not-set"
    openai_api_key: str = ""
    gemini_api_key: str = ""
    zai_api_key: str = ""
    deepseek_api_key: str = ""
    nvidia_api_key: str = ""
    kimi_api_key: str = ""
    moonshot_api_key: str = ""
    ollama_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    zai_base_url: str = "https://api.z.ai/api/paas/v4"
    deepseek_base_url: str = "https://api.deepseek.com"
    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"
    kimi_base_url: str = "https://api.moonshot.ai/v1"
    ollama_base_url: str = "http://localhost:11434/v1"
    vertex_project_id: str = ""
    vertex_location: str = "global"
    vertex_credentials_file: str = ""
    llm_main_model: str = ""
    llm_background_model: str = ""
    llm_request_timeout_seconds: float = 90
    chat_max_output_tokens: int = 16384
    llm_prompt_caching_enabled: bool = Field(default=True, description='Mark the stable instruction prefix, tools and conversation history as cacheable on providers with explicit prompt caching. Repeated turns then read that prefix from cache instead of paying for it again.')
    llm_turn_context_in_message: bool = Field(default=True, description='Send per-turn context (clock, recalled memory, local records) with the current message instead of inside the system prompt, so the instructions and earlier history stay byte-identical between turns and remain cacheable.')

    # Token accounting. Names avoid the word "token": the settings screen hides such fields as secrets.
    llm_usage_tracking_enabled: bool = Field(default=True, description='Record every model call: who made it, why, its real input, cached and output counts, cost, and why the prompt cache missed.')
    llm_usage_prices: str = Field(default='{"zai:glm-5.4":{"input":1.4,"cached":0.26,"output":4.4},"zai:glm-5.3":{"input":1.4,"cached":0.26,"output":4.4},"zai:glm-5.3-flash":{"input":0.15,"cached":0.03,"output":0.5},"zai:glm-5.3-flashx":{"input":0.37,"cached":0.075,"output":1.25},"zai:glm-5.3-flashx-legal":{"input":0.37,"cached":0.075,"output":1.25},"zai:glm-5.2":{"input":1.4,"cached":0.26,"output":4.4},"zai:glm-4.7":{"input":0.6,"cached":0.11,"output":2.2},"zai:glm-4.6":{"input":0.6,"cached":0.11,"output":2.2},"zai:glm-4.5":{"input":0.6,"cached":0.11,"output":2.2},"zai:glm-4.5-air":{"input":0.2,"cached":0.03,"output":1.1}}', description='JSON map of model to dollars per million: input, cached, output and optional cache_write. Used for cost in the usage ledger. Models left out are counted but shown without a cost.')
    llm_usage_cache_idle_minutes: int = Field(default=10, ge=1, le=1440, description='After this long without a matching call, a cache miss is explained as expired instead of missed by the provider.')
    llm_usage_retention_days: int = Field(default=0, ge=0, le=3650, description='Days of model-call records to keep. 0 keeps them all.')

    # Iacon foreground memory
    memory_prepare_deadline_ms: int = Field(default=8000, ge=100, le=60000, description='Longest time automatic memory may take before the first answer. On expiry the turn keeps the standing context, if the standing-context fallback is enabled.')
    memory_recent_deadline_ms: int = Field(default=8000, ge=100, le=60000, description='Longest time the recent-conversation search may take before the first answer.')
    memory_recent_tail_hours: int = Field(default=36, ge=1, le=336, description='How far back the latest owner conversation is always supplied, by recency, whatever the new message is about.')
    memory_recent_tail_messages: int = Field(default=8, ge=0, le=40, description='Most messages from the latest owner conversations supplied by recency with every turn.')
    memory_recent_restore_deadline_ms: int = Field(default=2500, ge=100, le=60000, description='Longest time restoring referenced earlier excerpts may take when a turn resumes.')
    memory_lookup_deadline_ms: int = Field(default=6000, ge=100, le=60000, description='Longest time one deliberate memory lookup may take.')
    memory_turn_deadline_ms: int = Field(default=30000, ge=500, le=120000, description='Total memory time one turn may spend across automatic recall and lookups.')
    memory_epoch_check_reserve_ms: int = Field(default=300, ge=50, le=5000, description='Time reserved for confirming memory has not changed or been withdrawn before evidence is served. Kept apart from the search time so a slow search cannot also prevent that check.')
    memory_automatic_budget_bytes: int = Field(default=24000, ge=500, le=200000, description='Upper bound, in UTF-8 bytes, for memory supplied automatically with each turn.')
    memory_lookup_budget_bytes: int = Field(default=16000, ge=500, le=200000, description='Upper bound, in UTF-8 bytes, for one deliberate memory lookup result.')
    memory_turn_budget_bytes: int = Field(default=60000, ge=1000, le=400000, description='Upper bound, in UTF-8 bytes, for all distinct memory one turn may introduce.')
    memory_recent_reserve_bytes: int = Field(default=10000, ge=0, le=100000, description='Share of the automatic budget held back for recent-conversation excerpts.')
    memory_recent_ceiling_bytes: int = Field(default=14000, ge=0, le=100000, description='Largest recent-conversation excerpt block supplied with a turn.')
    memory_lookup_batches_per_turn: int = Field(default=6, ge=1, le=20, description='Deliberate memory lookups allowed in one ordinary turn before the agent must answer from the evidence it has.')
    memory_semantic_threshold: float = Field(default=0.26, ge=0, le=1, description='Minimum vector similarity for a current memory section to count as a semantic match.')
    memory_semantic_threshold_historical: float = Field(default=0.34, ge=0, le=1, description='Minimum vector similarity for a historical memory section to count as a semantic match.')
    memory_archive_semantic_threshold: float = Field(default=0.25, ge=0, le=1, description='Minimum vector similarity for an archived conversation passage to count as a match.')
    memory_continuity_semantic_threshold: float = Field(default=0.34, ge=0, le=1, description='Minimum vector similarity for an earlier conversation to be offered as continuity for the current turn.')
    memory_standing_fallback_enabled: bool = Field(default=True, description='When automatic recall times out or fails, serve the most recent verified standing context (owner core, current states, life narratives) instead of no memory. Served only while memory has not changed since it was verified.')
    memory_standing_fallback_max_age_seconds: int = Field(default=21600, ge=60, le=604800, description='Oldest standing context that may be served as a fallback.')
    memory_owner_model_enabled: bool = Field(default=True, description='Serve the owner model (identity, preferences, people, projects) as an always-on, cached prompt block.')
    memory_owner_model_budget_bytes: int = Field(default=24000, ge=0, le=200000, description='Largest owner model, in UTF-8 bytes (about four bytes per token).')
    memory_owner_model_entry_chars: int = Field(default=280, ge=40, le=4000, description='Longest one-line summary for a person, project or course in the owner model.')
    memory_owner_model_max_units: int = Field(default=600, ge=1, le=10000, description='Most published units considered when building the owner model.')
    memory_owner_model_deadline_ms: int = Field(default=8000, ge=50, le=30000, description='Time allowed to build the owner model and continuity log before the turn proceeds without them. They load alongside automatic memory, so a value up to its deadline adds no further wait.')
    memory_continuity_log_enabled: bool = Field(default=True, description='Serve recent states with their lifecycle (open, waiting, closed, superseded) as an always-on, cached prompt block.')
    memory_continuity_log_budget_bytes: int = Field(default=12000, ge=0, le=200000, description='Largest continuity log, in UTF-8 bytes (about four bytes per token).')
    memory_continuity_log_window_days: int = Field(default=14, ge=1, le=365, description='How many days of state changes the continuity log covers; older ones stay searchable.')
    memory_continuity_log_max_items: int = Field(default=200, ge=1, le=5000, description='Most state changes considered when building the continuity log.')

    # Database
    database_url: str = "sqlite+aiosqlite:///./speda.db"
    memory_capture_enabled: bool = True
    iacon_telegram_token: str = ""
    iacon_telegram_chat_id: int = 0
    iacon_telegram_owner_id: int = 0
    hisar_base_url: str = "http://localhost:8002"
    hisar_library_sync_token: str = ""
    hisar_library_reader_token: str = ""
    hisar_machine_token: str = ""
    library_max_bytes: int = 25 * 1024 * 1024
    library_max_pages: int = 200
    external_integrations_enabled: bool = True
    orchestration_profiles_enabled: bool = True
    orchestration_rooms_enabled: bool = True
    project_execution_enabled: bool = False
    project_supervision_enabled: bool = True
    project_workspace_root: str = Field(default="", validation_alias=AliasChoices(
        "project_workspace_root", "PROJECT_WORKSPACE_ROOT", "FORGE_WORKSPACE_ROOT"))
    project_state_root: str = ""
    project_host_id: str = "local"
    project_cell_backend: str = "docker"
    project_cell_image: str = Field(default='', description='Optional trusted prebuilt FORGE image with the project toolchain and dependencies; workers retain denied networking.')
    project_cell_images: str = Field(default='{}', description='Trusted JSON map of coder, reviewer and pentester to prebuilt Docker images. Per-role images override the shared image; workers retain denied networking.')
    project_release_targets_file: str = Field(default='', description='Trusted host JSON file of deployment argv, verification argv and allowed environment names. Empty disables publication.')
    optimus_github_account: str = ""
    optimus_github_workspace_token: SecretStr = SecretStr("")
    optimus_github_commit_email: str = ""
    optimus_github_share_with: str = ""
    optimus_github_public_forks_in_chat: bool = False
    optimus_github_app_id: str = Field(default='', description='App ID or client ID of the Optimus GitHub App. With its private key, Optimus reads through short-lived installation tokens instead of the personal token.')
    optimus_github_app_private_key: SecretStr = Field(default=SecretStr(''), description='PEM private key of the Optimus GitHub App. Escaped \\n line breaks are accepted.')
    optimus_github_mirror_root: str = Field(default='', description='Directory for Optimus repository mirrors. Empty uses github-mirrors under the project state root.')
    optimus_github_mirror_fetch_seconds: int = Field(default=60, description='Minimum seconds between automatic mirror fetches of one repository; a read can still ask for a refresh.')
    optimus_github_org: str = Field(default='', description="Optimus's own GitHub organization. Apps he builds from scratch get a repository there, and he pushes to those directly instead of opening pull requests. Install the Optimus GitHub App on it with Administration write.")
    optimus_office_cell_network: bool = Field(default=True, description='Office worker Cells reach the internet for package installs and documentation. No credential is ever inside a Cell; pushes go through the backend.')
    decepticon_cell_network: bool = Field(default=True, description='Decepticon (security) Cells reach the internet for tool installs, advisories and authorized external checks. No credential is ever inside a Cell.')
    optimus_office_round_minutes: int = Field(default=120, ge=5, le=360, description='Wall-clock limit of one background office round.')
    optimus_office_round_steps: int = Field(default=200, ge=10, le=500, description='Worker steps (model turns) in one office round.')
    optimus_office_command_seconds: int = Field(default=600, ge=60, le=600, description='Longest single command an office worker may run (installs, builds, test suites).')
    optimus_office_max_rounds: int = Field(default=20, ge=1, le=200, description='Rounds Optimus may chain on one job by himself before he checks with the owner. A runaway guard, not a budget.')

    optimus_office_cell_memory_mb: int = Field(default=2560, ge=512, le=65536, description='Memory ceiling of an office worker Cell. Type checkers, bundlers and test suites need more than the 1 GB default of other Cells.')
    optimus_office_cell_cpus: float = Field(default=2.0, ge=0.5, le=64, description='CPU cores an office worker Cell may use.')
    optimus_office_cell_pids: int = Field(default=1024, ge=128, le=32768, description='Process limit of an office worker Cell; parallel builds and browsers start hundreds.')
    optimus_hands_minutes: int = Field(default=60, ge=5, le=360, description='How long a chat turn may continue after each of Optimus\'s own hands-on coding steps; ordinary turns keep the normal limit.')
    optimus_hands_steps: int = Field(default=150, ge=30, le=500, description='Tool steps a turn may take once Optimus works hands-on in a repository folder.')
    optimus_background_minutes: int = Field(default=60, ge=1, le=120, description='Longest background command Optimus may run in a repository folder.')
    optimus_review_minutes: int = Field(default=20, ge=2, le=120, description='Wall-clock limit of one second opinion.')
    optimus_ci_watch_enabled: bool = Field(default=True, description='After publishing, wait for CI on that commit and give Optimus the result, with the failing logs.')
    optimus_ci_watch_minutes: int = Field(default=90, ge=5, le=720, description='How long to wait for CI on one commit before telling Optimus it is still unfinished.')
    optimus_ci_poll_seconds: float = Field(default=30, ge=0.01, le=600, description='Seconds between CI status reads.')
    optimus_ci_grace_seconds: float = Field(default=180, ge=0, le=3600, description='How long CI may take to appear on a commit before it counts as having none.')
    optimus_ci_fix_attempts: int = Field(default=3, ge=1, le=20, description='Failed CI commits in a row Optimus may answer with another round before he asks the owner.')

    # Auth
    speda_api_key: str = "dev-key"
    n8n_secret: str = "dev-n8n-secret"

    # App
    http_host: str = '0.0.0.0'
    http_port: int = Field(default=8000,ge=1,le=65535)
    debug: bool = False
    log_level: str = "INFO"
    owner_timezone: str = "Europe/Istanbul"
    agent_language: str = ""
    cors_allowed_origins: str = ""
    fcm_credentials_file: str = ""
    fcm_project_id: str = ""
    agent_calls_quiet_start: int = Field(default=23, ge=0, le=23, description="Hour (owner time zone) from which background work may not ring the owner's phone unless the call is critical. Same value as the end hour turns quiet hours off. Applies on restart.")
    agent_calls_quiet_end: int = Field(default=8, ge=0, le=23, description="Hour (owner time zone) at which quiet hours for agent calls end. Applies on restart.")
    google_maps_api_key: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""
    google_refresh_token: str = ""
    google_oauth_redirect: str = "http://localhost:8000/oauth/google/callback"
    microsoft_client_id: str = ""
    microsoft_client_secret: str = ""
    microsoft_refresh_token: str = ""
    microsoft_oauth_redirect: str = "http://localhost:8000/oauth/microsoft/callback"
    microsoft_tenant: str = "common"
    owner_home_lat: float | None = None
    owner_home_lng: float | None = None
    nosyapi_api_key: str = ""
    aircraft_tracking_base_url: str = "https://api.adsb.lol"
    abuseipdb_api_key: str = ""
    abuse_ch_api_key: str = ""
    otx_api_key: str = ""
    shodan_api_key: str = ""
    hunter_api_key: str = ""
    etherscan_api_key: str = ""
    blockchair_api_key: str = ""
    intelx_api_key: str = ""
    mcp_enabled: str = "tavily,google_gmail,google_calendar,google_tasks,microsoft_outlook,notion"
    mcp_connections_file: str = ""
    # Operator-approved exact package versions; no network 'latest' resolution at startup.
    mcp_package_pins: str = "{}"
    browser_url: str = ""
    browser_token: str = ""
    browser_max_chars: int = 12000
    browser_max_images: int = 6
    browser_fallback_enabled: bool = True
    news_poll_enabled: bool = True
    news_extra_feeds: str = ''
    news_retention_days: int = 14
    news_quota_deep_dive: int = 50
    news_quota_auto_flag: int = 50
    news_quota_digest: int = 50
    news_flash_cooldown_min: int = 120
    # The news desk: when Friday writes the morning's front page (owner's local time,
    # checked on the news poll) and what the owner wants on it.
    news_edition_time: str = '06:30'
    news_interests: str = ('artificial intelligence, cybersecurity, technology, and major news from Türkiye; '
                           'world news only when it is big')
    newsdata_api_key: str = ''

    # Temp outputs
    temp_outputs_dir: str = "/tmp/speda_outputs"

    # Octavius Protocol: verified database backups in the owner's Google Drive.
    octavius_drive_folder: str = "SPEDA Octavius"
    octavius_keep: int = Field(default=14, ge=1, le=365)
    octavius_stale_hours: int = Field(default=36, ge=1)

    # Lifeboat Protocol: host resource watch thresholds, in percent used.
    lifeboat_disk_watch_pct: float = 85.0
    lifeboat_disk_critical_pct: float = 95.0
    lifeboat_memory_watch_pct: float = 90.0
    lifeboat_memory_critical_pct: float = 97.0

    lifeboat_auto_reclaim: bool = Field(default=True, description="Let the Lifeboat watch clear garbage by itself when the host is critically full: build cache, stopped one-off containers, dangling images, old logs and expired outputs. Also lets Orion remove obsolete Docker images when Orion Spark finds the disk under its free-space target.")

    # Lockdown Protocol: inbound containment. Engaging always needs the passphrase and always ends by itself.
    lockdown_protocol_enabled: bool = True
    lockdown_hours: float = Field(default=24, ge=0.25, le=168, description="How long a lockdown lasts before the server lifts it by itself.")

    # Dead Zone Protocol: what to do when the server has no internet connection.
    dead_zone_mode: str = Field(default="auto", pattern="^(auto|on|off)$", description="auto checks the connection; on forces offline work; off disables it. Applies on save.")

    # MCP API keys (optional — servers degrade gracefully if missing)
    notion_api_key: str = ""
    notion_client_id: str = ""
    notion_client_secret: str = ""
    notion_oauth_redirect: str = "http://localhost:8000/oauth/notion/callback"
    # Optional: the HQ Index page ID. Empty = discover the Index page through Notion search.
    notion_hq_index_page: str = ""
    brave_search_api_key: str = ""
    alpha_vantage_api_key: str = ""
    tavily_api_key: str = ""
    exa_api_key: str = ""
    github_token: str = ""
    house_party_passphrase: str = ""
    solus_ui_dir: str = ""  # Operator-built static Solus assets; no owner data.
    onyx_api_url: str = ""
    onyx_api_token: str = ""
    sandbox_url: str = ""  # Explicit isolated sidecar only; never host fallback.
    n8n_api_url: str = ""
    n8n_api_key: str = ""
    speda_callback_url: str = "http://speda:8000"
    telegram_bot_token: str = ""
    telegram_bot_tokens: str = "{}"  # Exact agent-id -> token mapping.
    telegram_webhook_secret: str = ""
    telegram_owner_id: int = 0
    damage_control_enabled: bool = False
    azure_speech_key: str = ""
    azure_speech_region: str = "westeurope"
    elevenlabs_api_key: str = ""
    tts_default_voice: str = "azure:tr-TR-EmelNeural"
    tts_locale: str = "tr-TR"
    voice_canvas_enabled: bool = Field(default=True, description="Enable visual-first canvas presentation for desktop/web turns that explicitly select canvas mode. Applies on restart.")
    voice_canvas_max_panels: int = Field(default=24, ge=1, le=32, description="Maximum authored visual panels per canvas turn. The board scrolls; this does not increase token or spending allowances. Applies on restart.")

    # OSS Adapter URLs
    gpt_researcher_url: str = "http://localhost:8001"
    shannon_url: str = "http://localhost:9000"


class DeploymentSettings(Settings):
    @classmethod
    def settings_customise_sources(cls,settings_cls,init_settings,env_settings,dotenv_settings,file_secret_settings):
        return init_settings,env_settings,dotenv_settings,file_secret_settings


settings = Settings()


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JSONFormatter())
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        handlers=[handler],
    )
    # Silence noisy third-party loggers
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("sqlalchemy.engine").setLevel(
        logging.INFO if settings.debug else logging.WARNING
    )
