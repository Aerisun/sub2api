import json
import unittest
from unittest.mock import patch

from internal_tools import http_api, mcp_protocol as mcp, registry
from internal_tools.mcp_stdio import transport_headers
from internal_tools.test_web_search import FakeHandler
from internal_tools.web_search import DEFINITION


def request(method, params=None, version=mcp.LATEST):
    meta = {mcp.PREFIX+"protocolVersion": version, mcp.PREFIX+"clientCapabilities": {}}
    return {"jsonrpc": "2.0", "id": 1, "method": method, "params": {"_meta": meta, **(params or {})}}


@patch("internal_tools.http_api.registry.catalogue", return_value=[DEFINITION])
class ModernMcpTests(unittest.TestCase):
    def dispatch(self, body, status=200, headers=None):
        handler = FakeHandler("/v1/tools/mcp")
        handler.headers.update(transport_headers(body, "2025-06-18") if headers is None else headers)
        http_api.dispatch(handler, "http://gateway", body)
        self.assertEqual(handler.status, status)
        return handler.result()

    def test_no_handshake_required_and_legacy_initialization_is_preserved(self, _):
        result = self.dispatch(request("server/discover"))["result"]
        self.assertEqual(result["resultType"], "complete")
        self.assertEqual(result["supportedVersions"], list(mcp.VERSIONS))
        self.assertIn("tools", result["capabilities"])
        tool = self.dispatch(request("tools/list"))["result"]["tools"][0]
        self.assertIn("outputSchema", tool)
        for version in mcp.LEGACY:
            result = self.dispatch({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                    "params": {"protocolVersion": version}})["result"]
            self.assertEqual(result["protocolVersion"], version)
            self.assertNotIn("resultType", result)
            tools = self.dispatch({"jsonrpc": "2.0", "id": 0, "method": "tools/list"},
                                  headers={"MCP-Protocol-Version": version})
            self.assertEqual(tools["result"], {"tools": [DEFINITION]})

    def test_discovery_and_tool_list_serialize_private_cache_hints(self, catalogue):
        for method, tools in (("server/discover", []), ("tools/list", []),
                              ("tools/list", list(registry.DEFINITIONS))):
            with self.subTest(method=method, tool_count=len(tools)):
                catalogue.return_value = tools
                body = request(method)
                body["id"] = 0
                response = self.dispatch(body)
                self.assertEqual(response["id"], 0)
                result = response["result"]
                self.assertEqual(result["resultType"], "complete")
                self.assertIs(type(result["ttlMs"]), int)
                self.assertEqual(result["ttlMs"], 0)
                self.assertEqual(result["cacheScope"], "private")
                if method == "tools/list":
                    self.assertEqual(result["tools"], tools)

    def test_validation_precedes_execution_and_signals_supported_versions(self, _):
        body = request("tools/call", {"name": "web_search", "arguments": {"query": "docs"}})
        with patch("internal_tools.http_api.registry.execute") as execute:
            for name in ("Mcp-Name", "Mcp-Method", "MCP-Protocol-Version"):
                headers = transport_headers(body, "")
                headers.pop(name)
                self.assertEqual(self.dispatch(body, 400, headers)["error"]["code"], -32020)
                headers[name] = "bad"
                self.assertEqual(self.dispatch(body, 400, headers)["error"]["code"], -32020)
            del body["params"]["_meta"][mcp.PREFIX+"clientCapabilities"]
            self.assertEqual(self.dispatch(body, 400)["error"]["code"], -32602)
            execute.assert_not_called()
        unknown = self.dispatch(request("tools/list", version="2099-01-01"), 400)["error"]
        self.assertEqual(unknown["code"], -32022)
        self.assertIn(mcp.LATEST, unknown["data"]["supported"])
        self.assertEqual(self.dispatch(request("unknown"), 404)["error"]["code"], -32601)

    def test_structured_tool_response_and_stdio_name_encoding(self, _):
        for name in ("含中文", "=?base64?Zm9v?="):
            body = request("tools/call", {"name": name})
            self.assertEqual(mcp.mirrored_name(transport_headers(body, "")["Mcp-Name"]), name)
        body = request("tools/call", {"name": "web_search", "arguments": {"query": "docs"}})
        with patch("internal_tools.http_api.registry.execute", return_value={"name": "web_search", "output": {}}):
            result = self.dispatch(body)["result"]
        self.assertEqual(result["resultType"], "complete")
        self.assertNotIn("ttlMs", result)
        self.assertNotIn("cacheScope", result)
        self.assertEqual(json.loads(result["content"][0]["text"]), result["structuredContent"])
        body["params"]["arguments"] = {"query": "   "}
        result = self.dispatch(body)["result"]
        self.assertTrue(result["isError"])
        self.assertEqual(result["structuredContent"]["error"]["code"], "invalid_arguments")
        self.assertEqual(result["resultType"], "complete")
