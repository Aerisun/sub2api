"""Live Codex native search through the regular scoped, billed gateway.

Every invocation makes its own native POST. There is deliberately no result
cache, stale fallback, in-flight deduplication or automatic billable retry.
"""
from datetime import datetime, timezone
import json
import os
import re
import secrets
import time
from urllib.parse import urlsplit

from image_hub.server import HubError, request_json
from internal_tools.errors import ToolError, error_details
from internal_tools.search_contract import (NAME, FUNCTION_NAME, DESCRIPTION, QUERY_SCHEMA,
                                           SCHEMA, DEFINITION, normalize_input, public_url)

MODEL = os.environ.get("AERISUN_WEB_SEARCH_MODEL", "gpt-6-luna")
SEARCH_MODELS = tuple(dict.fromkeys((MODEL, "gpt-6.1-sol", "gpt-6-sol", "gpt-6-astra", "gpt-5.6-luna", "gpt-5.6-sol", "gpt-5.6-terra")))
SUMMARY_BYTES = 256*1024
SOURCE_CONTENT_BYTES = 128*1024
CITATION = re.compile(r"\ue200(?:cite|filecite)\ue202.*?\ue201", re.S)
SECTION = re.compile(r"(?m)^([^\r\n]{1,1000}) \((https?://[^\s]+)\)\r?\n\ue200cite\ue202([^\ue201\r\n]+)\ue201")
SOURCE_METADATA = re.compile(r"[ \t]*(?:\[wordlim:[^\]\r\n]{1,80}\]|(Published|Crawled):[ \t]*([^;\r\n]{1,100})(?:;|(?=\r?\n|$)))")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def clip(value, limit):
    raw = value.encode("utf-8")
    return (raw[:limit].decode("utf-8", errors="ignore"), True) if len(raw) > limit else (value, False)


def sections(text):
    matches = list(SECTION.finditer(text))
    result = []
    for index, match in enumerate(matches):
        item = {"title": match[1], "url": match[2], "ref_id": match[3].split("\ue202")[-1]}
        start = match.end()
        end = matches[index+1].start() if index+1 < len(matches) else len(text)
        # The first passage often begins on the citation line itself. Only
        # consume the metadata prefix, including on CRLF responses.
        while field := SOURCE_METADATA.match(text, start, end):
            if field[1]:
                item[field[1].lower()] = field[2].strip()
            start = field.end()
        item["content"] = text[start:end].strip()
        result.append(item)
    return result


def search_commands(params):
    if "open" in params:
        return {"open": [{"ref_id": url} for url in params["open"]]}
    if "find" in params:
        return {"find": [{"ref_id": item["url"], "pattern": item["pattern"]} for item in params["find"]]}
    return {"search_query": [{"q": q["query"], **({"domains": q["domains"]} if q.get("domains") else {}),
                               **({"recency": q["recency_days"]} if q.get("recency_days") else {})}
                              for q in params["queries"]]}


def domain_matches(host, domains):
    host = host.rstrip(".").encode("idna", errors="strict").decode("ascii").lower()
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def normalize_output(value, arguments):
    if not isinstance(value, dict) or not (isinstance(value.get("output"), str) or isinstance(value.get("results"), (list, dict))):
        raise ToolError(502, "搜索服务未返回有效结果", "malformed_upstream_response", retryable=True)
    raw_text = value.get("output") if isinstance(value.get("output"), str) else ""
    scan_text, scan_cut = clip(raw_text, 2*1024*1024)
    extracted = sections(scan_text)
    by_url = {item["url"]: item for item in extracted}
    raw_results = value.get("results") or []
    if isinstance(raw_results, dict):
        raw_results = [{**item, "ref_id": item.get("ref_id", key)} for key, item in raw_results.items() if isinstance(item, dict)]
    if not isinstance(raw_results, list):
        raw_results = []
    queries = arguments.get("queries", [])
    operation = "open" if "open" in arguments else "find" if "find" in arguments else "search"
    # Native multi-query responses can combine records from several queries.
    # Only enforce a global allow-list when every query has a domain constraint.
    allowed = {d for q in queries for d in q.get("domains", [])} if all(q.get("domains") for q in queries) else set()
    blocked = arguments.get("blocked_domains", [])
    sources, seen, filtered = [], {}, 0
    excluded = set()
    for raw in raw_results[:1000] + extracted:
        if not isinstance(raw, dict):
            filtered += 1
            continue
        url = public_url(raw.get("url"))
        if not url or len(url.encode()) > 4000:
            filtered += 1
            continue
        host = urlsplit(url).hostname
        try:
            if (allowed and not domain_matches(host, allowed)) or (blocked and domain_matches(host, blocked)):
                excluded.add(url)
                continue
        except UnicodeError:
            filtered += 1
            continue
        extra = by_url.get(url, {})
        ref, _ = clip(str(raw.get("ref_id") or raw.get("id") or extra.get("ref_id") or f"source-{len(sources)+1}"), 120)
        content = next((item for item in (raw.get("content"), raw.get("text"), extra.get("content"), raw.get("snippet")) if isinstance(item, str) and item), "")
        content = CITATION.sub("", content).strip()
        snippet = raw.get("snippet") if isinstance(raw.get("snippet"), str) else content
        source = {"id": ref, "reference_ids": [ref], "title": str(raw.get("title") or extra.get("title") or urlsplit(url).hostname)[:500],
                  "url": url, "domain": host, "snippet": CITATION.sub("", snippet)[:2000], "content": content}
        for key in ("type", "published_at", "published", "crawled"):
            field = raw.get(key) or extra.get(key)
            if isinstance(field, str):
                source[key] = field[:100]
        previous = seen.get(url)
        if previous is not None:
            if ref not in previous["reference_ids"] and len(previous["reference_ids"]) < 50:
                previous["reference_ids"].append(ref)
            # One page may contain separate hits from several queries. Preserve
            # distinct passages while eliminating repeated or nested excerpts.
            old = previous["content"]
            if content and content not in old:
                if old in content:
                    previous["content"] = content
                elif len(old) < 32*1024:
                    previous["content"] = old + "\n\n" + content
                else:
                    previous["content_truncated"] = True
            if len(source["snippet"]) > len(previous["snippet"]):
                previous["snippet"] = source["snippet"]
            for key in ("published_at", "published", "crawled", "type"):
                if key not in previous and key in source:
                    previous[key] = source[key]
            continue
        seen[url] = source
        sources.append(source)
    total = len(sources)
    sources = sources[:arguments["max_results"]]
    warnings, truncated_fields, clipped_sources = [], [], []
    remaining = SOURCE_CONTENT_BYTES
    for index, source in enumerate(sources):
        # Reserve some space for later sources even when early pages are huge.
        budget = remaining - min(2048, remaining // (len(sources) - index)) * (len(sources) - index - 1)
        source["content"], cut = clip(source["content"], min(32*1024, budget))
        remaining -= len(source["content"].encode())
        if cut or source.get("content_truncated"):
            source["content_truncated"] = True
            clipped_sources.append(source["id"])
    if blocked or allowed or not raw_text and sources:
        # The raw combined text may still quote excluded results.
        if not raw_text and sources:
            warnings.append("上游未提供合并正文，已由真实来源记录整理检索内容。")
        raw_text = "\n\n".join(source["title"]+" ("+source["url"]+")\n"+source["content"] for source in sources)
    text, summary_cut = clip(CITATION.sub("", raw_text).strip(), SUMMARY_BYTES)
    if summary_cut or scan_cut:
        truncated_fields.append("summary")
    if len(sources) < total:
        truncated_fields.append("sources")
    if clipped_sources:
        truncated_fields.append("source_content")
    if len(raw_results) > 1000:
        truncated_fields.append("upstream_results")
    with_text = sum(bool(source["content"].strip()) for source in sources)
    dated = sum(bool(source.get("published_at") or source.get("published")) for source in sources)
    hosts = {source["domain"] for source in sources}
    missing = sorted(d for d in allowed if not any(domain_matches(host, [d]) for host in hosts))
    urls = {source["url"] for source in sources}
    pages = arguments.get("open", []) or [item["url"] for item in arguments.get("find", [])]
    unmatched = [i for i, url in enumerate(pages) if url not in urls]
    if missing:
        warnings.append(f"指定的 {len(missing)} 个域名在返回来源中没有匹配项。")
    if unmatched:
        warnings.append("部分目标网址未在来源中原样返回，请检查重定向或页面可用性。")
    if not sources:
        warnings.append("未取得可引用的网页来源，请检查网址或调整查询和筛选条件。")
    elif not with_text:
        warnings.append("仅取得链接，尚无正文证据。可用 open 或 find 核对原文。")
    if operation == "find" and "no matching text found" in text.lower():
        warnings.append("部分网页未找到匹配文字，请换用原文关键词或打开网页核对。")
    if truncated_fields:
        warnings.append("结果有截断，可用 find 定位原文，或缩小查询范围。")
    metadata = {"operation": operation, "query_count": len(queries), "page_count": len(arguments.get(operation, [])),
                "total_sources": total, "returned_sources": len(sources),
                "distinct_domains": len(hosts), "missing_domains": missing[:10], "unmatched_page_indices": unmatched,
                "sources_with_text": with_text, "sources_with_publication_date": dated,
                "received_results": len(raw_results), "filtered_sources": filtered + len(excluded), "response_length": arguments["response_length"],
                "summary_bytes": len(text.encode()), "original_summary_bytes": len(raw_text.encode()),
                "truncated": bool(truncated_fields), "truncated_fields": truncated_fields,
                "content_truncated_source_ids": clipped_sources, "warnings": warnings}
    return {"summary": text, "sources": sources, "metadata": metadata}


def authorized_models(credential, gateway, headers=None):
    if not isinstance(credential, str) or not credential or len(credential) > 8192 or not credential.isascii() or re.search(r"[\x00-\x20\x7f]", credential):
        raise ToolError(401, "请提供有效的站点 API Key 或登录凭据", "authentication_error",
                        suggestion="使用 Authorization: Bearer <站点 API Key>，不要填模型名或带中文的占位文字。")
    path = "/v1/models" if credential.startswith("sk-") else "/api/v1/chat/models"
    # A cold catalogue or brief loopback interruption can fail a read without
    # charging anything. Retry only this GET, never the billable search POST.
    for attempt in range(2):
        try:
            _, response = request_json(gateway+path, credential, timeout=3, headers=headers)
            break
        except HubError as error:
            if attempt or error.status not in (502, 503, 504):
                raise
            time.sleep(.08)
    if not isinstance(response, dict) or not isinstance(response.get("data"), list):
        raise ToolError(502, "暂时无法确认网页搜索权限", "permission_check_failed", retryable=True)
    available = {item["id"] for item in response["data"] if isinstance(item, dict) and isinstance(item.get("id"), str)}
    return available


def authorize_search(credential, gateway, headers=None):
    available = authorized_models(credential, gateway, headers)
    model = search_model(available)
    if model is None:
        raise ToolError(403, "当前凭据未开通网页搜索权限", "permission_denied",
                        suggestion="请检查当前分组和 API Key 的模型权限，需允许站点提供的 Codex 搜索模型。")
    return model


def search_model(available):
    if NAME in available:
        return MODEL
    return next((model for model in SEARCH_MODELS if model in available), None)


class WebSearchExecutor:
    def __init__(self, credential, gateway="http://127.0.0.1:8080", headers=None):
        self.credential, self.gateway, self.headers = credential, gateway, headers or {}
        self.calls = 0

    def __call__(self, arguments, call_id):
        params = normalize_input(arguments)
        if self.calls >= 3:
            raise ToolError(429, "本轮网页搜索已达到次数上限，请使用已有来源回答", "search_limit_exceeded")
        model = authorize_search(self.credential, self.gateway, self.headers)
        self.calls += 1
        body = {"model": model, "id": "search-"+secrets.token_hex(16),
                "commands": {**search_commands(params), "response_length": params["response_length"]},
                "settings": {"external_web_access": True, "search_context_size": "high" if params["response_length"] == "long" else "medium"}}
        path = "/v1/alpha/search" if self.credential.startswith("sk-") else "/api/v1/chat/alpha/search"
        started, stamp = time.monotonic(), now()
        # Never retry this billable POST, even if its response is lost.
        _, value = request_json(self.gateway+path, self.credential, body, timeout=60,
                                headers={**self.headers, "Cache-Control": "no-cache", "Pragma": "no-cache"})
        output = normalize_output(value, params)
        output["metadata"].update(mode="live", searched_at=stamp, completed_at=now(), duration_ms=round((time.monotonic()-started)*1000))
        return {"id": call_id, "name": NAME, "status": "completed", "input": params,
                "mode": "live", "searched_at": stamp, "output": output, "cached": False,
                "cache_status": "disabled", "usage": {"search_calls": 1}}


def tool_event(call_id, params, result=None, error=None):
    event = {"type": "tool_call", "id": call_id, "name": NAME,
             "status": "failed" if error else "completed" if result else "running", "input": params}
    if result:
        event.update(output=result["output"]["summary"], sources=result["output"]["sources"], cached=False,
                     metadata=result["output"].get("metadata", {}))
    if error:
        event["error"] = error.message if isinstance(error, HubError) else str(error)
        if isinstance(error, HubError):
            event["metadata"] = {"error": error_details(error)}
    return event
