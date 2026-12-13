"""DOORMAT PROTOCOL: keeping the server reachable through a domain move or a domain loss.

The old door stays open until the new one is proven, and a lost door has a spare key.

Move phases (one owner go-ahead each, never combined):

  stage    - the new hostname resolves to an address proven to reach this server. Caddy
             serves it, plus every peer site (Hisar, n8n, ...) on the new base domain,
             alongside the old ones (host steps for Orion). Nothing else changes.
  cutover  - every OAuth redirect on the old domain (Google, Notion, Microsoft) moves to
             the new hostname (managed configuration, read at startup), and every Telegram
             bot's webhook is repointed and read back. Each bot's previous webhook is
             recorded, so abort restores exactly what was there. Both hostnames still serve.
  retire   - the new hostname becomes Caddy's main site, peer sites and the peers' own
             configuration move to the new base domain, and the old names stop serving
             (host steps for Orion). Only after the owner confirms everything works.
  abort    - undoes stage or cutover.

Spare Key (for a domain that is lost, parked or expired, when there is nothing to move from):

  spare_key_open    - Caddy serves the app and every peer on <label>.<ip>.sslip.io, a
                      free wildcard DNS name that always resolves to the server's IP.
  spare_key_use     - Telegram webhooks move to the spare name, after it is proven to
                      reach this server.
  spare_key_return  - once the real domain reaches this server again, webhooks that are on
                      the spare name come home and the spare site is removed.

"Serving" always means the hostname returns this process's instance id on /health/live;
a parking page that answers 200 does not count.

Watch: status() and scan() report the domain's registration (RDAP: expiry, registry
status) and whether the current domain still reaches this server. GET /host/doormat/scan
serves an n8n watch that wakes Orion when the level changes.

Host-side changes are returned as exact commands for Orion to run with system_ops; this
module never edits host files itself. The owner's own steps (DNS, provider consoles, the
clients' server address) come back as a checklist with the exact values to paste.

State lives in $SPEDA_DATA_DIR/doormat.json.
"""

import asyncio
import ipaddress
import json
import re
import socket
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx

from app.config import _DATA_DIR, settings
from app.instance import INSTANCE_ID

HOSTNAME = re.compile(r"^(?=.{4,253}$)(?!-)([a-z0-9-]{1,63}(?<!-)\.)+[a-z]{2,63}$")
LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
SPEDA = "/opt/speda"
SITES = f"{SPEDA}/caddy-sites"
SITE_FILE = f"{SITES}/doormat.caddy"
PEERS_FILE = f"{SITES}/doormat-peers.caddy"
SPARE_FILE = f"{SITES}/doormat-spare.caddy"
IGOR_ENV = f"{SPEDA}/packages/igor/.env"
HISAR_ENV = "/opt/hisar-mk1/.env"  # deploy.sh: HISAR_DIR="../hisar-mk1" from /opt/speda
RETIRED = "/root/doormat-retired"
CADDY = "speda-caddy-1"
RELOAD = f"docker exec {CADDY} caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile"
VALIDATE = f"docker exec {CADDY} caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile"
SPARE_ZONE = "sslip.io"
RDAP = "https://rdap.org/domain/"
RDAP_TTL = timedelta(hours=6)
EXPIRY_WATCH_DAYS = 30
STALE_MOVE_DAYS = 7
# Registry statuses (RDAP, lower case) that mean the name is about to stop or has stopped resolving.
LOSING = {"redemption period", "pending delete", "client hold", "server hold", "pending restore", "inactive"}
# Every OAuth provider whose redirect URI points at the current domain moves with it.
PROVIDERS = {
    "google": ("Google", "Google Cloud Console > APIs & Services > Credentials > OAuth client > Authorized redirect URIs"),
    "notion": ("Notion", "Notion > My integrations > the SPEDA integration > OAuth > Redirect URIs"),
    "microsoft": ("Microsoft", "Azure portal > App registrations > the SPEDA app > Authentication > Redirect URIs"),
}
# Peer applications that carry their own copy of their public hostname.
HISAR_REDIRECT_PATH = "/drive/oauth/callback"
# Rewrites the site blocks whose address ends in `old` so it ends in `new`, and prints only
# those blocks. Top-level blocks are "<host> {" at column 0 and end at a "}" at column 0.
PEER_AWK = ("/^[^ \\t#{}][^ \\t]* [{]$/ { h=$1; keep=(length(h)>length(old) && substr(h,length(h)-length(old)+1)==old); "
            "if (keep) print substr(h,1,length(h)-length(old)) new \" {\"; next } "
            "keep { print; if ($0==\"}\") keep=0 }")


def _redirect_key(provider: str) -> str:
    return f"{provider}_oauth_redirect"


def _callback(provider: str) -> str:
    return f"/oauth/{provider}/callback"


class Refusal(Exception):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _host(url: str) -> str:
    return (urlparse(url or "").hostname or "").lower()


def _clean(domain: str) -> str:
    return (domain or "").strip().lower().rstrip(".")


def base_domain(host: str) -> str:
    """The domain peers sit under: speda.example.com -> example.com, example.com -> example.com."""
    labels = host.split(".")
    return ".".join(labels[1:]) if len(labels) > 2 else host


def first_label(host: str) -> str:
    labels = host.split(".")
    return labels[0] if len(labels) > 2 else "speda"


def spare_suffix(address: str) -> str:
    """sslip.io encodes the address in the name: 169.58.9.86 -> 169-58-9-86.sslip.io."""
    return f"{str(ipaddress.ip_address(address)).replace('.', '-').replace(':', '-')}.{SPARE_ZONE}"


def site_block(domain: str) -> str:
    # Same routes as the main {$DOMAIN} block in /opt/speda/Caddyfile, without its watchdog access log.
    return (f"{domain} {{\n"
            "\t@solus_api path /solus/api/v1/*\n"
            "\trequest_body @solus_api {\n\t\tmax_size 2MB\n\t}\n"
            "\treverse_proxy @solus_api solus-app:8000\n"
            "\treverse_proxy app:8000\n}\n")


def peer_sites_command(old_base: str, new_suffix: str, out: str) -> str:
    """Copy every peer site on old_base into `out`, renamed onto new_suffix. Doormat's own files are skipped."""
    return (f"for f in {SITES}/*.caddy; do case \"$f\" in */doormat*.caddy) ;; "
            f"*) awk -v old='.{old_base}' -v new='.{new_suffix}' '{PEER_AWK}' \"$f\";; esac; done > {out}.tmp "
            f"&& mv {out}.tmp {out}")


def apply_with_rollback(*files: str) -> str:
    """Validate the whole Caddy config; on failure remove what this phase wrote so the live config is untouched."""
    return (f"{VALIDATE} || {{ rm -f {' '.join(files)}; echo 'Caddy rejected the new sites; they were removed "
            f"and the running config is unchanged.'; exit 1; }}; {RELOAD}")


class DoormatProtocol:
    def __init__(self, path: Path | None = None, transport: httpx.AsyncBaseTransport | None = None,
                 resolver=None, config_store=None, instance_id: str | None = None):
        self.path = path or (_DATA_DIR / "doormat.json")
        self.transport = transport
        self.resolve = resolver or self._resolve
        self._store = config_store
        self.instance_id = instance_id or INSTANCE_ID

    # ── state ──────────────────────────────────────────────────────────────

    def load(self) -> dict:
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            state = {}
        for key, empty in (("phase", ""), ("target", ""), ("previous", ""), ("staged_at", ""),
                           ("cutover_at", ""), ("history", []), ("peers", []), ("peer_base", ""),
                           ("webhooks_before", {}), ("spare", None), ("detail", "")):
            state.setdefault(key, empty)
        return state

    def save(self, state: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def _clear_move(self, state: dict, detail: str = "") -> None:
        state.update(phase="", target="", previous="", staged_at="", cutover_at="", redirects=[],
                     peers=[], peer_base="", webhooks_before={}, detail=detail)

    def current_domain(self) -> str:
        return next((host for host in (_host(getattr(settings, _redirect_key(p), "")) for p in PROVIDERS)
                     if host and host not in {"localhost", "127.0.0.1"}), "")

    @staticmethod
    def providers_on(*domains: str) -> list[str]:
        """Providers whose live redirect URI is on one of these domains: the ones this move carries."""
        wanted = {d for d in domains if d}
        return [p for p in PROVIDERS if _host(getattr(settings, _redirect_key(p), "")) in wanted]

    async def _save_redirects(self, domain: str, providers: list[str]) -> dict[str, str]:
        values = {_redirect_key(p): f"https://{domain}{_callback(p)}" for p in providers}
        if values:
            revision = (await asyncio.to_thread(self.store.read))["revision"]
            await asyncio.to_thread(self.store.save, revision, values, f"doormat-{uuid.uuid4().hex}")
        return values

    @property
    def store(self):
        if self._store is None:
            from app.services.config_store import ConfigStore
            self._store = ConfigStore()
        return self._store

    # ── probes ─────────────────────────────────────────────────────────────

    @staticmethod
    async def _resolve(name: str) -> set[str]:
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(name, 443, type=socket.SOCK_STREAM)
        except OSError:
            return set()
        return {info[4][0] for info in infos}

    async def probe(self, host: str) -> dict:
        """Where `host` points and whether it reaches this very process."""
        result = {"host": host, "addresses": [], "serving": False, "reason": ""}
        if not host:
            result["reason"] = "no hostname"
            return result
        addresses = await self.resolve(host)
        result["addresses"] = sorted(addresses)
        if not addresses:
            result["reason"] = "does not resolve"
            return result
        try:
            async with httpx.AsyncClient(timeout=10.0, transport=self.transport) as client:
                resp = await client.get(f"https://{host}/health/live")
        except httpx.HTTPError as error:
            result["reason"] = f"unreachable ({type(error).__name__})"
            return result
        if resp.status_code != 200:
            result["reason"] = f"answers HTTP {resp.status_code}"
            return result
        try:
            seen = resp.json().get("instance_id")
        except (ValueError, AttributeError):
            seen = None
        if seen != self.instance_id:
            result["reason"] = "another server answers (parked, proxied elsewhere, or a different deployment)"
            return result
        result["serving"] = True
        return result

    async def serving(self, domain: str) -> bool:
        return (await self.probe(domain))["serving"]

    async def peer_probe(self, host: str) -> dict:
        """Peers are other applications: any HTTPS answer with a valid certificate counts."""
        try:
            async with httpx.AsyncClient(timeout=10.0, transport=self.transport) as client:
                resp = await client.get(f"https://{host}/")
            return {"host": host, "serving": True, "reason": f"HTTP {resp.status_code}"}
        except httpx.HTTPError as error:
            return {"host": host, "serving": False, "reason": f"unreachable ({type(error).__name__})"}

    async def proven_addresses(self, state: dict) -> set[str]:
        """Addresses of hostnames that demonstrably reach this process right now."""
        hosts = [h for h in {self.current_domain(), (state.get("spare") or {}).get("host", "")} if h]
        probes = await asyncio.gather(*(self.probe(h) for h in hosts))
        return {a for p in probes if p["serving"] for a in p["addresses"]}

    async def registration(self, domain: str, state: dict | None = None) -> dict:
        """The registry's view of the domain (RDAP): expiry and status. Cached for six hours."""
        empty = {"known": False, "domain": "", "expires_at": "", "days_left": None, "status": [], "error": ""}
        if not domain:
            return {**empty, "error": "no current domain"}
        state = state if state is not None else self.load()
        cached = state.get("rdap") or {}
        try:
            fresh = (cached.get("for") == domain and datetime.now(timezone.utc)
                     - datetime.fromisoformat(cached["checked_at"]) < RDAP_TTL)
        except (KeyError, ValueError):
            fresh = False
        if fresh:
            return self._with_days(cached["result"])
        labels = domain.split(".")
        result = {**empty, "error": "the registry has no record of it"}
        async with httpx.AsyncClient(timeout=10.0, transport=self.transport, follow_redirects=True) as client:
            for size in (2, 3):
                if len(labels) < size:
                    break
                name = ".".join(labels[-size:])
                try:
                    resp = await client.get(f"{RDAP}{name}", headers={"Accept": "application/rdap+json"})
                except httpx.HTTPError as error:
                    result = {**empty, "domain": name, "error": f"RDAP unreachable ({type(error).__name__})"}
                    break
                if resp.status_code == 404:
                    continue
                try:
                    body = resp.json()
                except ValueError:
                    result = {**empty, "domain": name, "error": f"RDAP answered HTTP {resp.status_code}"}
                    break
                expires = next((e.get("eventDate", "") for e in body.get("events", [])
                                if e.get("eventAction") == "expiration"), "")
                result = {**empty, "known": True, "domain": name, "expires_at": expires,
                          "status": [str(s).lower() for s in body.get("status", [])]}
                break
        state["rdap"] = {"for": domain, "checked_at": _now(), "result": result}
        self.save(state)
        return self._with_days(result)

    @staticmethod
    def _with_days(result: dict) -> dict:
        result = dict(result)
        try:
            expires = datetime.fromisoformat(result["expires_at"].replace("Z", "+00:00"))
            result["days_left"] = (expires - datetime.now(timezone.utc)).days
        except (KeyError, ValueError, AttributeError):
            result["days_left"] = None
        return result

    def _bots(self) -> dict[str, str]:
        try:
            bots = json.loads(settings.telegram_bot_tokens or "{}")
        except ValueError:
            bots = {}
        return {agent: token for agent, token in bots.items() if isinstance(token, str) and token}

    async def webhooks(self) -> list[dict]:
        """Each bot's live webhook: where it points, what is queued, and Telegram's last delivery error."""
        rows = []
        async with httpx.AsyncClient(timeout=15.0, transport=self.transport) as client:
            for agent, token in self._bots().items():
                try:
                    info = (await client.get(f"https://api.telegram.org/bot{token}/getWebhookInfo")).json()
                    info = info.get("result") or {}
                    rows.append({"agent": agent, "url": info.get("url", ""), "host": _host(info.get("url", "")),
                                 "pending": info.get("pending_update_count", 0),
                                 "last_error": info.get("last_error_message", ""), "ok": True})
                except (httpx.HTTPError, ValueError, AttributeError):
                    rows.append({"agent": agent, "url": "", "host": "", "pending": 0,
                                 "last_error": "Telegram unreachable", "ok": False})
        return rows

    async def _repoint_webhooks(self, domain: str, only_from: set[str] | None = None,
                                urls: dict[str, str] | None = None) -> list[dict]:
        """Point every bot (or only those now on `only_from` hosts) at `domain`, keeping allowed_updates
        and the secret, then read the webhook back. `urls` overrides the destination per agent."""
        results = []
        async with httpx.AsyncClient(timeout=15.0, transport=self.transport) as client:
            for agent, token in self._bots().items():
                api = f"https://api.telegram.org/bot{token}"
                url = (urls or {}).get(agent) or f"https://{domain}/telegram/webhook/{agent}"
                try:
                    info = (await client.get(f"{api}/getWebhookInfo")).json().get("result") or {}
                    if only_from is not None and _host(info.get("url", "")) not in only_from:
                        results.append({"agent": agent, "ok": True, "skipped": True, "url": info.get("url", "")})
                        continue
                    body = {"url": url, "secret_token": settings.telegram_webhook_secret}
                    if info.get("allowed_updates"):
                        body["allowed_updates"] = info["allowed_updates"]
                    resp = await client.post(f"{api}/setWebhook", json=body)
                    ok = resp.status_code == 200 and resp.json().get("ok") is True
                    if ok:
                        after = (await client.get(f"{api}/getWebhookInfo")).json().get("result") or {}
                        ok = after.get("url", url) == url
                except (httpx.HTTPError, ValueError, AttributeError):
                    ok = False
                results.append({"agent": agent, "ok": ok, "url": url})
        return results

    async def _record_webhooks(self, state: dict) -> None:
        """Remember where every bot pointed before the first repoint, so abort restores exactly that."""
        if state.get("webhooks_before"):
            return
        state["webhooks_before"] = {row["agent"]: row["url"] for row in await self.webhooks() if row["ok"] and row["url"]}

    # ── what the owner must do ─────────────────────────────────────────────

    def checklist(self, target: str, previous: str, peers: list[str] | None = None, peer_base: str = "") -> list[dict]:
        peers = peers or []
        peer_base = peer_base or base_domain(target)
        items = [{"provider": "DNS", "where": "Your DNS provider",
                  "field": f"A record for {target}",
                  "value": "this server's public IP (stage names it when the record is missing or wrong)",
                  "note": "Must exist before stage. Keep the old record until retire."}]
        if peers:
            items.append({"provider": "DNS", "where": "Your DNS provider",
                          "field": f"A record for *.{peer_base} (or one per peer)",
                          "value": "the same IP, covering " + ", ".join(f"{p}.{peer_base}" for p in peers),
                          "note": "Peers keep their own names under the new base domain."})
        for provider in self.providers_on(previous, target):
            label, where = PROVIDERS[provider]
            items.append({"provider": label, "where": where, "field": "Add redirect URI",
                          "value": f"https://{target}{_callback(provider)}",
                          "note": "ADD it, do not replace. The old URI keeps sign-in working until retire."})
        if "hisar" in peers:
            items.append({"provider": "Google (H.I.S.A.R.)", "where": PROVIDERS["google"][1] + " (Hisar's Drive client)",
                          "field": "Add redirect URI", "value": f"https://hisar.{peer_base}{HISAR_REDIRECT_PATH}",
                          "note": "ADD it. Retire switches Hisar's own configuration to it."})
        items.append({"provider": "Clients", "where": "Heartbreaker, Striker and SPEDA GO > Settings > Server",
                      "field": "Server address", "value": f"https://{target}",
                      "note": "Switch after cutover. Both addresses work until retire."})
        if previous:
            items.append({"provider": "Cleanup", "where": "Google, Notion, Microsoft, DNS",
                          "field": "Remove the old redirect URIs and DNS records", "value": previous,
                          "note": "Only after retire. A stale redirect URI on a domain you no longer own is someone "
                                  "else's login button."})
        return items

    # ── status and watch ───────────────────────────────────────────────────

    async def status(self) -> dict:
        state = self.load()
        target, spare = state.get("target", ""), state.get("spare") or None
        current = self.current_domain()
        peer_base = state.get("peer_base", "")
        peer_hosts = [f"{p}.{peer_base}" for p in state.get("peers", [])] if target else []
        busy = bool(state.get("phase") or spare)
        current_probe, target_probe, spare_probe, registration, hooks, *peer_probes = await asyncio.gather(
            self.probe(current), self.probe(target) if target else _none(),
            self.probe(spare["host"]) if spare else _none(), self.registration(current, state),
            self.webhooks() if busy else _list(), *(self.peer_probe(h) for h in peer_hosts))
        restart_pending = bool(state.get("phase") == "cutover" and current != target)
        level, reasons = self._level(state, current, current_probe, registration, restart_pending)
        return {"enabled": True, "phase": state.get("phase", ""), "target": target,
                "previous": state.get("previous", ""), "staged_at": state.get("staged_at", ""),
                "cutover_at": state.get("cutover_at", ""), "current_domain": current,
                "current_probe": current_probe, "target_probe": target_probe,
                "target_serving": target_probe["serving"] if target_probe else None,
                "restart_pending": restart_pending, "peers": peer_probes,
                "spare_key": ({**spare, "serving": spare_probe["serving"], "reason": spare_probe["reason"]}
                              if spare else None),
                "registration": registration, "telegram": hooks, "level": level, "reasons": reasons,
                "checklist": (self.checklist(target, state.get("previous", ""), state.get("peers"), peer_base)
                              if target else []),
                "history": state.get("history", [])[-5:], "detail": state.get("detail", "")}

    def _level(self, state, current, current_probe, registration, restart_pending) -> tuple[str, list[str]]:
        critical, watch = [], []
        if not current:
            watch.append("No current domain is configured, so nothing can be checked.")
        elif not current_probe["serving"]:
            critical.append(f"{current} does not reach this server: {current_probe['reason']}"
                            + (f" (resolves to {', '.join(current_probe['addresses'])})"
                               if current_probe["addresses"] else "") + ".")
        days = registration.get("days_left")
        losing = sorted(LOSING & set(registration.get("status", [])))
        if losing:
            critical.append(f"The registry marks {registration['domain']} as {', '.join(losing)}.")
        if days is not None and days < 0:
            critical.append(f"{registration['domain']} expired {-days} days ago.")
        elif days is not None and days < EXPIRY_WATCH_DAYS:
            watch.append(f"{registration['domain']} expires in {days} days ({registration['expires_at'][:10]}).")
        spare = state.get("spare")
        if spare and spare.get("active"):
            watch.append(f"Telegram runs on the Spare Key ({spare['host']}). Return it once the domain is back.")
        elif spare:
            watch.append(f"The Spare Key site {spare['host']} is open but not in use.")
        if restart_pending:
            watch.append("Cutover is saved but the app has not restarted, so OAuth still uses the old domain.")
        try:
            if state.get("phase") and datetime.now(timezone.utc) - datetime.fromisoformat(
                    state.get("cutover_at") or state.get("staged_at")) > timedelta(days=STALE_MOVE_DAYS):
                watch.append(f"The move to {state['target']} has been in phase '{state['phase']}' for over "
                             f"{STALE_MOVE_DAYS} days.")
        except ValueError:
            pass
        reasons = critical + watch
        return ("critical" if critical else "watch" if watch else "healthy"), reasons

    async def scan(self) -> dict:
        """The n8n watch: the level and why. Orion is woken only when the level changes."""
        state = self.load()
        current = self.current_domain()
        current_probe, registration = await asyncio.gather(self.probe(current), self.registration(current, state))
        restart_pending = bool(state.get("phase") == "cutover" and current != state.get("target"))
        level, reasons = self._level(state, current, current_probe, registration, restart_pending)
        previous = state.get("last_level", "")
        state["last_level"] = level
        self.save(state)
        return {"level": level, "changed": bool(previous) and previous != level, "previous": previous,
                "reasons": reasons, "current_domain": current, "registration": registration,
                "checked_at": _now()}

    # ── move phases ────────────────────────────────────────────────────────

    async def stage(self, domain: str, force: bool = False, peers: list[str] | None = None,
                    peer_base: str = "") -> dict:
        domain = _clean(domain)
        if not HOSTNAME.match(domain):
            raise Refusal(f"'{domain}' is not a valid hostname. Pass the domain exactly as the owner gave it.")
        peers = sorted({_clean(p) for p in (peers or [])})
        if bad := [p for p in peers if not LABEL.match(p)]:
            raise Refusal(f"Peer names are single labels such as 'hisar' or 'n8n', not {', '.join(bad)}.")
        peer_base = _clean(peer_base) or base_domain(domain)
        if not HOSTNAME.match(peer_base):
            raise Refusal(f"'{peer_base}' is not a valid base domain for the peers.")
        state = self.load()
        if state.get("phase") and state.get("target") != domain:
            raise Refusal(f"A move to {state['target']} is already in phase '{state['phase']}'. Abort or finish it first.")
        if state.get("phase") == "cutover":
            raise Refusal(f"The move to {domain} is already past cutover. Retire or abort it.")
        current = self.current_domain()
        if domain == current:
            raise Refusal(f"{domain} is already the current domain.")
        proven, there = await self.proven_addresses(state), await self.resolve(domain)
        if not force:
            if not proven:
                raise Refusal(f"No hostname reaches this server right now ({current or 'no current domain'} does not), "
                              "so I cannot confirm where the new name points. Open the Spare Key with the server's "
                              "public IP first (action=spare_key_open, then confirm it serves), and stage again.")
            if not there or not (proven & there):
                raise Refusal(f"{domain} does not resolve to this server yet. Create an A record for {domain} "
                              f"pointing at {', '.join(sorted(proven))} and wait for DNS, then stage again. "
                              "Use force only when a proxy such as Cloudflare sits in front.")
        old_base = base_domain(current) if current else ""
        state.update(phase="staged", target=domain, previous=current, staged_at=_now(), cutover_at="",
                     peers=peers, peer_base=peer_base, detail="")
        self.save(state)
        steps = [f"mkdir -p {SITES} && cat > {SITE_FILE} <<'EOF'\n{site_block(domain)}EOF"]
        if old_base and old_base != peer_base:
            steps.append(peer_sites_command(old_base, peer_base, PEERS_FILE))
        steps.append(apply_with_rollback(SITE_FILE, PEERS_FILE))
        return {"ok": True, "phase": "staged", "target": domain, "previous": current, "peer_base": peer_base,
                "host_steps": steps,
                "then": "Run the host steps with system_ops in order, wait a minute for the certificates, then call "
                        "status: target_probe.serving must be true (it proves the name reaches this server, not just "
                        "that something answers) and each peer should serve. Then give the owner the checklist.",
                "checklist": self.checklist(domain, current, peers, peer_base)}

    async def cutover(self) -> dict:
        state = self.load()
        if state.get("phase") != "staged":
            raise Refusal("Cutover needs a staged move. Stage the new domain first.")
        target = state["target"]
        probe = await self.probe(target)
        if not probe["serving"]:
            raise Refusal(f"https://{target} does not reach this server yet ({probe['reason']}). "
                          "Run the stage host steps and check the certificate.")
        await self._record_webhooks(state)
        providers = self.providers_on(state["previous"])
        values = await self._save_redirects(target, providers)
        webhooks = await self._repoint_webhooks(target)
        failed = [w["agent"] for w in webhooks if not w["ok"]]
        if state.get("spare"):
            state["spare"]["active"] = False  # Telegram now follows the move, not the spare name.
        state.update(phase="cutover", cutover_at=_now(), redirects=providers,
                     detail=f"Telegram webhooks did not repoint for: {', '.join(failed)}." if failed else "")
        self.save(state)
        return {"ok": True, "phase": "cutover", "oauth_redirects": values, "telegram_webhooks": webhooks,
                "then": "OAuth redirects load at startup: restart the app with "
                        "system_ops(action='restart_service', service='app'), and write your report to the owner "
                        "in the same message. Then the owner switches the clients and tests the new address."
                        + (" Some bots did not repoint; check status.telegram and report them before retire."
                           if failed else "")}

    async def retire(self) -> dict:
        state = self.load()
        if state.get("phase") != "cutover":
            raise Refusal("Retire comes after cutover.")
        target, previous = state["target"], state["previous"]
        probe = await self.probe(target)
        if not probe["serving"]:
            raise Refusal(f"https://{target} does not reach this server ({probe['reason']}). Do not retire the old domain.")
        if self.current_domain() != target:
            raise Refusal("The cutover settings are saved but the app has not restarted yet.")
        old_base, new_base = (base_domain(previous) if previous else ""), state.get("peer_base") or base_domain(target)
        move_peers = bool(old_base and old_base != new_base)
        old_re = re.escape(f".{old_base}")
        rename = f"sed -i -E 's/^([a-z0-9.-]+){old_re} [{{]$/\\1.{new_base} {{/'"
        sites = "/tmp/doormat-sites"
        backup = f"{RETIRED}/{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"
        # The single-file Caddyfile bind mount cannot be edited live, so the main site moves by
        # recreating Caddy with DOMAIN set. Validate the finished set first, in a throwaway container.
        prepare = (f"rm -rf {sites} && cp -a {SITES} {sites} && rm -f {sites}/doormat.caddy {sites}/doormat-peers.caddy "
                   + (f"&& for f in {sites}/*.caddy; do case \"$f\" in */doormat*.caddy) ;; *) {rename} \"$f\";; esac; done "
                      if move_peers else "")
                   + f"&& docker run --rm -e DOMAIN={target} -v {SPEDA}/Caddyfile:/etc/caddy/Caddyfile:ro "
                   f"-v {sites}:/etc/caddy/sites:ro caddy:2-alpine caddy validate --config /etc/caddy/Caddyfile "
                   "--adapter caddyfile")
        host_steps = [prepare,
                      f"mkdir -p {backup} && cp -a {SITES} {backup}/caddy-sites && cp -a {IGOR_ENV} {backup}/igor.env "
                      f"&& {{ [ ! -f {HISAR_ENV} ] || cp -a {HISAR_ENV} {backup}/hisar.env; }}",
                      f"sed -i 's/^DOMAIN=.*/DOMAIN={target}/' {IGOR_ENV}"]
        if move_peers:
            host_steps += [
                f"for f in {SITES}/*.caddy; do case \"$f\" in */doormat*.caddy) ;; *) {rename} \"$f\";; esac; done",
                f"sed -i -E 's/^(N8N_DOMAIN=[a-z0-9.-]+){old_re}$/\\1.{new_base}/' {IGOR_ENV}",
                f"[ ! -f {HISAR_ENV} ] || sed -i -E 's/{old_re}([/:]|$)/.{new_base}\\1/g' {HISAR_ENV}",
            ]
        recreate = [f"cd {SPEDA} && rm -f {SITE_FILE} {PEERS_FILE}"]
        spare = state.get("spare")
        if spare:
            recreate[0] += f" {SPARE_FILE}"
        n8n_env = (f"N8N_DOMAIN=$(grep -E '^N8N_DOMAIN=' {IGOR_ENV} | cut -d= -f2-) && "
                   "N8N_PUBLIC_URL=${N8N_DOMAIN:+https://$N8N_DOMAIN/} && export N8N_DOMAIN N8N_PUBLIC_URL && ")
        recreate.append(f"cd {SPEDA} && {n8n_env}DOMAIN={target} docker compose --profile domain up -d --no-deps "
                        "--force-recreate caddy")
        recreate.append(f"sleep 20; curl -fsS https://{target}/health/live")
        peer_steps = []
        if move_peers:
            peer_steps = [
                f"cd {SPEDA} && {n8n_env}docker compose up -d --no-deps --force-recreate n8n",
                f"[ ! -f {HISAR_ENV} ] || (cd {SPEDA} && docker compose --profile hisar up -d --no-deps "
                "--force-recreate hisar)",
            ]
        state["history"] = [*state.get("history", []), {"from": previous, "to": target, "retired_at": _now()}][-10:]
        if spare:
            state["spare"] = None
        self._clear_move(state)
        self.save(state)
        return {"ok": True, "phase": "retired", "from": previous, "to": target,
                "host_steps": host_steps + recreate, "peer_steps": peer_steps,
                "if_failed": (f"If validation fails, stop and report; nothing has changed yet. If Caddy does not come "
                              f"back: restore {backup}/caddy-sites over {SITES} and {backup}/igor.env over {IGOR_ENV}"
                              + (f" (and {backup}/hisar.env over {HISAR_ENV})" if move_peers else "")
                              + f", then cd {SPEDA} && DOMAIN={previous} docker compose --profile domain up -d "
                              "--no-deps --force-recreate caddy."),
                "then": "Run host_steps in order and confirm the last one prints the health answer. Then run "
                        "peer_steps (they recreate n8n and Hisar so they publish their new names). Remind the owner "
                        "to remove the old redirect URIs and DNS records."
                        + (" The Spare Key was closed with the move." if spare else "")}

    async def abort(self) -> dict:
        state = self.load()
        phase, target, previous = state.get("phase"), state.get("target"), state.get("previous")
        if not phase:
            raise Refusal("No move is in progress.")
        result = {"ok": True, "aborted": phase, "host_steps": [
            f"rm -f {SITE_FILE} {PEERS_FILE} && {RELOAD}"]}
        if phase == "cutover" and previous:
            values = await self._save_redirects(previous, state.get("redirects", ["google", "notion"]))
            before = state.get("webhooks_before") or {}
            hooks = await self._repoint_webhooks(previous, urls=before)
            result.update(oauth_redirects=values, telegram_webhooks=hooks,
                          then="Run the host step, then restart the app so the old OAuth redirects load. Telegram "
                               "went back to exactly where each bot pointed before cutover.")
        self._clear_move(state, detail=f"Aborted move to {target}.")
        self.save(state)
        return result

    # ── Spare Key ──────────────────────────────────────────────────────────

    async def spare_key_open(self, address: str) -> dict:
        try:
            ip = ipaddress.ip_address((address or "").strip())
        except ValueError:
            raise Refusal(f"'{address}' is not an IP address. Give the server's public IPv4 or IPv6 address.") from None
        if not ip.is_global:
            raise Refusal(f"{ip} is not a public address; the spare name must resolve from the internet.")
        state = self.load()
        spare = state.get("spare")
        if spare and spare.get("address") != str(ip):
            raise Refusal(f"The Spare Key is already open on {spare['host']}. Return it first.")
        current = self.current_domain()
        suffix = spare_suffix(str(ip))
        host = f"{first_label(current) if current else 'speda'}.{suffix}"
        if not spare:
            state["spare"] = {"host": host, "address": str(ip), "suffix": suffix, "opened_at": _now(), "active": False}
            self.save(state)
        steps = [f"mkdir -p {SITES} && cat > {SPARE_FILE}.main <<'EOF'\n{site_block(host)}EOF"]
        if current:
            steps.append(peer_sites_command(base_domain(current), suffix, f"{SPARE_FILE}.peers"))
        else:
            steps.append(f": > {SPARE_FILE}.peers")
        steps.append(f"cat {SPARE_FILE}.main {SPARE_FILE}.peers > {SPARE_FILE} && rm -f {SPARE_FILE}.main "
                     f"{SPARE_FILE}.peers && {apply_with_rollback(SPARE_FILE)}")
        return {"ok": True, "spare_key": state["spare"], "host_steps": steps,
                "then": f"Run the host steps with system_ops, wait a minute for the certificates, then call status: "
                        f"spare_key.serving must be true. Then the owner can point the clients at https://{host} and "
                        "you may call spare_key_use to move Telegram there. OAuth sign-in for new connections stays "
                        "on the real domain; existing connections keep working."}

    async def spare_key_use(self) -> dict:
        state = self.load()
        spare = state.get("spare")
        if not spare:
            raise Refusal("The Spare Key is not open. Call spare_key_open with the server's public IP first.")
        if state.get("phase") == "cutover":
            raise Refusal(f"Telegram already follows the move to {state['target']}. Finish or abort that first.")
        probe = await self.probe(spare["host"])
        if not probe["serving"]:
            raise Refusal(f"https://{spare['host']} does not reach this server yet ({probe['reason']}).")
        if not spare.get("webhooks_before"):
            spare["webhooks_before"] = {row["agent"]: row["url"] for row in await self.webhooks()
                                        if row["ok"] and row["url"]}
        hooks = await self._repoint_webhooks(spare["host"])
        spare.update(active=True, used_at=_now())
        state["spare"] = spare
        self.save(state)
        failed = [w["agent"] for w in hooks if not w["ok"]]
        return {"ok": not failed, "spare_key": spare, "telegram_webhooks": hooks,
                "then": f"Tell the owner the server answers on https://{spare['host']} and Telegram is on it."
                        + (f" These bots did not move: {', '.join(failed)}." if failed else "")}

    async def spare_key_return(self) -> dict:
        state = self.load()
        spare = state.get("spare")
        if not spare:
            raise Refusal("The Spare Key is not open.")
        home = state["target"] if state.get("phase") == "cutover" else self.current_domain()
        result = {"ok": True, "host_steps": [f"rm -f {SPARE_FILE} && {RELOAD}"]}
        if spare.get("active"):
            probe = await self.probe(home)
            if not probe["serving"]:
                raise Refusal(f"{home or 'The domain'} does not reach this server yet ({probe['reason']}). Returning "
                              "the key now would leave Telegram pointing at a dead address.")
            hooks = await self._repoint_webhooks(home, only_from={spare["host"]})
            result["telegram_webhooks"] = hooks
            if failed := [w["agent"] for w in hooks if not w["ok"]]:
                spare["detail"] = f"Did not return: {', '.join(failed)}."
                state["spare"] = spare
                self.save(state)
                raise Refusal(f"These bots did not move back to {home}: {', '.join(failed)}. The key stays open; retry.")
        state["spare"] = None
        self.save(state)
        result["then"] = (f"Run the host step to close the spare site. Tell the owner to switch the clients back to "
                          f"https://{home}.")
        return result


async def _none():
    return None


async def _list():
    return []
