"""Public search schema and tolerant, bounded normalization."""
import ipaddress
import json
import re
from urllib.parse import urlsplit, urlunsplit

from internal_tools.errors import invalid

NAME = "web_search"
FUNCTION_NAME = "aerisun_web_search"
DESCRIPTION = ("Search live with query or batch 1–4 related queries. To verify evidence, use open for public "
               "page URLs or find for passages matching a phrase. Choose one operation per call. Inspect "
               "output.sources for text, links and dates, metadata for gaps. Each call is live and billed.")
QUERY_SCHEMA = {"type": "object", "properties": {
    "query": {"type": "string", "minLength": 1, "maxLength": 2000, "description": "Search terms or a natural language question."},
    "domains": {"type": "array", "items": {"type": "string"}, "maxItems": 10, "description": "Optional hostnames, e.g. example.com."},
    "recency_days": {"type": "integer", "minimum": 1, "maximum": 3650, "description": "Optional publication recency filter in days."}},
    "required": ["query"], "additionalProperties": False}
SCHEMA = {"type": "object", "properties": {
    "query": QUERY_SCHEMA["properties"]["query"],
    "queries": {"type": "array", "items": QUERY_SCHEMA, "minItems": 1, "maxItems": 4,
                "description": "Use instead of query to search up to four related questions together."},
    "domains": QUERY_SCHEMA["properties"]["domains"],
    "blocked_domains": {"type": "array", "items": {"type": "string"}, "maxItems": 100,
                        "description": "Exclude hosts and their subdomains. Incompatible with domains."},
    "open": {"type": "array", "minItems": 1, "maxItems": 4, "items": {"type": "string", "format": "uri"},
             "description": "Read excerpts of public HTTP(S) URLs, e.g. a returned source URL."},
    "find": {"type": "array", "minItems": 1, "maxItems": 4,
             "items": {"type": "object", "required": ["url", "pattern"], "additionalProperties": False,
                       "properties": {"url": {"type": "string", "format": "uri"},
                                      "pattern": {"type": "string", "minLength": 1, "maxLength": 256}}},
             "description": "Find a literal phrase in a page and return surrounding passages."},
    "recency_days": QUERY_SCHEMA["properties"]["recency_days"],
    "max_results": {"type": "integer", "minimum": 1, "maximum": 50, "default": 50,
                    "description": "Maximum returned sources, not a guarantee of available results."},
    "response_length": {"type": "string", "enum": ["short", "medium", "long"], "default": "long",
                        "description": "Amount of source context requested. long is the default."}},
    "additionalProperties": False}
SOURCE_SCHEMA = {"type": "object", "required": ["id", "url", "title", "domain", "content", "snippet"],
                 "properties": {**{key: {"type": "string"} for key in
                                   ("id", "url", "title", "domain", "snippet", "content", "published", "published_at", "crawled")},
                                "content_truncated": {"type": "boolean"}}}
OUTPUT_SCHEMA = {
    "type": "object", "required": ["name", "status"],
    "properties": {
        "name": {"const": NAME}, "status": {"enum": ["completed", "failed"]},
        "searched_at": {"type": "string", "format": "date-time", "description": "Time of this retrieval, not publication."},
        "input": {"type": "object"}, "error": {"type": "object"},
        "output": {"type": "object", "required": ["sources", "summary", "metadata"], "properties": {
            "sources": {"type": "array", "items": SOURCE_SCHEMA},
            "summary": {"type": "string", "description": "Combined untrusted excerpts, not a verified answer."},
            "metadata": {"type": "object", "properties": {
                "operation": {"enum": ["search", "open", "find"]},
                **{key: {"type": "integer"} for key in ("total_sources", "returned_sources", "distinct_domains",
                                                         "sources_with_text", "sources_with_publication_date")},
                "missing_domains": {"type": "array", "items": {"type": "string"}},
                "unmatched_page_indices": {"type": "array", "items": {"type": "integer"},
                                           "description": "Zero-based indices with no exact URL in returned sources. Check redirects."},
                "truncated": {"type": "boolean"}, "truncated_fields": {"type": "array", "items": {"type": "string"}},
                "warnings": {"type": "array", "items": {"type": "string"}}}}}},
    },
    "oneOf": [{"properties": {"status": {"const": "completed"}}, "required": ["output", "searched_at"]},
              {"properties": {"status": {"const": "failed"}}, "required": ["error"]}]}
DEFINITION = {"name": NAME, "title": "Live web search and page lookup", "description": DESCRIPTION,
              "inputSchema": {**SCHEMA, "oneOf": [{"required": [field]} for field in ("query", "queries", "open", "find")]},
              "outputSchema": OUTPUT_SCHEMA,
              "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": True}}


def aliases(value, names):
    value = dict(value)
    for old, new in names.items():
        if old in value:
            if new in value:
                raise invalid(f"{old} 和 {new} 请只提供一个", new)
            value[new] = value.pop(old)
    return value


def integer(value, lower, upper, param):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,6}", value.strip()):
        value = int(value)
    if type(value) is not int or not lower <= value <= upper:
        raise invalid(f"{param} 必须是 {lower} 到 {upper} 的整数", param)
    return value


def public_url(value):
    if not isinstance(value, str) or len(value) > 4000 or re.search(r"[\x00-\x20\x7f\\]", value):
        return None
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None or parsed.password is not None:
            return None
        _ = parsed.port
        host = parsed.hostname.lower().rstrip(".")
        if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
            return None
        try:
            if not ipaddress.ip_address(host).is_global:
                return None
        except ValueError:
            if re.fullmatch(r"(?:[0-9]+|0x[0-9a-f]+)", host.rsplit(".", 1)[-1]) or "." not in host:
                return None
        return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, parsed.query, parsed.fragment))
    except ValueError:
        return None


def domain_list(value, param, limit=10):
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or len(value) > limit:
        raise invalid(f"最多指定 {limit} 个域名", param)
    result = []
    for domain in value:
        if not isinstance(domain, str):
            raise invalid("域名必须是字符串，例如 example.com", param)
        domain = domain.strip().lower().rstrip(".")
        if "://" in domain:
            link = public_url(domain)
            domain = urlsplit(link).hostname if link else ""
        try:
            domain = domain.encode("idna").decode("ascii")
        except UnicodeError:
            domain = ""
        if len(domain) > 253 or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", domain) or not public_url("https://"+domain):
            raise invalid("请输入有效的公开域名，例如 example.com", param)
        if domain not in result:
            result.append(domain)
    return result


def page_requests(action, items):
    if not isinstance(items, list) or not 1 <= len(items) <= 4:
        raise invalid("一次可核对 1 到 4 个公开网页", action)
    result = []
    for index, item in enumerate(items):
        if action == "open" and isinstance(item, str):
            item = {"url": item}
        param = f"{action}[{index}]"
        if not isinstance(item, dict):
            raise invalid("请提供网页地址和检索词", param)
        item = aliases(item, {"ref_id": "url"})
        url = public_url(item.get("url"))
        if not url or len(url.encode()) > 4000 or "%" in urlsplit(url).hostname:
            raise invalid("请使用公开网页的完整 HTTP(S) 地址", param+".url")
        if action == "open" and set(item) == {"url"}:
            result.append(url)
        elif action == "find" and set(item) == {"url", "pattern"} and isinstance(item["pattern"], str) and 1 <= len(item["pattern"].strip()) <= 256:
            result.append({"url": url, "pattern": item["pattern"].strip()})
        else:
            raise invalid("open 使用 URL 数组，find 使用含 url 和非空 pattern 的对象数组", param)
    return result


def normalize_input(arguments, *, default_length="long"):
    if isinstance(arguments, str):
        text = arguments.strip()
        if text.startswith(("{", "[", '"')):
            try:
                arguments = json.loads(text)
            except ValueError:
                raise invalid("搜索参数的 JSON 格式无效") from None
        else:
            arguments = {"query": text}
        if isinstance(arguments, str):
            arguments = {"query": arguments}
    if not isinstance(arguments, dict):
        raise invalid("搜索参数必须是 JSON 对象")
    if "filters" in arguments:
        arguments = dict(arguments)
        filters = arguments.pop("filters")
        if not isinstance(filters, dict) or set(filters) - {"allowed_domains", "blocked_domains"} or set(filters) & set(arguments):
            raise invalid("filters 支持 allowed_domains 或 blocked_domains", "filters")
        arguments.update(filters)
    arguments = aliases(arguments, {"q": "query", "search_query": "queries", "recency": "recency_days", "allowed_domains": "domains"})
    extra = set(arguments) - set(SCHEMA["properties"]) - {"fresh"}
    if extra:
        raise invalid("搜索参数包含未知字段："+", ".join(sorted(extra)), details={"supported_fields": list(SCHEMA["properties"])})
    # Older callers may still send fresh=false. It cannot enable result caching.
    if "fresh" in arguments and type(arguments["fresh"]) is not bool:
        raise invalid("fresh 兼容参数必须是布尔值；所有调用始终实时检索", "fresh")
    actions = set(arguments) & {"query", "queries", "open", "find"}
    if len(actions) != 1:
        raise invalid("query、queries、open 和 find 请选择一种", "query")
    action = next(iter(actions))
    if action in ("open", "find"):
        if set(arguments) - {action, "max_results", "response_length", "fresh"}:
            raise invalid("阅读网页时不支持搜索筛选条件", action)
        return options(arguments, {action: page_requests(action, arguments[action])}, default_length)
    queries = arguments.get("queries", [{"query": arguments.get("query")}])
    if not isinstance(queries, list) or not 1 <= len(queries) <= 4:
        raise invalid("每次搜索需要 1 到 4 条查询", "queries")
    normalized = []
    global_domains = domain_list(arguments.get("domains"), "domains")
    for index, query in enumerate(queries):
        param = f"queries[{index}]"
        if isinstance(query, str):
            query = {"query": query}
        if not isinstance(query, dict):
            raise invalid("每条查询需要 query 字段", param)
        query = aliases(query, {"q": "query", "recency": "recency_days"})
        if set(query) - set(QUERY_SCHEMA["properties"]):
            raise invalid("查询包含未知字段", param)
        text = query.get("query")
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 2000:
            raise invalid("请输入 1 到 2000 字符的搜索词", param+".query")
        item = {"query": text.strip()}
        domains = domain_list(query.get("domains"), param+".domains") or global_domains
        if global_domains and any(not any(host == d or host.endswith("."+d) for d in global_domains) for host in domains):
            raise invalid("子查询的域名必须在全局指定范围内", param+".domains")
        if domains:
            item["domains"] = domains
        recency = query.get("recency_days", arguments.get("recency_days"))
        if recency is not None:
            item["recency_days"] = integer(recency, 1, 3650, param+".recency_days")
        normalized.append(item)
    result = {"queries": normalized}
    blocked = domain_list(arguments.get("blocked_domains"), "blocked_domains", 100)
    if blocked:
        if any(item.get("domains") for item in normalized):
            raise invalid("domains 和 blocked_domains 请选择一种", "blocked_domains")
        result["blocked_domains"] = blocked
    return options(arguments, result, default_length)


def options(arguments, result, default_length):
    limit = integer(arguments.get("max_results", 50), 1, 50, "max_results")
    length = arguments.get("response_length", default_length)
    length = length.strip().lower() if isinstance(length, str) else length
    if length not in ("short", "medium", "long"):
        raise invalid("response_length 必须是 short、medium 或 long", "response_length")
    result.update(max_results=limit, response_length=length, fresh=True)
    if len(json.dumps(result, ensure_ascii=False).encode()) > 32*1024:
        raise invalid("搜索参数过长，请缩短查询或筛选条件")
    return result
