import io
import json
from pathlib import Path
import ssl
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from uuid import UUID

import export_unifi as app


def uid(number):
    return str(UUID(int=number))


def page(*rows, offset=0, total=None):
    return {"offset": offset, "count": len(rows), "limit": 100,
            "totalCount": len(rows) if total is None else total, "data": list(rows)}


def policy(number, enabled, origin, index):
    return {"id": uid(number), "enabled": enabled, "index": index,
            "metadata": {"origin": origin}, "name": f"Rule {number}",
            "source": {"zoneId": uid(2)}, "destination": {"zoneId": uid(3)},
            "action": {"type": "ALLOW" if enabled else "BLOCK"}}


def fake_gateway():
    api = app.Api("https://gateway.test", "test-key", ssl.create_default_context())
    path = f"sites/{uid(1)}/"
    responses = {
        "sites": page({"id": uid(1), "name": "Home", "internalReference": "default"}),
        path + "networks": page({"id": uid(4)}),
        path + f"networks/{uid(4)}": {
            "id": uid(4), "name": "Trusted", "vlanId": 10, "enabled": True, "zoneId": uid(2),
            "ipv4Configuration": {"hostIpAddress": "10.0.10.1", "prefixLength": 24},
            "nested": {"clientSecret": "secret-value", "lastSeen": 123,
                       "label": "contains test-key"},
        },
        path + f"networks/{uid(4)}/references": {"referenceResources": [
            {"resourceType": "CLIENT", "referenceCount": 42},
            {"resourceType": "STATIC_ROUTE", "referenceCount": 1}]},
        path + "firewall/zones": page(
            {"id": uid(3), "name": "IoT", "networkIds": []},
            {"id": uid(2), "name": "Trusted", "networkIds": [uid(4)]}),
        path + "firewall/policies": page(policy(5, True, "USER_DEFINED", 2),
                                         policy(6, False, "USER_DEFINED", 1),
                                         policy(7, True, "SYSTEM_DEFINED", 3)),
        path + "firewall/policies/ordering": {"orderedFirewallPolicyIds": {
            "beforeSystemDefined": [uid(6), uid(5)], "afterSystemDefined": []}},
        path + "dns/policies": page(
            {"id": uid(8), "type": "TXT_RECORD", "text": "dns-verification-token"}),
        path + "traffic-matching-lists": page({"id": uid(9), "name": "Web ports", "type": "PORTS", "ports": [443]}),
    }

    def send(request, timeout):
        assert request.get_method() == "GET"
        assert request.get_header("X-api-key") == "test-key"
        assert timeout == 30
        request_path, _, query = request.full_url.split("/integration/v1/")[1].partition("?")
        if request_path.endswith("/ordering"):
            assert query == f"sourceFirewallZoneId={uid(2)}&destinationFirewallZoneId={uid(3)}"
        response = responses[request_path]
        if isinstance(response, int):
            raise HTTPError(request.full_url, response, "", {}, None)
        return io.BytesIO(json.dumps(response).encode())

    return api, path, responses, send


class ExportTests(unittest.TestCase):
    def test_configuration_and_summary(self):
        api, _, _, send = fake_gateway()
        with patch.object(api.opener, "open", side_effect=send):
            snapshot = app.export(api, "default", {})
        self.assertEqual(snapshot["networks"][0]["nested"], {"label": "contains [redacted]"})
        self.assertNotIn("text", snapshot["dns_policies"][0])
        self.assertEqual(snapshot["traffic_matching_lists"][0]["ports"], [443])
        self.assertEqual(snapshot["network_references"][uid(4)], [
            {"resourceType": "STATIC_ROUTE", "referenceCount": 1}])
        self.assertEqual(snapshot["firewall_ordering"][0]["before_system_defined"], [uid(6), uid(5)])
        rendered = app.summary(snapshot)
        self.assertIn("| Trusted | — | 2 / 1 |", rendered)
        self.assertLess(rendered.index("Rule 6"), rendered.index("Rule 5"))
        self.assertIn("10.0.10.1/24", rendered)

    def test_unsupported_on_baseline_and_disappearance(self):
        api, path, responses, send = fake_gateway()
        with patch.object(api.opener, "open", side_effect=send):
            previous = app.export(api, None, {})
            responses[path + "dns/policies"] = 404
            self.assertEqual(app.export(api, None, {})["unavailable"], ["dns_policies"])
            with self.assertRaises(app.ApiError):
                app.export(api, None, previous)
            responses[path + "dns/policies"] = 403
            with self.assertRaises(app.ApiError):
                app.export(api, None, {})

    def test_skip_failing_references_on_first_backup(self):
        api, path, responses, send = fake_gateway()
        ref_path = path + f"networks/{uid(4)}/references"
        with patch.object(api.opener, "open", side_effect=send) as opener:
            previous = app.export(api, None, {})
            responses[ref_path] = 500
            with self.assertRaises(app.ApiError):
                app.export(api, None, {})
            opener.reset_mock()
            snapshot = app.export(api, None, {}, skip_network_references=True)
            requested_urls = [call.args[0].full_url for call in opener.call_args_list]
            self.assertFalse(any(url.endswith("/references") for url in requested_urls))
            self.assertEqual(snapshot["skipped"], ["network_references"])
            self.assertNotIn("network_references", snapshot)
            self.assertIn("network_references", app.summary(snapshot))
            for collection in ("networks", "firewall_zones", "firewall_policies",
                               "firewall_ordering", "dns_policies", "traffic_matching_lists"):
                self.assertEqual(snapshot[collection], previous[collection])
            with self.assertRaisesRegex(app.ExportError, "previous snapshot"):
                app.export(api, None, previous, skip_network_references=True)

    def test_pagination_and_later_http_failure(self):
        api, _, _, _ = fake_gateway()
        first = page({"id": uid(2)}, total=2)
        second = page({"id": uid(1)}, offset=1, total=2)
        with patch.object(api, "get", side_effect=[first, second]) as get:
            self.assertEqual([row["id"] for row in api.pages("sites")], [uid(1), uid(2)])
            get.assert_called_with("sites", offset=1, limit=100)
        with patch.object(api, "get", side_effect=[first, app.ApiError(404, "sites")]):
            with self.assertRaisesRegex(app.ExportError, "Pagination failed"):
                api.pages("sites")
        with patch.object(api, "get", side_effect=[first, page(offset=1, total=2)]):
            with self.assertRaisesRegex(app.ExportError, "stopped early"):
                api.pages("sites")

    def test_site_missing_or_ambiguous_and_redirect_blocked(self):
        api, _, responses, send = fake_gateway()
        self.assertIsNone(app.NoRedirect().redirect_request(None, None, 302, "", {}, ""))
        responses["sites"]["data"].append({"id": uid(10), "name": "Other"})
        responses["sites"].update(count=2, totalCount=2)
        with patch.object(api.opener, "open", side_effect=send):
            with self.assertRaisesRegex(app.ExportError, "Expected one site"):
                app.export(api, None, {})
            with self.assertRaisesRegex(app.ExportError, "Expected one site"):
                app.export(api, "unknown", {})

    def test_firewall_guide_tracks_rule_changes(self):
        api, _, _, send = fake_gateway()
        with patch.object(api.opener, "open", side_effect=send):
            snapshot = app.export(api, None, {})
        before = app.firewall_guide(snapshot)
        self.assertIn("## Trusted", before)
        self.assertIn("Web ports", before)
        self.assertLess(before.index("Rule 6"), before.index("Rule 5"))
        snapshot["firewall_policies"][0]["name"] = "Updated rule"
        snapshot["firewall_ordering"][0]["before_system_defined"].reverse()
        after = app.firewall_guide(snapshot)
        self.assertIn("Updated rule", after)
        self.assertLess(after.index("Updated rule"), after.index("Rule 6"))

    def test_failed_export_and_publish_keep_previous_generation(self):
        api, path, responses, send = fake_gateway()
        with tempfile.TemporaryDirectory() as temp, patch.object(api.opener, "open", side_effect=send):
            output = Path(temp) / "backup"
            previous = app.export(api, None, {})
            app.publish(output, previous)
            saved = {p.name: p.read_bytes() for p in output.iterdir()}
            responses[path + "firewall/policies/ordering"] = 500
            with self.assertRaises(app.ApiError):
                app.publish(output, app.export(api, None, previous))
            changed = {**previous, "site": {**previous["site"], "name": "Updated"}}
            with patch.object(app.ctypes, "CDLL", return_value=object()):
                with self.assertRaisesRegex(app.ExportError, "Atomic directory exchange failed"):
                    app.publish(output, changed)
            self.assertEqual({p.name: p.read_bytes() for p in output.iterdir()}, saved)
            app.publish(output, previous)
            self.assertEqual({p.name: p.read_bytes() for p in output.iterdir()}, saved)
            app.publish(output, changed)
            self.assertIn("# Updated network configuration", (output / "SUMMARY.md").read_text())
            self.assertEqual(json.loads((output / "configuration.json").read_text()), changed)


if __name__ == "__main__":
    unittest.main()
