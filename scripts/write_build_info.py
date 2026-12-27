"""Record the commit and the latest changes for the agents' self-knowledge. CI runs this before the image build."""
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path


def collect(limit=15):
    log = subprocess.check_output(['git', 'log', '--no-merges', f'-{limit}', '--format=%H%x1f%cs%x1f%s'], text=True, encoding='utf-8')
    rows = [line.split('\x1f', 2) for line in log.splitlines() if line]
    return {'revision': subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip(),
            'built_at': datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC'),
            'changes': [{'date': date, 'subject': subject.replace(' [skip ci]', '')} for _, date, subject in rows]}


if __name__ == '__main__':
    target = Path(__file__).resolve().parents[1] / 'app' / 'build_info.json'
    target.write_text(json.dumps(collect(), ensure_ascii=False), encoding='utf-8')
