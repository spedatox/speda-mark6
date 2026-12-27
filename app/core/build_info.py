"""What this running build is, written into the image by CI (scripts/write_build_info.py)."""
import json
from pathlib import Path

PATH = Path(__file__).resolve().parents[1] / 'build_info.json'


def self_knowledge(path=PATH):
    """The agents' own version and latest changes, or an empty string outside a CI build."""
    try:
        info = json.loads(Path(path).read_text(encoding='utf-8'))
        changes = [f"- {c['date']}: {c['subject'][:160]}" for c in info['changes'][:15]]
        revision, built = info['revision'][:8], info['built_at']
    except (OSError, ValueError, KeyError, TypeError):
        return ''
    if not changes:
        return ''
    return (
        "\nThe version you are running right now is " + revision + ", built " + built + ". The latest changes the owner "
        "made to you, newest first; anything pushed after this build is not running yet:\n" + '\n'.join(changes)
    )
