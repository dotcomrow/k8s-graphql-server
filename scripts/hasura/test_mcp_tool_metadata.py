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

    def test_generates_internal_tools_with_app_scope(self):
        bindings = {
            "cloud_billing_api": "getbillingsummary",
            "directus_api": "createitemsplatformnotificationtemplates",
            "platform_deploy_api": "canceloperation",
            "platform_notification_api": "previewnotificationtemplate",
            "runtime_status_api": "hasurafetchruntimestatus",
            "vm_stats_api": "getstatssnapshot",
        }
        for api, action in bindings.items():
            with self.subTest(api=api):
                value = json.loads(describe(api, action, "get", {}, {}, {}, ()).removeprefix(prefix))
                self.assertEqual(value["apps"], ["internal"])
        for operation in ("getplatformdeploysecrets", "saveplatformdeploysecrets"):
            self.assertIsNone(describe("platform_deploy_api", operation, "get", {}, {}, {}, ()))

    def test_hasura_envelope_only_accepts_application_inputs(self):
        operation = {
            "requestBody": {"required": True, "content": {"application/json": {"schema": {
                "type": "object", "properties": {
                    "action": {"type": "object", "additionalProperties": True},
                    "input": {"type": "object", "properties": {"system_id": {"type": "string"}}},
                    "session_variables": {"type": "object", "additionalProperties": True},
                },
            }}}},
        }
        result = describe("vm_stats_api", "hasurafetchstats", "post", {}, {}, operation, (), "/hasura/actions/stats")
        value = json.loads(result.removeprefix(prefix))["inputSchema"]
        self.assertEqual(value["required"], ["body"])
        self.assertEqual(list(value["properties"]["body"]["properties"]), ["input"])
        self.assertEqual(value["properties"]["body"]["required"], ["input"])

    def test_directus_patch_keeps_json_fields_and_uses_relationship_ids(self):
        spec = {"components": {"schemas": {"Related": {
            "type": "object", "x-collection": "related",
            "properties": {"id": {"type": "string"}, "private_details": {"type": "string"}},
        }}}}
        schema = {"type": "object", "required": ["name"], "properties": {
            "name": {"type": "string"},
            "metadata": {"nullable": True},
            "computed": {"type": "integer", "readOnly": True},
            "related_id": {"oneOf": [
                {"type": "string", "format": "uuid"}, {"$ref": "#/components/schemas/Related"},
            ]},
        }}
        operation = {"requestBody": {"required": True, "content": {"application/json": {"schema": schema}}}}
        result = describe("directus_api", "updatesingleitemsplatformapps", "patch", spec, {}, operation, (), "/items/platform_apps/{id}")
        body = json.loads(result.removeprefix(prefix))["inputSchema"]["properties"]["body"]
        self.assertNotIn("required", body)
        self.assertEqual(body["properties"], {
            "metadata": {}, "name": {"type": "string"}, "related_id": {"oneOf": [{"type": "string"}]},
        })

    def test_publication_does_not_guess_auth_or_unsupported_schemas(self):
        operation = {"parameters": [{"in": "header", "name": "Authorization", "required": True, "schema": {"type": "string"}}]}
        self.assertIsNone(describe("research_api", "fetch", "get", {}, {}, operation, ()))
        operation = {"requestBody": {"$ref": "https://unrelated.example.test/schema"}}
        self.assertIsNone(describe("research_api", "fetch", "post", {}, {}, operation, ()))
        self.assertIsNone(describe("directus_api", "deleteitems", "delete", {}, {}, {}, ()))


if __name__ == "__main__":
    unittest.main()
