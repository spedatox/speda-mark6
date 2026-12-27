import json

from app.core import build_info
from scripts.write_build_info import collect


def test_agents_know_their_version_and_what_the_owner_just_changed(tmp_path):
    path = tmp_path / 'build_info.json'
    assert build_info.self_knowledge(path) == ''
    path.write_text('not json', encoding='utf-8')
    assert build_info.self_knowledge(path) == ''
    path.write_text(json.dumps({'revision': 'abcdef1234567890', 'built_at': '2026-12-27 08:30 UTC',
        'changes': [{'date': '2026-12-27', 'subject': 'Send mail to the agent it belongs to'}]}), encoding='utf-8')
    text = build_info.self_knowledge(path)
    assert 'abcdef12' in text and 'Send mail to the agent it belongs to' in text


def test_build_info_is_collected_from_git():
    info = collect(3)
    assert len(info['revision']) == 40 and 1 <= len(info['changes']) <= 3 and info['changes'][0]['subject']
