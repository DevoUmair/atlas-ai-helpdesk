import json
from pathlib import Path

ARTIFACTS = Path(__file__).resolve().parents[1] / 'artifacts'


def save(run_id, name, data, folder='traces'):
    target = ARTIFACTS / folder / run_id if folder == 'traces' else ARTIFACTS / folder
    target.mkdir(parents=True, exist_ok=True)
    path = target / f'{name}.json'
    path.write_text(json.dumps(data, indent=2, default=str, ensure_ascii=False), encoding='utf-8')
    return path
