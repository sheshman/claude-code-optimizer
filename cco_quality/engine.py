"""Run bounded checks and preserve the difference between failure and unknown."""

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

from cco_index import sources

CHECKS = ("syntax", "unit", "integration", "regression", "static", "security",
          "dependencies", "diff", "configuration", "migration", "optimization")
GUARDED = ("unit", "integration", "static", "dependencies", "security", "optimization")
FEATURES = ("memory", "analytics", "filtering", "indexing", "agents", "routing")
PROFILES = ("quality-first", "adaptive", "economy", "custom")
STATES = ("PASS", "FAIL", "WARNING", "SKIPPED", "NOT VERIFIED")
SEVERITIES = ("critical", "high", "medium", "low", "unknown")
GIT = ("git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=")
MAX_OUTPUT = 8 * 1024 * 1024
SYNTAX = {
    ".php": ("php", "-n", "-l"),
    ".js": ("node", "--check"), ".mjs": ("node", "--check"), ".cjs": ("node", "--check"),
    ".sh": ("bash", "--noprofile", "--norc", "-n"), ".bash": ("bash", "--noprofile", "--norc", "-n"),
    ".ps1": ("pwsh", "-NoProfile", "-NonInteractive", "-Command"),
    ".psm1": ("pwsh", "-NoProfile", "-NonInteractive", "-Command"),
}
DEFAULT = {"mandatory": False, "required": ["syntax", "diff", "configuration"], "timeout": 120}


@dataclass(frozen=True)
class Result:
    check: str
    status: str
    reason: str
    checked: int = 0
    findings: int = 0
    severity: str = "unknown"
    duration_ms: int = 0
    severity_counts: dict = field(default_factory=dict)

    def output(self):
        return asdict(self)


def config(data):
    if not isinstance(data, dict) or set(data) - DEFAULT.keys():
        raise ValueError("Invalid quality policy fields")
    required = data.get("required", DEFAULT["required"])
    if (type(data.get("mandatory", False)) is not bool
        or type(data.get("timeout", 120)) is not int or not 1 <= data.get("timeout", 120) <= 600
        or not isinstance(required, list) or not all(item in CHECKS for item in required)
        or len(required) != len(set(required))):
        raise ValueError("Invalid quality policy values")
    return data


def find_tool(name, root):
    candidate = Path(name)
    if candidate.is_absolute():
        return shutil.which(name)
    # Search explicit absolute PATH entries. Older Windows shutil.which
    # otherwise searches the launch directory before the supplied PATH.
    windows = sys.platform == "win32"
    # Python 3.9 does not expand PATHEXT when a directory is supplied.
    names = tuple(name + suffix for suffix in (".exe", ".com", ".cmd", ".bat")) if windows else (name,)
    for entry in os.get_exec_path():
        folder = Path(entry.strip('"') if windows else entry)
        if folder.is_absolute() and not folder.resolve().is_relative_to(root):
            for filename in names:
                executable = shutil.which(str(folder / filename))
                if executable:
                    return executable
    return None


def resolve_command(command, root):
    executable = find_tool(command[0], root)
    if not executable:
        return None
    if Path(executable).suffix.lower() not in (".bat", ".cmd"):
        return (executable, *command[1:])
    if command[0] == "npm":
        # Use the installed JS entry point directly on Windows.
        npm_cli = Path(executable).parent / "node_modules" / "npm" / "bin" / "npm-cli.js"
        node = find_tool("node", root)
        if node and npm_cli.is_file():
            return (node, str(npm_cli), *command[1:])
    return None


def available(command, root):
    return resolve_command(command, root) is not None


def capture(root, command, timeout, capture_output=True, isolated=False, merge_error=False):
    command = resolve_command(command, root)
    if command is None:
        return None, b""
    with tempfile.TemporaryFile() as output:
        try:
            result = subprocess.run(command, cwd=root,
                                    stdin=subprocess.DEVNULL,
                                    stdout=output if capture_output else subprocess.DEVNULL,
                                    stderr=output if merge_error else subprocess.DEVNULL, timeout=timeout, check=False,
                                    env={name: os.environ[name] for name in ("SystemRoot", "WINDIR", "TEMP", "TMP")
                                         if name in os.environ} if isolated else None)
        except (OSError, subprocess.TimeoutExpired):
            return None, b""
        output.seek(0)
        data = output.read(MAX_OUTPUT + 1)
    return (result.returncode, data) if len(data) <= MAX_OUTPUT else (None, b"")


def inventory(root):
    code, output = capture(root, (*GIT, "ls-files", "-z", "--cached", "--others", "--exclude-standard"), 15)
    if code != 0:
        return None
    files = set()
    for name in output.decode("utf-8", errors="surrogateescape").split("\0"):
        try:
            if name and not sources.sensitive(name) and not set(name.split("/")) & sources.PRUNE:
                files.add(name)
        except ValueError:
            continue
    return sorted(files)


def load(root, name):
    return json.loads(sources.read(root, name)[0])


def discover(root, names):
    files = set(names or ())
    scripts = {}
    if "package.json" in files:
        try:
            package = load(root, "package.json")
            value = package.get("scripts") if isinstance(package, dict) else None
            if isinstance(value, dict):
                scripts = value
        except (OSError, ValueError):
            pass
    tools = {}
    for check, script in (("unit", "test:unit"), ("integration", "test:integration"), ("static", "lint")):
        if isinstance(scripts.get(script), str) and scripts[script].strip():
            tools[check] = ("npm", "run", script)
    if "unit" not in tools and isinstance(scripts.get("test"), str) and scripts["test"].strip():
        tools["unit"] = ("npm", "test")
    if "unit" not in tools:
        if any(name.startswith("tests/test_") and name.endswith(".py") for name in files):
            tools["unit"] = (sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests")
        elif "composer.json" in files and any(name.startswith("tests/Unit/") for name in files):
            tools["unit"] = phpunit(root, "tests/Unit")
    if "integration" not in tools and any(
        name.startswith("tests/integration/") and name.endswith(".py") for name in files
    ):
        tools["integration"] = (sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests/integration")
    if "integration" not in tools and any(name.startswith(("tests/Feature/", "tests/Integration/")) for name in files):
        tools["integration"] = phpunit(root, "tests/Feature" if any(
            name.startswith("tests/Feature/") for name in files) else "tests/Integration")
    if "static" not in tools:
        if files.intersection({"phpstan.neon", "phpstan.neon.dist"}):
            tools["static"] = ("phpstan", "analyse", "--no-progress")
        elif files.intersection({"ruff.toml", ".ruff.toml"}) or (
            "pyproject.toml" in files and has_ruff_config(root)
        ):
            tools["static"] = ("ruff", "check", "--no-cache", ".")
        elif "tsconfig.json" in files:
            tools["static"] = ("tsc", "--noEmit", "--incremental", "false")
    if "package-lock.json" in files:
        tools["dependencies"] = ("npm", "audit", "--json", "--ignore-scripts")
    elif "composer.lock" in files:
        tools["dependencies"] = ("composer", "--no-plugins", "--no-scripts", "audit", "--locked", "--format=json")
    elif "requirements.txt" in files:
        tools["dependencies"] = ("pip-audit", "--no-deps", "--disable-pip", "-r", "requirements.txt", "-f", "json")
    tools["security"] = ("gitleaks", "dir", "--redact", "--exit-code", "42", "--report-format", "json")
    coverage = ("optimizer", "analytics", "filter", "index", "agents", "routing")
    if {"optimizer.py", *(f"tests/test_{name}.py" for name in coverage)}.issubset(files):
        tools["optimization"] = (sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests")
    return tools


def phpunit(root, path):
    launcher = root / "vendor" / "bin" / "phpunit"
    if launcher.is_file():
        return ("php", str(launcher), path)
    return ("phpunit", path)


def has_ruff_config(root):
    try:
        return bool(re.search(rb"(?m)^\s*\[tool\.ruff(?:\.|\])", sources.read(root, "pyproject.toml")[0]))
    except (OSError, ValueError):
        return False


def diff(root, timeout):
    codes = [capture(root, (*GIT, "diff", "--no-ext-diff", "--no-textconv", "--check", *args),
                     timeout, capture_output=False)[0] for args in ((), ("--cached",))]
    if any(code in (2, 3) for code in codes):
        return Result("diff", "FAIL", "git-diff-check-failed", findings=1)
    if codes == [0, 0]:
        return Result("diff", "PASS", "index-and-worktree-checked", checked=2)
    return Result("diff", "NOT VERIFIED", "git-diff-unavailable")


def check_files(root, names, check, timeout):
    checked = errors = unknown = 0
    for name in names:
        suffix = Path(name).suffix.lower()
        if check == "migration":
            selected = any(part in ("migrations", "alembic") for part in name.split("/")[:-1])
        elif check == "configuration":
            selected = suffix in (".json", ".toml", ".yaml", ".yml") and not name.endswith(
                ("tsconfig.json", "jsconfig.json"))
        else:
            selected = suffix in {*SYNTAX, ".py", ".pyi", ".ts", ".tsx", ".mts", ".cts", ".jsx", ".psm1"}
        if not selected:
            continue
        try:
            data = sources.read(root, name)[0]
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            unknown += 1
            continue
        if check == "migration" and suffix not in (".py", ".php"):
            unknown += 1
            continue
        try:
            if suffix in (".py", ".pyi"):
                compile(data, "<source>", "exec", dont_inherit=True)
            elif check == "configuration" and suffix == ".json":
                contents = json.loads(data, parse_constant=reject_json_constant, object_pairs_hook=unique_keys)
                if name == ".ai/config.json" and (
                    not isinstance(contents, dict) or type(contents.get("schema")) is not int
                    or contents["schema"] != 1 or type(contents.get("telemetry")) is not bool
                ):
                    raise ValueError("Invalid CCO project configuration")
            elif check == "configuration" and suffix == ".toml":
                try:
                    import tomllib
                except ImportError:
                    unknown += 1
                    continue
                tomllib.loads(data.decode("utf-8"))
            elif check == "configuration" and suffix in (".yaml", ".yml"):
                try:
                    import yaml
                except ImportError:
                    unknown += 1
                    continue
                try:
                    # Parse syntax without constructing Python objects.
                    for _ in yaml.parse(data, Loader=yaml.SafeLoader):
                        pass
                except yaml.YAMLError as error:
                    raise ValueError("Invalid YAML syntax") from error
            elif suffix in SYNTAX and not name.endswith(".blade.php"):
                code = native_syntax(root, name, suffix, data, timeout)
                if code != {"php": 255, "node": 1, "bash": 2, "pwsh": 42}[SYNTAX[suffix][0]] and code != 0:
                    unknown += 1
                    continue
                errors += int(code != 0)
            else:
                unknown += 1
                continue
            checked += 1
        except (SyntaxError, ValueError, RecursionError):
            errors += 1
            checked += 1
    if errors:
        return Result(check, "FAIL", "invalid-source-or-configuration", checked, errors)
    if not checked and not unknown:
        return Result(check, "SKIPPED", "no-applicable-files")
    if check == "migration":
        return Result(check, "NOT VERIFIED", "source-only-database-behavior-unverified", checked)
    if unknown:
        return Result(check, "NOT VERIFIED", "coverage-incomplete", checked)
    return Result(check, "PASS", "source-valid", checked)


def unique_keys(entries):
    result = {}
    for key, value in entries:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def reject_json_constant(value):
    raise ValueError("Invalid JSON constant")


def native_syntax(root, name, suffix, data, timeout):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / ("source" + suffix)
        path.write_bytes(data)
        command = (*SYNTAX[suffix], str(path))
        if suffix == ".js":
            # Select Node package mode without importing or executing the file.
            for parent in Path(name).parents:
                manifest = (parent / "package.json").as_posix()
                try:
                    package = load(root, manifest)
                except FileNotFoundError:
                    continue
                except (OSError, ValueError):
                    return None
                mode = package.get("type") if isinstance(package, dict) else None
                if not isinstance(package, dict) or mode not in (None, "module", "commonjs"):
                    return None
                if mode is not None:
                    path.with_name("package.json").write_text(json.dumps({"type": mode}), encoding="utf-8")
                break
        if suffix in (".ps1", ".psm1"):
            # ParseFile builds an AST without running the script.
            escaped = str(path).replace("'", "''")
            script = ("$errors=$null; $tokens=$null; "
                      "[void][System.Management.Automation.Language.Parser]::ParseFile("
                      f"'{escaped}', [ref]$tokens, [ref]$errors); if ($errors) {{ exit 42 }}")
            command = (*SYNTAX[suffix], script)
        return capture(root, command, timeout, capture_output=False, isolated=True)[0]


def scan_security(root, command, timeout):
    with tempfile.TemporaryDirectory() as temp:
        report = Path(temp) / "findings.json"
        code, _ = capture(root, (*command, "--report-path", str(report), "."), timeout, capture_output=False)
        try:
            with report.open("rb") as stream:
                data = stream.read(MAX_OUTPUT + 1)
            findings = json.loads(data) if len(data) <= MAX_OUTPUT else None
        except (ValueError, OSError):
            findings = None
    if isinstance(findings, list):
        if code == 0 and not findings:
            return Result("security", "PASS", "scanner-completed")
        if code == 42 and findings:
            return Result("security", "FAIL", "secret-findings", findings=len(findings),
                          severity_counts={"unknown": len(findings)})
    return Result("security", "NOT VERIFIED", "scanner-evidence-unavailable")


def dependency_counts(tool, data):
    """Return recognized findings and skipped package count from a scanner report."""
    report = json.loads(data)
    if not isinstance(report, dict) or "error" in report:
        raise ValueError("Audit report is unavailable")
    if tool == "npm":
        fields = report["metadata"]["vulnerabilities"]
        counts = {severity: fields["moderate" if severity == "medium" else severity] for severity in SEVERITIES[:-1]}
        if (any(type(count) is not int or count < 0 for count in counts.values())
            or type(fields["total"]) is not int or fields["total"] < sum(counts.values())):
            raise ValueError("Invalid npm audit counts")
        counts["unknown"] = fields["total"] - sum(counts.values())
        return counts, 0
    if tool == "composer":
        groups = report["advisories"]
        if isinstance(groups, dict):
            groups = list(groups.values())
        if not isinstance(groups, list) or any(not isinstance(group, list) for group in groups):
            raise ValueError("Invalid Composer audit advisories")
        counts = dict.fromkeys(SEVERITIES, 0)
        for group in groups:
            for item in group:
                severity = str(item.get("severity", "")).lower()
                counts[severity if severity in counts else "unknown"] += 1
        return counts, len(report.get("abandoned", ())) + len(report.get("ignored-advisories", ()))
    packages = report["dependencies"]
    if not isinstance(packages, list):
        raise ValueError("Invalid Python audit dependencies")
    total = omitted = 0
    for item in packages:
        if not isinstance(item, dict):
            raise ValueError("Invalid Python audit package")
        if "skip_reason" in item:
            omitted += 1
        elif isinstance(item.get("vulns"), list):
            total += len(item["vulns"])
        else:
            raise ValueError("Missing Python audit results")
    return {"unknown": total}, omitted


def run_tool(root, check, command, timeout):
    if check == "security":
        return scan_security(root, command, timeout)
    code, data = capture(root, command, timeout, merge_error=check in ("unit", "integration", "optimization"))
    if check == "dependencies" and code in (0, 1, 2, 3):
        try:
            counts, omitted = dependency_counts(command[0], data)
        except (ValueError, KeyError, TypeError, AttributeError):
            return Result(check, "NOT VERIFIED", "scanner-evidence-unavailable")
        total = sum(counts.values())
        if total:
            severity = next(level for level in SEVERITIES if counts.get(level))
            return Result(check, "FAIL", "dependency-findings", findings=total, severity=severity,
                          severity_counts={level: count for level, count in counts.items() if count})
        if code == 0 and not omitted:
            return Result(check, "PASS", "scanner-completed")
        return Result(check, "NOT VERIFIED", "dependency-coverage-incomplete")
    if check in ("unit", "integration", "optimization") and code == 0:
        if command[0] == sys.executable:
            match = re.search(rb"(?m)^Ran (\d+) tests? in [0-9.]+s\r?\n\r?\nOK(?: \(([^\r\n]+)\))?\r?$", data)
            if match:
                total = int(match[1])
                skipped = sum(int(value) for value in re.findall(rb"(?:skipped|expected failures)=(\d+)", match[2] or b""))
                return test_result(check, total, skipped)
        if command[0] in ("php", "phpunit"):
            match = re.search(rb"(?m)^OK \((\d+) tests?, (\d+) assertions?\)\r?$", data)
            if match and int(match[2]):
                return test_result(check, int(match[1]), 0)
        if command[0] == "npm" and b"TAP version " in data:
            passed = re.findall(rb"(?m)^# pass (\d+)\r?$", data)
            failed = re.findall(rb"(?m)^# fail (\d+)\r?$", data)
            skipped = re.findall(rb"(?m)^# (?:skipped|todo|cancelled) (\d+)\r?$", data)
            if len(passed) == len(failed) == 1 and int(failed[0]) == 0:
                omitted = sum(map(int, skipped))
                return test_result(check, int(passed[0]) + omitted, omitted)
            if len(failed) == 1 and int(failed[0]):
                return Result(check, "FAIL", "test-runner-reported-failures", findings=int(failed[0]))
        return Result(check, "NOT VERIFIED", "test-count-unverified")
    if code == 0:
        return Result(check, "PASS", "tool-completed")
    if code == 1 and check in ("unit", "integration", "optimization", "static"):
        failures = re.search(rb"(?m)^FAILED \(([^\r\n]+)\)\r?$", data)
        checked = re.search(rb"(?m)^Ran (\d+) tests? in [0-9.]+s\r?$", data)
        counts = re.findall(rb"(?:failures|errors|unexpected successes)=(\d+)", failures[1]) if failures else ()
        return Result(check, "FAIL", "tool-reported-failure",
                      checked=int(checked[1]) if checked else 0, findings=max(1, sum(map(int, counts))))
    return Result(check, "NOT VERIFIED", "tool-unavailable-or-inconclusive")


def test_result(check, count, skipped):
    executed = count - skipped
    if executed <= 0:
        return Result(check, "NOT VERIFIED", "no-tests-executed")
    if skipped:
        return Result(check, "WARNING", "some-tests-skipped", checked=executed)
    return Result(check, "PASS", "test-runner-completed", checked=executed)


def aggregate(results, required):
    by_check = {item.check: item.status for item in results}
    if "FAIL" in by_check.values():
        return "FAIL"
    if any(by_check.get(name) != "PASS" for name in required):
        return "NOT VERIFIED"
    if "WARNING" in by_check.values():
        return "WARNING"
    if "PASS" in by_check.values():
        incomplete = any(item.status == "NOT VERIFIED" or (
            item.status == "SKIPPED" and item.reason != "no-applicable-files"
        ) for item in results)
        return "WARNING" if incomplete else "PASS"
    return "NOT VERIFIED" if "NOT VERIFIED" in by_check.values() else "SKIPPED"


def regression(results, baseline):
    if baseline is None:
        return Result("regression", "NOT VERIFIED", "baseline-unavailable")
    previous = {item["check"] for item in baseline if item["status"] == "PASS" and item["check"] != "regression"}
    current = {item.check: item for item in results}
    regressions = sum(name in current and current[name].status == "FAIL" for name in previous)
    if regressions:
        return Result("regression", "FAIL", "previously-passing-check-failed", findings=regressions)
    if not previous or any(name not in current or current[name].status != "PASS" for name in previous):
        return Result("regression", "NOT VERIFIED", "baseline-coverage-incomplete")
    test_checks = {"unit", "integration", "optimization"}
    if any(item["check"] in previous & test_checks and current[item["check"]].checked < item["checked"]
           for item in baseline):
        return Result("regression", "WARNING", "fewer-tests-executed-than-baseline")
    return Result("regression", "PASS", "baseline-checks-still-pass", checked=len(previous))


def run(root, policy, approved=(), baseline=None, selected=CHECKS):
    names = inventory(root)
    timeout = policy["timeout"]
    tools = discover(root, names)
    results = []
    unit_evidence = None
    for check in selected:
        started = time.monotonic()
        if check == "regression":
            continue
        if check == "diff":
            result = diff(root, timeout)
        elif names is None:
            result = Result(check, "NOT VERIFIED", "git-inventory-unavailable")
        elif check not in GUARDED:
            result = check_files(root, names, check, timeout)
        elif check not in tools:
            result = Result(check, "NOT VERIFIED", "supported-project-tool-not-discovered")
        elif check not in approved:
            result = Result(check, "SKIPPED", "explicit-execution-approval-required")
        elif check == "optimization" and unit_evidence is not None and tools[check] == tools.get("unit"):
            result = Result("optimization", unit_evidence.status, "reused-cross-phase-suite",
                            unit_evidence.checked, unit_evidence.findings)
        else:
            result = run_tool(root, check, tools[check], timeout)
        if check == "unit":
            unit_evidence = result if check in approved and check in tools else None
        results.append(Result(**{**result.output(), "duration_ms": int((time.monotonic() - started) * 1000)}))
    if "regression" in selected:
        results.append(regression(results, baseline))
    return results


def fallback(results, feature=None):
    if feature and any(item.status == "FAIL" for item in results):
        return {"feature": feature, "recommendation": "disable-for-this-task-and-rerun-native-checks",
                "attribution": "unverified"}
    return None
