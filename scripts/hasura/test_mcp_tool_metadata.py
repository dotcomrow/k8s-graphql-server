import json
from pathlib import Path
import unittest

import yaml

manifest = Path(__file__).resolve().parents[2] / "manifests" / "gravitee-hasura-sync.yaml"
scope = {}
for document in yaml.safe_load_all(manifest.read_text()):
    script = document.get("data", {}).get("mcp_tool_metadata.py")
    if script:
        exec(compile(script, str(manifest), "exec"), scope)
        break
describe = scope["tool_metadata"]
prefix = scope["MARKER"]


class McpMetadataTest(unittest.TestCase):
    def test_bound_operation_uses_resolved_parameters_and_discards_admin_headers(self):
        spec = {"components": {"parameters": {
            "Filter": {
                "in": "query", "name": "filter",
                "content": {"application/json": {"schema": {"type": "object", "example": {"status": "draft"}}}},
            },
        }}}
        operation = {"summary": "Read app operations", "parameters": [
            {"$ref": "#/components/parameters/Filter"},
            {"in": "header", "name": "X-Hasura-Admin-Secret", "schema": {"type": "string"}},
            {"in": "query", "name": "limit", "schema": {"type": "integer", "maximum": 100}},
        ]}
        value = json.loads(describe("directus_api", "readitemsplatformappoperations", "get", spec, {}, operation, ()).removeprefix(prefix))
        self.assertEqual(value["apps"], ["internal"])
        self.assertEqual(value["jsonQueryParameters"], ["filter"])
        self.assertEqual(value["inputSchema"]["properties"]["query"]["properties"], {
            "filter": {"type": "object"}, "limit": {"type": "integer", "maximum": 100},
        })
        self.assertNotIn("draft", json.dumps(value))
        self.assertNotIn("Hasura", json.dumps(value))

    def test_api_bindings_can_be_narrowed_and_shared_endpoints_can_bind_directly(self):
        operation = {"x-suncoast-mcp": {"apps": ["new-app", "unrelated-app"]}}
        value = json.loads(describe("new_api", "fetch", "get", {}, {}, operation, ["new-app", "other"]).removeprefix(prefix))
        self.assertEqual(value["apps"], ["new-app"])
        shared = json.loads(describe("shared_api", "fetch", "get", {}, {}, operation, []).removeprefix(prefix))
        self.assertEqual(shared["apps"], ["new-app", "unrelated-app"])
        self.assertIsNone(describe("new_api", "fetch", "get", {}, {}, {}, []))
        self.assertIsNone(describe("research_api", "fetch", "get", {}, {}, {"x-suncoast-mcp": False}, []))

    def test_publication_does_not_guess_auth_or_unsupported_schemas(self):
        operation = {"parameters": [{"in": "header", "name": "Authorization", "required": True, "schema": {"type": "string"}}]}
        self.assertIsNone(describe("research_api", "fetch", "get", {}, {}, operation, ()))
        operation = {"requestBody": {"$ref": "https://unrelated.example.test/schema"}}
        self.assertIsNone(describe("research_api", "fetch", "post", {}, {}, operation, ()))
        self.assertIsNone(describe("directus_api", "deleteitems", "delete", {}, {}, {}, ()))


if __name__ == "__main__":
    unittest.main()
