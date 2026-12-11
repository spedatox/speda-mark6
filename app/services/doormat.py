"""DOORMAT PROTOCOL: moving the server to a new domain without a moment where neither works.

The old door stays open until the new one is proven. Phases:

  stage    - the new hostname resolves to this server; Caddy serves it alongside the
             old one (host steps for Orion). Nothing else changes.
  cutover  - every OAuth redirect on the old domain (Google, Notion, Microsoft)
             moves to the new hostname (managed configuration, read at
             startup) and every Telegram bot's webhook is
             repointed (live). Both hostnames still serve, so this is recoverable.
  retire   - Caddy's main site becomes the new hostname and the old one stops
             serving (host steps for Orion). Only after the owner confirms
             everything works on the new address.
  abort    - undoes stage or cutover.

Host-side changes are returned as exact commands for Orion to run with
system_ops; this module never edits host files itself. The owner's own steps
(Google Cloud console, Notion integration, DNS, the clients' server address)
come back as a checklist with the exact values to paste.

State lives in $SPEDA_DATA_DIR/doormat.json.
"""

import asyncio
import json
import re
import socket
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx

from app.config import _DATA_DIR, settings

HOSTNAME = re.compile(r"^(?=.{4,253}$)(?!-)([a-z0-9-]{1,63}(?<!-)\.)+[a-z]{2,63}$")
SITE_FILE = "/opt/speda/caddy-sites/doormat.caddy"
CADDY = "speda-caddy-1"
# Every OAuth provider whose redirect URI points at the current domain moves with it.
PROVIDERS = {
    "google": ("Google", "Google Cloud Console > APIs & Services > Credentials > OAuth client > Authorized redirect URIs"),
    "notion": ("Notion", "Notion > My integrations > the SPEDA integration > OAuth > Redirect URIs"),
    "microsoft": ("Microsoft", "Azure portal > App registrations > the SPEDA app > Authentication > Redirect URIs"),
}


def _redirect_key(provider: str) -> str:
    return f"{provider}_oauth_redirect"


def _callback(provider: str) -> str:
    return f"/oauth/{provider}/callback"


class Refusal(Exception):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def site_block(domain: str) -> str:
    # Same routes as the main {$DOMAIN} block in /opt/speda/Caddyfile, without its watchdog access log.
    return (f"{domain} {{\n"
            "\t@solus_api path /solus/api/v1/*\n"
            "\trequest_body @solus_api {\n\t\tmax_size 2MB\n\t}\n"
            "\treverse_proxy @solus_api solus-app:8000\n"
            "\treverse_proxy app:8000\n}\n")


class DoormatProtocol:
    def __init__(self, path: Path | None = None, transport: httpx.AsyncBaseTransport | None = None,
                 resolver=None, config_store=None):
        self.path = path or (_DATA_DIR / "doormat.json")
        self.transport = transport
        self.resolve = resolver or self._resolve
        self._store = config_store

    # ── state ──────────────────────────────────────────────────────────────

    def load(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return {"phase": "", "target": "", "previous": "", "staged_at": "", "cutover_at": "", "history": []}

    def save(self, state: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def current_domain(self) -> str:
        return next((host for host in (_host(getattr(settings, _redirect_key(p), "")) for p in PROVIDERS) if host), "")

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

    async def serving(self, domain: str) -> bool:
        try:
            async with httpx.AsyncClient(timeout=10.0, transport=self.transport) as client:
                resp = await client.get(f"https://{domain}/health/live")
            return resp.status_code == 200
        except httpx.HTTPError:
            return False

    def _bots(self) -> dict[str, str]:
        try:
            bots = json.loads(settings.telegram_bot_tokens or "{}")
        except ValueError:
            bots = {}
        return {agent: token for agent, token in bots.items() if isinstance(token, str) and token}

    async def _repoint_webhooks(self, domain: str) -> list[dict]:
        results = []
        async with httpx.AsyncClient(timeout=15.0, transport=self.transport) as client:
            for agent, token in self._bots().items():
                api = f"https://api.telegram.org/bot{token}"
                body = {"url": f"https://{domain}/telegram/webhook/{agent}",
                        "secret_token": settings.telegram_webhook_secret}
                try:
                    info = (await client.get(f"{api}/getWebhookInfo")).json().get("result") or {}
                    if info.get("allowed_updates"):
                        body["allowed_updates"] = info["allowed_updates"]
                    resp = await client.post(f"{api}/setWebhook", json=body)
                    ok = resp.status_code == 200 and resp.json().get("ok") is True
                except (httpx.HTTPError, ValueError):
                    ok = False
                results.append({"agent": agent, "ok": ok})
        return results

    # ── what the owner must do ─────────────────────────────────────────────

    def checklist(self, target: str, previous: str) -> list[dict]:
        items = [{"provider": "DNS", "where": "Your DNS provider",
                  "field": f"A record for {target}", "value": "the same IP as " + (previous or "the current domain"),
                  "note": "Must exist before stage. Keep the old record until retire."}]
        for provider in self.providers_on(previous, target):
            label, where = PROVIDERS[provider]
            items.append({"provider": label, "where": where, "field": "Add redirect URI",
                          "value": f"https://{target}{_callback(provider)}",
                          "note": "ADD it, do not replace. The old URI keeps sign-in working until retire."})
        items.append({"provider": "Clients", "where": "Heartbreaker, Striker and SPEDA GO > Settings > Server",
                      "field": "Server address", "value": f"https://{target}",
                      "note": "Switch after cutover. Both addresses work until retire."})
        if previous:
            items.append({"provider": "Cleanup", "where": "Google, Notion, DNS",
                          "field": "Remove the old redirect URIs and DNS record", "value": previous,
                          "note": "Only after retire. A stale redirect URI on a domain you no longer own is someone else's login button. "
                                  "Remove only this hostname's record: sibling hosts on the same base domain (n8n, H.I.S.A.R., "
                                  "Onyx, Yanki) are not moved by Doormat and still need theirs."})
        return items

    # ── phases ─────────────────────────────────────────────────────────────

    async def status(self) -> dict:
        state = self.load()
        target = state.get("target", "")
        restart_pending = bool(state.get("phase") == "cutover" and self.current_domain() != target)
        return {"enabled": True, "phase": state.get("phase", ""), "target": target,
                "previous": state.get("previous", ""), "staged_at": state.get("staged_at", ""),
                "cutover_at": state.get("cutover_at", ""), "current_domain": self.current_domain(),
                "target_serving": (await self.serving(target)) if target else None,
                "restart_pending": restart_pending,
                "checklist": self.checklist(target, state.get("previous", "")) if target else [],
                "detail": state.get("detail", "")}

    async def stage(self, domain: str, force: bool = False) -> dict:
        domain = (domain or "").strip().lower().rstrip(".")
        if not HOSTNAME.match(domain):
            raise Refusal(f"'{domain}' is not a valid hostname. Pass the domain exactly as the owner gave it.")
        state = self.load()
        if state.get("phase") and state.get("target") != domain:
            raise Refusal(f"A move to {state['target']} is already in phase '{state['phase']}'. Abort or finish it first.")
        current = self.current_domain()
        if domain == current:
            raise Refusal(f"{domain} is already the current domain.")
        here, there = await self.resolve(current), await self.resolve(domain)
        if not force and (not there or not (here & there)):
            raise Refusal(f"{domain} does not resolve to this server yet. Create an A record for {domain} "
                          f"pointing at {', '.join(sorted(here)) or 'this server'} and wait for DNS, then stage again. "
                          "Use force only when a proxy such as Cloudflare sits in front.")
        state.update(phase="staged", target=domain, previous=current, staged_at=_now(), cutover_at="", detail="")
        self.save(state)
        return {"ok": True, "phase": "staged", "target": domain, "previous": current,
                "host_steps": [
                    f"cat > {SITE_FILE} <<'EOF'\n{site_block(domain)}EOF",
                    f"docker exec {CADDY} caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile",
                ],
                "then": "Run the host steps with system_ops, wait a minute for the certificate, then call status "
                        "and confirm target_serving is true before giving the owner the checklist.",
                "checklist": self.checklist(domain, current)}

    async def cutover(self) -> dict:
        state = self.load()
        if state.get("phase") != "staged":
            raise Refusal("Cutover needs a staged move. Stage the new domain first.")
        target = state["target"]
        if not await self.serving(target):
            raise Refusal(f"https://{target} is not serving yet. Run the stage host steps and check the certificate.")
        providers = self.providers_on(state["previous"])
        values = await self._save_redirects(target, providers)
        webhooks = await self._repoint_webhooks(target)
        state.update(phase="cutover", cutover_at=_now(), redirects=providers,
                     detail="" if all(w["ok"] for w in webhooks) else "Some Telegram webhooks did not repoint.")
        self.save(state)
        return {"ok": True, "phase": "cutover", "oauth_redirects": values, "telegram_webhooks": webhooks,
                "then": "OAuth redirects load at startup: restart the app with "
                        "system_ops(action='restart_service', service='app'), and write your report to the owner "
                        "in the same message. Then the owner switches the clients and tests the new address."}

    async def retire(self) -> dict:
        state = self.load()
        if state.get("phase") != "cutover":
            raise Refusal("Retire comes after cutover.")
        target, previous = state["target"], state["previous"]
        if not await self.serving(target):
            raise Refusal(f"https://{target} is not serving. Do not retire the old domain.")
        if self.current_domain() != target:
            raise Refusal("The cutover settings are saved but the app has not restarted yet.")
        # The single-file Caddyfile bind mount cannot be edited live, so the main site moves by
        # recreating Caddy with DOMAIN set. Validate first; restore on failure.
        sites = "/tmp/doormat-sites"
        host_steps = [
            f"rm -rf {sites} && cp -a /opt/speda/caddy-sites {sites} && rm -f {sites}/doormat.caddy && "
            f"docker run --rm -e DOMAIN={target} -v /opt/speda/Caddyfile:/etc/caddy/Caddyfile:ro "
            f"-v {sites}:/etc/caddy/sites:ro caddy:2-alpine caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile",
            f"sed -i 's/^DOMAIN=.*/DOMAIN={target}/' /opt/speda/packages/igor/.env",
            f"cd /opt/speda && mv {SITE_FILE} /root/doormat.caddy.retired && "
            f"DOMAIN={target} docker compose --profile domain up -d --no-deps --force-recreate caddy",
            f"sleep 20; curl -fsS https://{target}/health/live",
        ]
        state.update(phase="", detail="", history=[*state.get("history", []),
                     {"from": previous, "to": target, "retired_at": _now()}][-10:])
        state.update(target="", previous="", staged_at="", cutover_at="", redirects=[])
        self.save(state)
        return {"ok": True, "phase": "retired", "from": previous, "to": target, "host_steps": host_steps,
                "if_failed": (f"If validation fails, stop and report. If Caddy does not come back: "
                              f"mv /root/doormat.caddy.retired {SITE_FILE} && cd /opt/speda && "
                              f"DOMAIN={previous} docker compose --profile domain up -d --no-deps --force-recreate caddy, "
                              f"and restore DOMAIN={previous} in /opt/speda/packages/igor/.env."),
                "then": "Remind the owner to remove the old redirect URIs from Google and Notion and the old DNS record."}

    async def abort(self) -> dict:
        state = self.load()
        phase, target, previous = state.get("phase"), state.get("target"), state.get("previous")
        if not phase:
            raise Refusal("No move is in progress.")
        result = {"ok": True, "aborted": phase, "host_steps": [
            f"rm -f {SITE_FILE} && docker exec {CADDY} caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile"]}
        if phase == "cutover" and previous:
            values = await self._save_redirects(previous, state.get("redirects", ["google", "notion"]))
            result.update(oauth_redirects=values, telegram_webhooks=await self._repoint_webhooks(previous),
                          then="Run the host step, then restart the app so the old OAuth redirects load.")
        state.update(phase="", target="", previous="", staged_at="", cutover_at="", redirects=[],
                     detail=f"Aborted move to {target}.")
        self.save(state)
        return result
