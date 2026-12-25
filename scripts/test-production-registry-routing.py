#!/usr/bin/env python3
"""Regression tests for operational registry isolation; no network or cluster required."""
import ast
import json
import re
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "https://cloudflare-mfe-module-registry-service.suncoast.systems"
RETIRED = (
    "platform.registry.preview.inventory.read",
    "platform.registry.preview.detail.read",
    "platform.registry.auth-app.update",
    "platform.registry.mfe.promote",
)

def script(manifest, filename):
    docs = list(yaml.safe_load_all((ROOT / "manifests" / manifest).read_text()))
    source = next(d["data"][filename] for d in docs if d and filename in d.get("data", {}))
    compile(source, filename, "exec")
    return source, docs

def worker_namespace(source):
    # Load the actual implementation without importing Kafka or starting the worker.
    names = {
        "OperationError", "NoRegistryRedirect", "read_registry_inventory",
        "read_registry_detail", "fetch_registry", "write_registry", "dispatch",
    }
    tree = ast.parse(source)
    nodes = [
        node for node in tree.body
        if getattr(node, "name", None) in names
        or (isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id.startswith("REGISTRY_")
            for target in node.targets
        ))
    ]
    scope = {"json": json, "re": re, "urllib": urllib, "datetime": datetime, "timezone": timezone}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "worker.py", "exec"), scope)
    return scope

class RegistryIsolation(unittest.TestCase):
    def setUp(self):
        self.source, self.docs = script("graphql-platform-operation-worker.yaml", "worker.py")
        self.ns = worker_namespace(self.source)

    def respond(self, payload):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = json.dumps(payload).encode()
        return response

    def test_both_operational_channels_use_production(self):
        for channel in ("preview", "prod"):
            with patch("urllib.request.build_opener") as build:
                build.return_value.open.return_value = self.respond({"items": [], "total": 0})
                self.ns["dispatch"]("platform.registry.inventory.read", {
                    "collection": "modules", "filter": channel,
                }, "request", {})
                url = build.return_value.open.call_args.args[0].full_url
                self.assertEqual(urllib.parse.urlsplit(url).netloc, urllib.parse.urlsplit(ORIGIN).netloc)
                self.assertEqual(urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["channel"], [channel])

    def test_legacy_operations_fail_closed_without_network(self):
        with patch("urllib.request.build_opener") as build:
            for op in RETIRED:
                with self.subTest(op=op), self.assertRaises(self.ns["OperationError"]) as raised:
                    self.ns["dispatch"](op, {}, "request", {}, metadata={"registry_preview_write_allowed": True})
                self.assertEqual(raised.exception.code, "REGISTRY_SANDBOX_ONLY")
            build.assert_not_called()

    def test_production_detail_preserves_signed_promotion_availability(self):
        with patch("urllib.request.build_opener") as build:
            build.return_value.open.return_value = self.respond({
                "module": {"module_key": "signal"},
                "versions": [], "versions_total": 0,
                "queued_production_promotion": True,
            })
            result = self.ns["dispatch"]("platform.registry.detail.read", {
                "collection": "modules", "key": "signal",
            }, "request", {}, metadata={"registry_production_promotion_allowed": True})
            self.assertEqual(result["allowed_actions"], ["mfe.promote-production"])
            self.assertTrue(build.return_value.open.call_args.args[0].full_url.startswith(ORIGIN + "/api/modules/signal?"))

    def test_signed_promotion_keeps_production_route_and_channel_direction(self):
        payload = {"module_key": "signal", "module_version": "sha-test", "source_channel": "preview", "target_channel": "prod"}
        options = {"expires_at": (datetime.now(timezone.utc) + timedelta(seconds=30)).isoformat()}
        with patch("urllib.request.build_opener") as build:
            build.return_value.open.return_value = self.respond({"ok": True})
            self.ns["dispatch"]("platform.registry.mfe.promote-production", payload, "request", {},
                                client_id="github:test", options=options, authorization="test-signed-grant")
            request = build.return_value.open.call_args.args[0]
            self.assertEqual(request.full_url, ORIGIN + "/v1/internal-production/modules/promote")
            self.assertEqual(request.headers["Authorization"], "Bearer test-signed-grant")
            self.assertEqual(json.loads(request.data), payload)
        with patch("urllib.request.build_opener") as build:
            with self.assertRaises(self.ns["OperationError"]):
                self.ns["dispatch"]("platform.registry.mfe.promote-production",
                    {**payload, "source_channel": "prod", "target_channel": "preview"},
                    "request", {}, client_id="github:test", options=options, authorization="test")
            build.assert_not_called()

    def test_admission_and_authorizer_retire_preview_and_worker_has_no_credential(self):
        publisher, _ = script("graphql-async-request-publisher.yaml", "publisher.py")
        authorizer, _ = script("gravitee-hasura-sync.yaml", "sync.py")
        self.assertIn('raise RequestError(403, "The separate registry preview deployment is UI-only")', publisher)
        self.assertNotIn('internal-registry-preview-write', publisher)
        self.assertNotIn('internal-registry-preview-write', authorizer)
        for op in RETIRED:
            self.assertIn(f'"{op}"', publisher)
            self.assertNotIn(f'"{op}"', authorizer)
        self.assertNotIn("cloudflare-mfe-module-registry-service-preview", self.source)
        self.assertNotIn("preview-registry-writer", json.dumps(self.docs))

if __name__ == "__main__":
    unittest.main()
