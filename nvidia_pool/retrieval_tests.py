import json
import threading
import unittest

import httpx

from nvidia_pool.retrieval import EMBEDDING_MODEL, RERANK_MODEL, RERANK_PATH
from nvidia_pool.server import NvidiaServer


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.server = NvidiaServer(('127.0.0.1', 0), {
            'models': ['chat'], 'rotate_keys': True, 'retrieval_enabled': True,
        }, ['one', 'two', 'three'], 'internal')
        self.server.client.close()
        self.server.client = httpx.Client(transport=httpx.MockTransport(self.upstream))
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()
        self.client = httpx.Client(base_url=f'http://127.0.0.1:{self.server.server_port}',
                                   headers={'Authorization': 'Bearer internal'}, trust_env=False)

    def tearDown(self):
        self.client.close()
        self.server.shutdown()
        self.server.server_close()
        self.worker.join()

    def upstream(self, request):
        self.requests.append(request.headers['Authorization'])
        payload = json.loads(request.content)
        if payload.get('input') == 'quota':
            return httpx.Response(429, headers={'Retry-After': '7'}, json={'error': 'rate limited'})
        if 'passages' in payload:
            return httpx.Response(200, json={'rankings': [{'index': 0, 'logit': 1.5}], 'usage': {'prompt_tokens': 15}})
        return httpx.Response(200, json={'data': [{'index': 0, 'embedding': [0.123]}], 'usage': {'prompt_tokens': 8}})

    def test_exact_cache_is_independent_of_rotation_and_request_authentication(self):
        body = {'model': EMBEDDING_MODEL, 'input': '杭州西湖'}
        one = self.client.post('/v1/embeddings', json=body)
        two = self.client.post(RERANK_PATH, json={
            'model': RERANK_MODEL, 'query': {'text': '西湖'}, 'passages': [{'text': '白堤'}],
        })
        again = self.client.post('/v1/embeddings', json=dict(reversed(list(body.items()))))
        denied = self.client.post('/v1/embeddings', json=body, headers={'Authorization': 'Bearer bad'})
        self.assertEqual((one.status_code, two.status_code, again.status_code, denied.status_code), (200, 200, 200, 401))
        self.assertEqual((one.headers['X-Sub2API-Result-Cache'], again.headers['X-Sub2API-Result-Cache']), ('MISS', 'HIT'))
        self.assertEqual(one.json(), again.json())
        self.assertEqual(self.requests, ['Bearer one', 'Bearer two'])
        self.assertEqual(self.server.retrieval_cache.snapshot()['hits'], 1)

    def test_429_is_not_replayed_and_the_next_call_skips_cooling_key(self):
        limited = self.client.post('/v1/embeddings', json={'model': EMBEDDING_MODEL, 'input': 'quota'})
        self.assertEqual((limited.status_code, limited.headers['Retry-After']), (429, '7'))
        fresh = self.client.post('/v1/embeddings', json={'model': EMBEDDING_MODEL, 'input': '新请求'})
        self.assertEqual(fresh.status_code, 200)
        self.assertEqual(self.requests, ['Bearer one', 'Bearer two'])

    def test_cache_hits_continue_during_a_shared_provider_cooldown(self):
        body = {'model': EMBEDDING_MODEL, 'input': '杭州西湖'}
        warm = self.client.post('/v1/embeddings', json=body)
        self.assertEqual(warm.status_code, 200)
        with self.server.pool.condition:
            self.server.pool.cooldowns['*'] = self.server.pool.clock() + 60

        cold = self.client.post('/v1/embeddings', json={**body, 'input': '全新输入'})
        self.assertEqual(cold.status_code, 429)
        self.assertGreater(int(cold.headers['Retry-After']), 0)
        repeat = self.client.post('/v1/embeddings', json=body)
        self.assertEqual(repeat.headers['X-Sub2API-Result-Cache'], 'HIT')
        self.assertEqual(warm.json(), repeat.json())
        self.assertEqual(self.requests, ['Bearer one'])

    def test_chat_uses_next_key_even_for_the_same_affinity(self):
        pool = self.server.pool
        keys = []
        for _ in range(5):
            lease = pool.acquire('chat', affinity='same-prefix')
            keys.append(lease.member.secret)
            pool.release(lease, 'chat', True)
        self.assertEqual(keys, ['one', 'two', 'three', 'one', 'two'])
