"""Native NVIDIA retrieval requests, sharing the chat pool's key budgets."""

import hashlib
import json
import math
import time

import httpx

from inference.reranker.scripts.result_cache import ExactResultCache
from qiniu_pool.server import Handler, Unavailable, retry_seconds


EMBEDDING_MODEL = 'nvidia/nemotron-3.5-embed-8b'
RERANK_MODEL = 'nvidia/nemotron-3.5-rerank-8b'
RERANK_PATH = f'/v1/retrieval/{RERANK_MODEL}/reranking'
RETRIEVAL_ROUTES = {
    '/v1/embeddings': (EMBEDDING_MODEL, 'https://integrate.api.nvidia.com', 'input', 'data'),
    RERANK_PATH: (RERANK_MODEL, 'https://ai.api.nvidia.com', 'passages', 'rankings'),
}


def error_body(message):
    return json.dumps({'error': {'message': message}}, ensure_ascii=False).encode()


class NvidiaRetrievalCache(ExactResultCache):
    @staticmethod
    def valid(response, expected):
        status, body = response[:2]
        if status != 200:
            return False
        field, count = expected
        try:
            payload = json.loads(body)
            results = payload[field]
            tokens = payload['usage']['prompt_tokens']
            if type(tokens) is not int or tokens <= 0 or not isinstance(results, list) or len(results) != count:
                return False
            if {item['index'] for item in results} != set(range(count)):
                return False
            if field == 'rankings':
                return all(type(item['logit']) in (int, float) and math.isfinite(item['logit']) for item in results)
            return all(isinstance(item['embedding'], (list, str)) and item['embedding'] for item in results)
        except (KeyError, TypeError, ValueError, OverflowError):
            return False


class NvidiaHandler(Handler):
    def do_POST(self):
        route = RETRIEVAL_ROUTES.get(self.path)
        cache = self.server.retrieval_cache
        if route is None or cache is None:
            return super().do_POST()
        self.connection.settimeout(150)
        if not self.authorized():
            self.close_connection = True
            return self.reply(401, error_body('Invalid internal credential'))
        model, upstream, input_field, output_field = route
        try:
            body = json.loads(self.read_body())
            if not isinstance(body, dict) or body.get('model') != model or body.get('stream'):
                raise ValueError('Invalid retrieval request')
            inputs = body[input_field]
            count = len(inputs) if isinstance(inputs, list) else int(isinstance(inputs, str) and bool(inputs))
            if not count or (output_field == 'rankings' and not isinstance(inputs, list)):
                raise ValueError('Invalid retrieval input')
            canonical = json.dumps(body, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(',', ':')).encode()
        except (KeyError, TypeError, ValueError, UnicodeError):
            self.close_connection = True
            return self.reply(400, error_body('Invalid retrieval request'))

        digest = hashlib.sha256(self.path.encode() + b'\0' + canonical).digest()
        mode, entry = cache.claim(digest)
        if mode == 'hit':
            response = entry
        elif mode == 'wait':
            if not entry.ready.wait(self.server.pre_output_timeout):
                return self.reply(504, error_body('NVIDIA retrieval request timed out'))
            response = entry.response
        else:
            response = (502, error_body('NVIDIA retrieval request failed'), None)
            try:
                response = self.forward_retrieval(upstream + self.path, model, canonical)
            finally:
                cache.finish(digest, entry, response, (output_field, count))
        cache_header = {'hit': 'HIT', 'wait': 'COALESCED', 'owner': 'MISS'}[mode]
        return self.reply(*response, extra_headers=(('X-Sub2API-Result-Cache', cache_header),))

    def forward_retrieval(self, url, model, body):
        server, excluded = self.server, []
        pool = server.pool
        deadline = time.monotonic() + server.pre_output_timeout
        for attempt in range(server.max_attempts):
            try:
                lease = pool.acquire(model, exclude=excluded)
            except Unavailable as error:
                return getattr(error, 'status', 429), error_body(str(error)), error.retry_after
            success = False
            try:
                headers = {'Authorization': 'Bearer ' + lease.member.secret, 'Content-Type': 'application/json'}
                with server.client.stream('POST', url, headers=headers, content=body,
                                          timeout=server.upstream_options(deadline)['timeout']) as response:
                    status = response.status_code
                    wait = retry_seconds(response.headers.get('Retry-After'))
                    if status == 401:
                        server.record_response_error(lease, model, status, wait)
                        if attempt + 1 < server.max_attempts and time.monotonic() < deadline:
                            excluded.append(lease.index)
                            continue
                        return 503, error_body('Provider credentials are unavailable'), 1
                    data = server.read_response(response, deadline)
                    if status != 200:
                        message = server.sanitize(data.decode(errors='replace'))
                        server.record_response_error(lease, model, status, wait, message)
                        return status, error_body(message), wait or (60 if status == 429 else None)
                    success = True
                    return status, data, None
            except (httpx.HTTPError, ValueError, OSError) as error:
                server.record_upstream_exception(model, error)
                pool.error(lease, model, 502)
                return 502, error_body('NVIDIA retrieval response failed'), None
            finally:
                pool.release(lease, model, success)
