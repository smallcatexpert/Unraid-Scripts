"""Check Compose YAML without loading .env files or logging configuration values."""
import re
import sys
from pathlib import Path

import yaml
from yaml.nodes import MappingNode, ScalarNode, SequenceNode

REFERENCE = re.compile(r"\x24\{[A-Za-z_]\w*(?::?\?[^{}]*|:-)?\}")
SENSITIVE = re.compile(
    r"(?:^|[_./-])(?:user(?:name)?|login|pass(?:word|wd)?|pwd|token|secret|"
    r"api[_-]?key|access[_-]?key|private[_-]?key|credentials?|e?mail|auth|"
    r"authorization|client[_-]?id|access[_-]?id|webhook[_-]?url|lz_id)$", re.I
)
# These are local connector identifiers used by Multi Scrobbler.
LOCAL_IDS = {"LZ_ID": {"listenbrainz", "lz", "default"}, "PLEX_ID": {"plex"}}
INDICATORS = [
    (re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"), "private key"),
    (re.compile(r"\b(?:gh[pousr]_|github_pat_|xox[baprs]-|sk-)[\w-]{15,}|\bAKIA[A-Z0-9]{16}\b"), "token"),
    (re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b"), "email address"),
    (re.compile(r"(?i)\b(?:basic|bearer)\s+[A-Za-z0-9._~+/=-]{8,}"), "authorization header"),
    (re.compile(r"(?i)(?:--(?:password|passwd|token|api-key|username|user)|[?&](?:token|password|api_key|access_token))"
                r"(?:=|\s+)[\"']?(?![\s\"'$])[^\s&\"']+"), "credential argument"),
]


def check_setting(key, value, line, report):
    key = re.sub(r"([a-z])([A-Z])", r"\1_\2", key).upper()
    if key in LOCAL_IDS and value in LOCAL_IDS[key]:
        return
    if key not in LOCAL_IDS and not SENSITIVE.search(key):
        return
    if not REFERENCE.fullmatch(value):
        report(line, "use a variable reference for credentials or account identifiers")


def check_yaml(path, report):
    text = path.read_text(encoding="utf-8")
    for pattern, reason in INDICATORS:
        for match in pattern.finditer(text):
            report(text.count("\n", 0, match.start()) + 1, reason)
    seen = set()

    def visit(node, context=""):
        if (node, context) in seen:
            return
        seen.add((node, context))
        if isinstance(node, MappingNode):
            for key, value in node.value:
                if not isinstance(key, ScalarNode):
                    report(key.start_mark.line + 1, "unsupported mapping key")
                    continue
                if isinstance(value, ScalarNode):
                    # Compose's service user sets Linux UID/GID, not an application login.
                    if not (context != "environment" and key.value == "user" and re.fullmatch(r"\d+(?::\d+)?", value.value)):
                        check_setting(key.value, value.value, key.start_mark.line + 1, report)
                visit(value, key.value)
        elif isinstance(node, SequenceNode):
            previous = ""
            for item in node.value:
                if isinstance(item, ScalarNode):
                    if previous in ("--password", "--user", "--username", "--token", "--api-key"):
                        check_setting(previous[2:], item.value, item.start_mark.line + 1, report)
                    previous = item.value
                visit(item, context)
        elif isinstance(node, ScalarNode):
            line = node.start_mark.line + 1
            if context in ("environment", "args", "labels"):
                key, separator, value = node.value.partition("=")
                if separator:
                    check_setting(key.strip(), value, line, report)
            masked = REFERENCE.sub("", node.value)
            for userinfo in re.findall(r"://([^/\s?#@]*)@", masked):
                if userinfo.strip(":"):
                    report(line, "literal URL credentials")

    for document in yaml.compose_all(text, Loader=yaml.SafeLoader):
        if document is not None:
            visit(document)


def main():
    export = sys.argv[1:] == ["--export"]
    if export:
        paths = sorted(Path(".").iterdir())
        if not paths or any(not path.is_file() or path.is_symlink() or
                            not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*\.yaml", path.name)
                            for path in paths):
            return 2
    else:
        paths = sorted(Path(".").rglob("*"))

    failed = False
    for path in paths:
        if path.parts[0] in (".git", ".github"):
            continue
        if path.name == ".env" or (path.name.startswith(".env.") and path.name != ".env.example"):
            print("Remove local environment files from the Git checkout.")
            failed = True
            continue
        if path.suffix.lower() not in (".yaml", ".yml"):
            continue
        # Escape GitHub workflow command characters in repository-controlled paths.
        name = str(path).replace("%", "%25").replace("\n", "%0A").replace("\r", "%0D")
        name = name.replace(",", "%2C").replace(":", "%3A")

        def report(line, reason):
            nonlocal failed
            failed = True
            if export:
                print(f"{name}:{line}")
            else:
                print(f"::error file={name},line={line}::Compose check failed ({reason}).")

        if path.is_symlink() or not path.is_file():
            report(1, "expected a regular file")
            continue
        try:
            check_yaml(path, report)
        except (yaml.YAMLError, UnicodeError, OSError, RecursionError):
            report(1, "unable to read or parse YAML")
    if export:
        if failed:
            return 3
        print("Scan passed")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
