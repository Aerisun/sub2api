#!/usr/bin/env python3
"""Portable MCP stdio adapter. Only a caller's site key leaves this process."""
import base64
import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, ProxyHandler


def transport_headers(message, legacy):
    params = message.get("params") or {}
    meta = params.get("_meta") if isinstance(params, dict) else None
    version = meta.get("io.modelcontextprotocol/protocolVersion") if isinstance(meta, dict) else None
    if version is None:
        return {"MCP-Protocol-Version": legacy}
    method = message.get("method")
    if any(not isinstance(v, str) or not v.isascii() or not v.isprintable() for v in (method, version)):
        raise ValueError("Invalid MCP method or version")
    headers = {"MCP-Protocol-Version": version, "Mcp-Method": method}
    if method in ("tools/call", "prompts/get", "resources/read"):
        name = params.get("uri" if method == "resources/read" else "name")
        if isinstance(name, str):
            if (not name.isascii() or not name.isprintable() or name.strip() != name
                    or name.startswith("=?base64?") and name.endswith("?=")):
                name = "=?base64?" + base64.b64encode(name.encode()).decode() + "?="
            headers["Mcp-Name"] = name
    return headers


class SameOriginRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, target):
        original, new = urlsplit(request.full_url), urlsplit(target)
        if (original.scheme, original.netloc) != (new.scheme, new.netloc):
            raise URLError("Unexpected tool endpoint redirect")
        return super().redirect_request(request, fp, code, message, headers, target)


def main():
    key = os.environ.get("SUB2API_API_KEY", "")
    base = os.environ.get("SUB2API_TOOLS_MCP_URL", "https://aerisun.top/sub2api/v1/tools/mcp")
    if not key:
        sys.stderr.write("Set SUB2API_API_KEY to your site API key with tool access.\n")
        return 1
    opener = build_opener(ProxyHandler({}) if base.startswith("http://127.0.0.1") else ProxyHandler(), SameOriginRedirect())
    output_lock = threading.Lock()
    slots = threading.BoundedSemaphore(64)
    legacy = "2025-06-18"

    def emit(value):
        with output_lock:
            print(json.dumps(value, ensure_ascii=False), flush=True)

    def recognition(message):
        params=message.get('params')
        return (message.get('method')=='tools/call' and isinstance(params,dict)
                and params.get('name')=='image_recognition')

    def forward(message):
        nonlocal legacy
        try:
            request = Request(base, data=json.dumps(message).encode(), headers={
                "Authorization": "Bearer "+key, "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream", **transport_headers(message, legacy)})
            try:
                response = opener.open(request, timeout=190 if recognition(message) else 70)
            except HTTPError as error:
                if error.code not in (400, 404):
                    raise
                # Preserve protocol negotiation and actionable JSON-RPC errors.
                response = error
            with response:
                if response.status != 202:
                    raw = response.read(4*1024*1024+1)
                    if len(raw) > 4*1024*1024:
                        raise ValueError("Oversized MCP response")
                    result = json.loads(raw)
                    if not isinstance(result, dict) or result.get("jsonrpc") != "2.0" or result.get("id") != message.get("id"):
                        raise ValueError("Invalid MCP response")
                    if message.get("method") == "initialize" and isinstance(result.get("result"), dict):
                        negotiated = result["result"].get("protocolVersion")
                        if negotiated in ("2025-03-26", "2025-06-18", "2025-11-25"):
                            legacy = negotiated
                    emit(result)
        except (HTTPError, URLError, ValueError, TimeoutError, OSError):
            if isinstance(message, dict) and "id" in message:
                emit({"jsonrpc": "2.0", "id": message["id"], "error": {
                    "code": -32000, "message": "Internal tool request failed; verify your site key and connectivity"}})

    def concurrent_forward(message):
        try:forward(message)
        finally:slots.release()

    # MCP identifies responses by id and permits out-of-order completion.
    # Keep handshake/other methods synchronous, and bound image submissions
    # across both running workers and pending stdin messages. Never retry POSTs.
    with ThreadPoolExecutor(max_workers=64) as executor:
        for line in sys.stdin:
            message=None
            try:
                message=json.loads(line)
                if len(line.encode())>24*1024*1024 or not isinstance(message,dict) or message.get('jsonrpc')!='2.0':
                    raise ValueError('Invalid MCP request')
            except ValueError:
                if isinstance(message,dict) and 'id' in message:
                    emit({'jsonrpc':'2.0','id':message['id'],'error':{'code':-32600,'message':'Invalid MCP request'}})
                continue
            if recognition(message):
                slots.acquire()
                try:executor.submit(concurrent_forward,message)
                except BaseException:slots.release();raise
            else:
                forward(message)
    return 0


if __name__ == "__main__":
    sys.exit(main())
