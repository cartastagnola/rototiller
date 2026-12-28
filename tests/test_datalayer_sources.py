"""resources/datalayer/store_sources.json: every named DataLayer store has its id, a role and the source of its name"""
import datetime
import json
import re
from pathlib import Path

PATH = Path(__file__).parent.parent / 'resources/datalayer/store_sources.json'
ROLES = {'organization', 'registry', 'files', 'data model version', 'timestamps'}


def _no_duplicates(pairs):
    keys = [key for key, _ in pairs]
    assert len(keys) == len(set(keys)), 'a key is there twice'
    return dict(pairs)


def test_every_store_has_an_id_a_role_and_a_source():
    stores = json.loads(PATH.read_text(encoding='utf-8'), object_pairs_hook=_no_duplicates)['stores']
    assert stores
    for store_id, store in stores.items():
        assert re.fullmatch('[0-9a-f]{64}', store_id), store_id
        assert store['name'] and store['name'] == store['name'].strip(), store_id
        assert store['role'] in ROLES, store_id
        assert store['sources'] and all(url.startswith('https://') for url in store['sources']), store_id
        assert set(store.get('data_model', [])) <= {'v1', 'v2'}, store_id
        datetime.date.fromisoformat(store['read'])
        assert store['by'], store_id
