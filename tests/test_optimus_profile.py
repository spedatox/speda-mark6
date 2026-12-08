"""Optimus's profile: engineering tools only, and GitHub is his own work.

Regression for chat 2433 (2026-12-07): Optimus handed a GitHub CI investigation
to Orion because his instructions said Orion held the credentials, and he was
offered 67 tools including dark-web search and bus arrivals.
"""
from app.profiles.registry import ProfileRegistry


def test_optimus_keeps_engineering_tools_and_drops_unrelated_domains():
    tools = ProfileRegistry().require("optimus").tools
    for kept in ("run_command", "deliver_file", "project_delegate", "project_read",
                 "start_github_project", "browse_page", "hisar", "reminders", "system_info"):
        assert kept in tools
    for dropped in ("darkweb_search", "crypto_trace", "shodan_lookup", "bus_arrivals", "on_duty_pharmacies",
                    "track_aircraft", "health_data", "weather", "news_headlines", "record_attendance",
                    "get_route", "save_schedule"):
        assert dropped not in tools


def test_other_personas_keep_their_domain_tools():
    registry = ProfileRegistry()
    assert "darkweb_search" in registry.require("friday").tools
    assert "health_data" in registry.require("atomix").tools
    assert "weather" in registry.require("speda").tools


def test_optimus_owns_github_and_orion_is_only_the_live_server():
    registry = ProfileRegistry()
    character = registry.require("optimus").character
    assert "no GitHub credentials" not in character
    assert "Never ask Orion for GitHub access" in character
    prompt = registry.build(registry.require("speda").snapshot(), {})
    assert "GitHub, CI runs and repository contents are not server evidence" in prompt
