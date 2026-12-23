#!/usr/bin/env python3
"""Export configuration from the local UniFi Network Integration API."""
import argparse
import ctypes
import fcntl
import json
import os
from pathlib import Path
import re
import ssl
import sys
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPSHandler, HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import UUID


ROOT = Path(__file__).resolve().parent
BACKUP = ROOT / "backup"
UNSUPPORTED = {404, 405, 501}
FILTERED_KEYS = re.compile(
    r"password|passphrase|passcode|preshared|privatekey|apikey|token|secret|credential|"
    r"authorization|cookie|communitystring|sharedkey|sshkey|accesskey|"
    r"statistics|lastseen|uptime|packetcount|bytecount|hitcount"
)


class ExportError(Exception):
    pass


class ApiError(ExportError):
    def __init__(self, status, path):
        self.status = status
        super().__init__(f"HTTP {status} from {path}")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Api:
    def __init__(self, origin, key, context):
        url = urlsplit(origin)
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or url.path not in ("", "/") or url.query or url.fragment):
            raise ExportError("UNIFI_URL must be a bare HTTPS console origin")
        if not key:
            raise ExportError("UNIFI_API_KEY is missing")
        self.base = origin.rstrip("/") + "/proxy/network/integration/v1/"
        self.key = key
        self.opener = build_opener(ProxyHandler({}), HTTPSHandler(context=context), NoRedirect())

    def get(self, path, **params):
        url = self.base + path
        if params:
            url += "?" + urlencode(params)
        request = Request(url, headers={"X-API-Key": self.key, "Accept": "application/json"},
                          method="GET")
        try:
            with self.opener.open(request, timeout=30) as response:
                result = json.load(response)
        except HTTPError as exc:
            status = exc.code
            exc.close()
            raise ApiError(status, path) from None
        except (URLError, TimeoutError, OSError, ValueError):
            raise ExportError(f"Request or JSON decoding failed for {path}") from None
        if not isinstance(result, dict):
            raise ExportError(f"Expected a JSON object from {path}")
        return result

    def pages(self, path):
        rows = []
        seen = set()
        expected = None
        while True:
            offset = len(rows)
            try:
                page = self.get(path, offset=offset, limit=100)
            except ApiError as exc:
                if offset:
                    raise ExportError(f"Pagination failed after {offset} records for {path}") from exc
                raise
            total = page.get("totalCount")
            data = page.get("data")
            if (type(total) is not int or total < 0 or not isinstance(data, list)
                    or page.get("offset") != offset or page.get("count") != len(data)
                    or offset + len(data) > total or (expected is not None and total != expected)):
                raise ExportError(f"Inconsistent pagination for {path}")
            expected = total
            for row in data:
                row_id = entity_id(row)
                if row_id in seen:
                    raise ExportError(f"Duplicate record in {path}")
                seen.add(row_id)
                rows.append(row)
            if len(rows) == total:
                return sorted(rows, key=entity_id)
            if not data:
                raise ExportError(f"Pagination stopped early for {path}")


def entity_id(row):
    try:
        value = row["id"]
        UUID(value)
    except (KeyError, ValueError, AttributeError, TypeError):
        raise ExportError("API record is missing a valid UUID") from None
    return value


def clean(value, api_key):
    if isinstance(value, dict):
        return {
            clean(key, api_key): clean(item, api_key)
            for key, item in value.items()
            if not FILTERED_KEYS.search(re.sub(r"[^a-z0-9]", "", key.lower()))
            and not (value.get("type") == "TXT_RECORD" and key == "text")
        }
    if isinstance(value, list):
        return [clean(item, api_key) for item in value]
    if isinstance(value, str) and api_key:
        return value.replace(api_key, "[redacted]")
    return value


def export(api, selector, previous, *, skip_network_references=False):
    if skip_network_references and "network_references" in previous:
        raise ExportError("Skipping network references would remove them from the previous snapshot")
    sites = api.pages("sites")
    matches = [row for row in sites if not selector or selector in (
        row["id"], row.get("name"), row.get("internalReference"))]
    if len(matches) != 1:
        raise ExportError("Expected one site. Set UNIFI_SITE to its ID, name, or internal reference.")
    site = matches[0]
    if previous and previous["site"]["id"] != site["id"]:
        raise ExportError("Discovered site differs from the saved snapshot")
    prefix = f"sites/{entity_id(site)}/"

    def listing(path):
        return api.pages(prefix + path)

    def details(path):
        records = []
        for row in listing(path):
            identifier = entity_id(row)
            record = api.get(f"{prefix}{path}/{identifier}")
            if entity_id(record) != identifier:
                raise ExportError(f"Detail ID mismatch for {path}")
            records.append(record)
        return records

    networks = details("networks")
    zones = listing("firewall/zones")
    policies = listing("firewall/policies")
    snapshot = {"site": site, "networks": networks, "firewall_zones": zones,
                "firewall_policies": policies, "unavailable": []}

    # Only an initial collection request can establish baseline unavailability.
    for name, path in (("dns_policies", "dns/policies"),
                       ("traffic_matching_lists", "traffic-matching-lists")):
        try:
            snapshot[name] = listing(path)
        except ApiError as exc:
            if exc.status not in UNSUPPORTED or name in previous:
                raise
            snapshot["unavailable"].append(name)

    pairs = {}
    zone_ids = {entity_id(zone) for zone in zones}
    for policy in policies:
        pair = (policy["source"]["zoneId"], policy["destination"]["zoneId"])
        if not set(pair) <= zone_ids:
            raise ExportError("Firewall policy references an unlisted zone")
        if type(policy["index"]) is not int or type(policy["enabled"]) is not bool:
            raise ExportError("Firewall policy is missing its index or enabled state")
        pairs.setdefault(pair, []).append(policy)

    orders = []
    for (source, destination), rules in sorted(pairs.items()):
        order = api.get(prefix + "firewall/policies/ordering",
                        sourceFirewallZoneId=source, destinationFirewallZoneId=destination)
        groups = order["orderedFirewallPolicyIds"]
        before, after = groups["beforeSystemDefined"], groups["afterSystemDefined"]
        if not isinstance(before, list) or not isinstance(after, list):
            raise ExportError("Invalid firewall ordering response")
        ids = before + after
        listed = {rule["id"]: rule["metadata"]["origin"] for rule in rules}
        user_ids = {rule_id for rule_id, origin in listed.items() if origin == "USER_DEFINED"}
        if (len(ids) != len(set(ids)) or not user_ids <= set(ids)
                or any(rule_id not in listed or listed[rule_id] == "SYSTEM_DEFINED" for rule_id in ids)):
            raise ExportError("Firewall ordering disagrees with listed policies")
        orders.append({"source_zone_id": source, "destination_zone_id": destination,
                       "before_system_defined": before, "after_system_defined": after})
    snapshot["firewall_ordering"] = orders

    if skip_network_references:
        snapshot["skipped"] = ["network_references"]
        return clean(snapshot, api.key)

    references = {}
    missing_references = 0
    for network in networks:
        identifier = network["id"]
        path = f"{prefix}networks/{identifier}/references"
        try:
            response = api.get(path)
        except ApiError as exc:
            if exc.status not in UNSUPPORTED or "network_references" in previous:
                raise
            missing_references += 1
            continue
        resources = []
        for resource in response["referenceResources"]:
            if resource["resourceType"] in {"STATIC_ROUTE", "OSPF_ROUTE", "NAT_RULE", "SD_WAN", "WAN"}:
                if "references" in resource:
                    resource["references"] = sorted(resource["references"],
                                                     key=lambda item: item["referenceId"])
                resources.append(resource)
        references[identifier] = sorted(resources, key=lambda item: item["resourceType"])
    if missing_references:
        if references:
            raise ExportError("Network references are only partially available")
        snapshot["unavailable"].append("network_references")
    else:
        snapshot["network_references"] = references

    return clean(snapshot, api.key)


def markdown(value):
    return (str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace("|", "&#124;").replace("`", "&#96;").replace("\\", "&#92;")
            .replace("\n", " ").replace("\r", " "))


def summary(snapshot):
    zones = snapshot["firewall_zones"]
    names = {zone["id"]: zone["name"] for zone in zones}
    memberships = {}
    for zone in zones:
        for network in zone["networkIds"]:
            memberships.setdefault(network, []).append(zone["name"])
    rules = snapshot["firewall_policies"]
    pairs = {}
    for rule in rules:
        key = (rule["source"]["zoneId"], rule["destination"]["zoneId"])
        pairs.setdefault(key, []).append(rule)
    orders = {(row["source_zone_id"], row["destination_zone_id"]): row
              for row in snapshot["firewall_ordering"]}

    lines = ["# " + markdown(snapshot["site"]["name"]) + " network configuration", "",
             "The [JSON snapshot](configuration.json) contains identifiers, match criteria, "
             "and API ordering arrays for offline review.", "", "## Networks", "",
             "| Network | VLAN | Zone | IPv4 gateway / prefix | Enabled |",
             "| --- | --- | --- | --- | --- |"]
    for network in sorted(snapshot["networks"], key=lambda row: (row["vlanId"], row["id"])):
        ipv4 = network.get("ipv4Configuration") or {}
        gateway = f'{ipv4["hostIpAddress"]}/{ipv4["prefixLength"]}' if ipv4.get("hostIpAddress") else "—"
        zone = names.get(network.get("zoneId"), network.get("zoneId")) or ", ".join(
            sorted(memberships.get(network["id"], ()))) or "—"
        lines.append("| " + " | ".join(map(markdown, (
            network["name"], network["vlanId"], zone, gateway,
            "yes" if network["enabled"] else "no"))) + " |")

    lines += ["", "## Zone-to-zone firewall matrix", "",
              "Each cell shows enabled and disabled policy counts. Empty pairs have a dash. "
              "Counts do not describe effective access.", "",
              "| Source → destination | " + " | ".join(markdown(z["name"]) for z in zones) + " |",
              "| " + " | ".join(["---"] * (len(zones) + 1)) + " |"]
    for source in zones:
        cells = [markdown(source["name"])]
        for destination in zones:
            policies = pairs.get((source["id"], destination["id"]), ())
            enabled = sum(rule["enabled"] for rule in policies)
            cells.append(f"{enabled} / {len(policies) - enabled}" if policies else "—")
        lines.append("| " + " | ".join(cells) + " |")

    lines += ["", "## Firewall policies", "",
              "The API supplies before-system and after-system sequences for each listed pair. "
              "Other policies are shown by returned index. This is a configuration inventory, "
              "and overlapping matches require reviewing the JSON.", ""]
    for pair, policies in sorted(pairs.items()):
        lines += [f"### {markdown(names[pair[0]])} → {markdown(names[pair[1]])}", "",
                  "| Placement | Index | Policy | Action | Origin | Enabled | ID |",
                  "| --- | --- | --- | --- | --- | --- | --- |"]
        order = orders[pair]
        by_id = {rule["id"]: rule for rule in policies}
        for placement, identifier in ordered_policies(order, by_id):
            rule = by_id[identifier]
            label = f"{placement.split()[0]} system" if placement else "By index"
            lines.append("| " + " | ".join(map(markdown, (
                label, rule["index"], rule["name"], rule["action"]["type"],
                rule["metadata"]["origin"], "yes" if rule["enabled"] else "no",
                identifier))) + " |")
        lines.append("")
    if snapshot["unavailable"]:
        lines += ["## API collections unavailable on this console", "",
                  ", ".join(snapshot["unavailable"]), ""]
    if snapshot.get("skipped"):
        lines += ["## API collections skipped by configuration", "",
                  ", ".join(snapshot["skipped"]), ""]
    return "\n".join(lines).rstrip() + "\n"


def firewall_guide(snapshot):
    zones = {zone["id"]: zone for zone in snapshot["firewall_zones"]}
    networks = {network["id"]: network for network in snapshot["networks"]}
    objects = {item["id"]: item for item in snapshot.get("traffic_matching_lists", [])}
    orders = {(row["source_zone_id"], row["destination_zone_id"]): row
              for row in snapshot["firewall_ordering"]}

    def single_network(zone_id):
        members = zones[zone_id]["networkIds"]
        return members[0] if len(members) == 1 and members[0] in networks else None

    def describe(value):
        if isinstance(value, dict):
            return ", ".join(f"{key}={describe(item)}" for key, item in sorted(value.items()))
        if isinstance(value, list):
            return ", ".join(describe(item) for item in value)
        if isinstance(value, str):
            return f'{objects[value]["name"]} ({value})' if value in objects else value
        return json.dumps(value)

    groups = {}
    rules = snapshot["firewall_policies"]
    for rule in rules:
        pair = (rule["source"]["zoneId"], rule["destination"]["zoneId"])
        network_id = single_network(pair[0]) or single_network(pair[1])
        groups.setdefault(network_id, {}).setdefault(pair, {})[rule["id"]] = rule

    lines = ["# UniFi firewall rule recovery reference", "",
             f"This guide documents {len(rules)} policies from the accompanying snapshot. "
             "Each rule includes its API ID for lookup. [Configuration snapshot](configuration.json)", "",
             "Recreate zone memberships and traffic matching lists first. Restore user-defined "
             "policies in their recorded order and compare the system-defined and derived policies "
             "with what UniFi generates. [Recovery guidance](../README.md#recovery)", "",
             "Before and After give the position in the ordering lists for each directional zone pair. "
             "The API index is shown for every rule. Any in a match field means the zone applies "
             "without an additional filter.", "",
             "## Traffic matching lists", ""]
    for item in sorted(objects.values(), key=lambda row: (row["name"], row["id"])):
        definition = {key: value for key, value in item.items() if key not in {"name", "id"}}
        lines.append(f'- **{markdown(item["name"])}** — {markdown(describe(definition))}')
    if not objects:
        lines.append("The snapshot contains no traffic matching lists.")

    network_ids = sorted(networks, key=lambda key: (networks[key]["vlanId"], key))
    for network_id in [*network_ids, None]:
        if network_id is None:
            if None not in groups:
                continue
            lines += ["", "## Other zone pairs"]
        else:
            network = networks[network_id]
            zone_names = sorted(zone["name"] for zone in zones.values()
                                if network_id in zone["networkIds"])
            lines += ["", f'## {markdown(network["name"])}', "",
                      f'VLAN {network["vlanId"]} · Zone {markdown(", ".join(zone_names) or "—")}']
        pairs = groups.get(network_id, {})
        if not pairs:
            lines += ["", "See the other sections for policies involving this network's zone."]
        for pair in sorted(pairs, key=lambda ids: tuple((zones[i]["name"], i) for i in ids)):
            by_id = pairs[pair]
            source, destination = (markdown(zones[i]["name"]) for i in pair)
            lines += ["", f"### {source} → {destination}", "",
                      "| Placement / index | Policy | Origin | Enabled | Action | Source match | Destination match | Other settings |",
                      "| --- | --- | --- | --- | --- | --- | --- | --- |"]
            for placement, identifier in ordered_policies(orders[pair], by_id):
                rule = by_id[identifier]
                index = rule["index"]
                position = f"{placement} / {index}" if placement else str(index)
                other = {key: value for key, value in rule.items() if key not in {
                    "id", "name", "index", "source", "destination", "action", "metadata", "enabled"
                }}
                metadata = {key: value for key, value in rule["metadata"].items() if key != "origin"}
                if metadata:
                    other["metadata"] = metadata
                cells = (position, rule["name"], rule["metadata"]["origin"],
                         "Yes" if rule["enabled"] else "No", describe(rule["action"]),
                         describe(rule["source"].get("trafficFilter") or "Any"),
                         describe(rule["destination"].get("trafficFilter") or "Any"),
                         describe(other))
                row = [markdown(value) for value in cells]
                row[1] += f'<br>`{markdown(identifier)}`'
                lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines) + "\n"


def ordered_policies(order, by_id):
    before = order["before_system_defined"]
    after = order["after_system_defined"]
    other = sorted(by_id.keys() - set(before + after), key=lambda i: (by_id[i]["index"], i))
    return [
        *((f"Before {position}", identifier) for position, identifier in enumerate(before, 1)),
        *((None, identifier) for identifier in other),
        *((f"After {position}", identifier) for position, identifier in enumerate(after, 1)),
    ]


def backup_documents(snapshot):
    return {"SUMMARY.md": summary(snapshot), "FIREWALL_RULES.md": firewall_guide(snapshot)}


def publish(destination, snapshot):
    """Stage the complete backup, then atomically exchange directories on Linux."""
    with tempfile.TemporaryDirectory(prefix=".unifi-stage-", dir=destination.parent) as temp:
        stage = Path(temp) / "backup"
        stage.mkdir()
        files = {"configuration.json": json.dumps(snapshot, sort_keys=True, indent=2,
                                                   ensure_ascii=False, allow_nan=False) + "\n",
                 **backup_documents(snapshot)}
        for name, content in files.items():
            (stage / name).write_text(content, encoding="utf-8")
        if not destination.exists():
            stage.rename(destination)
            return
        if all((destination / name).is_file() and (destination / name).read_bytes() == (stage / name).read_bytes()
               for name in files):
            return
        exchange = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
        if exchange is None or exchange(-100, os.fsencode(stage), -100,
                                        os.fsencode(destination), 2) != 0:
            raise ExportError("Atomic directory exchange failed. Use a Linux filesystem supporting renameat2.")


def settings(path):
    if path.resolve().is_relative_to(ROOT):
        raise ExportError("Keep the environment file outside the repository")
    if path.stat().st_mode & 0o077:
        raise ExportError("Restrict the environment file to its owner with chmod 600")
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if not separator or key not in {"UNIFI_URL", "UNIFI_API_KEY", "UNIFI_SITE",
                                        "UNIFI_CA_BUNDLE", "UNIFI_INSECURE",
                                        "UNIFI_SKIP_NETWORK_REFERENCES"} or key in values:
            raise ExportError("Invalid or duplicate setting in environment file")
        values[key] = value
    return values


def read_previous_backup():
    names = {path.name for path in BACKUP.iterdir()}
    if not {"SUMMARY.md", "configuration.json"} <= names <= {
        "SUMMARY.md", "configuration.json", "FIREWALL_RULES.md"
    }:
        raise ExportError("The backup directory must contain only generated files")
    return json.loads((BACKUP / "configuration.json").read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--env-file", type=Path)
    mode.add_argument("--check-docs", action="store_true", help="Check generated Markdown against local JSON")
    mode.add_argument("--refresh-docs", action="store_true", help="Regenerate Markdown from local JSON")
    args = parser.parse_args()
    try:
        if args.check_docs:
            snapshot = json.loads((BACKUP / "configuration.json").read_text(encoding="utf-8"))
            for name, expected in backup_documents(snapshot).items():
                path = BACKUP / name
                if not path.is_file() or path.read_bytes() != expected.encode("utf-8"):
                    raise ExportError(f"backup/{name} is out of date. Run python3 export_unifi.py --refresh-docs.")
            print("Backup documentation matches the configuration snapshot")
            return 0
        if args.refresh_docs:
            with (ROOT / ".unifi-export.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                publish(BACKUP, read_previous_backup())
            print("Backup documentation refreshed")
            return 0
        env = settings(args.env_file)
        skip_references = env.get("UNIFI_SKIP_NETWORK_REFERENCES", "0")
        if skip_references not in {"0", "1"}:
            raise ExportError("UNIFI_SKIP_NETWORK_REFERENCES must be 0 or 1")
        insecure = env.get("UNIFI_INSECURE", "0")
        ca = env.get("UNIFI_CA_BUNDLE") or None
        if insecure not in {"0", "1"} or (insecure == "1" and ca):
            raise ExportError("UNIFI_INSECURE must be 0 or 1 and cannot be used with a CA bundle")
        context = ssl.create_default_context()
        if ca:
            context.load_verify_locations(ca)
        if insecure == "1":
            print("TLS certificate verification explicitly disabled", file=sys.stderr)
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        api = Api(env.get("UNIFI_URL", ""), env.get("UNIFI_API_KEY", ""), context)
        with (ROOT / ".unifi-export.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            previous = read_previous_backup() if BACKUP.exists() else {}
            snapshot = export(api, env.get("UNIFI_SITE"), previous,
                              skip_network_references=skip_references == "1")
            publish(BACKUP, snapshot)
    except ExportError as exc:
        print(f"Export failed: {exc}", file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(f"Export failed: configuration, filesystem or API data error ({type(exc).__name__})",
              file=sys.stderr)
        return 1
    print("Configuration snapshot ready")
    return 0


if __name__ == "__main__":
    sys.exit(main())
