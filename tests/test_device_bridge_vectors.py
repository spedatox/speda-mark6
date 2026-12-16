"""The device bridge vectors SPEDA Go's BridgeProtocolTest also consumes stay true for the server."""
import json
from pathlib import Path

from app.services.coordination_budget import digest
from app.services.device_bridge import signing_payload

VECTORS = Path(__file__).resolve().parents[1] / 'packages/speda-go/app/src/test/resources/fixtures/device_bridge_v1.json'


def test_shared_vectors_match_the_server_digest_and_signing_payload():
    vectors = json.loads(VECTORS.read_text(encoding='utf-8'))
    assert vectors['schema'] == 'device_bridge_v1'
    for item in vectors['digests']:
        assert digest(item['value']) == item['digest']
        assert json.dumps(item['value'], ensure_ascii=False, sort_keys=True, separators=(',', ':')) == item['canonical']
    for item in vectors['signing']:
        payload = signing_payload(item['enrollment_id'], item['method'], item['path'], item['timestamp'],
                                  item['body'].encode())
        assert payload.decode() == item['payload']
