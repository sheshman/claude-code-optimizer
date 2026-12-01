"""Deterministic recognizers for deliberately narrow successful output formats."""

from dataclasses import dataclass
from pathlib import PurePath
import re

MODES = ("off", "conservative", "balanced", "aggressive")
CAP = 8 * 1024 * 1024
RAW = {
    "php", "composer", "phpunit", "artisan", "git-status", "git-stat", "git-log",
    "git-fetch", "git-pull", "git-push", "git-patch", "systemctl", "journalctl",
    "docker", "docker-compose", "kubectl", "ssh", "eslint", "typescript", "general",
}
SGR = re.compile(r"\x1b\[[0-9;:]*m")
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
STRUCTURED = {
    "--json", "--xml", "--csv", "--sql", "--format", "--output", "--reporter",
    "--porcelain", "-z", "--null", "--json-report", "--junitxml", "--output-file",
    "--template", "--watch", "--watchall", "--interactive", "-it", "--stdin",
    "--debug", "--pdb", "--pdbcls", "-s",
}


@dataclass(frozen=True)
class Result:
    output: bytes
    reason: str


def executable_name(argument):
    name = PurePath(argument.replace("\\","/")).name.lower()
    for ext in (".exe",".cmd",".bat"):
        if name.endswith(ext):
            name = name[:-len(ext)]
            break
    return name


def category(argv):
    if not argv:
        return "general"
    name = executable_name(argv[0])
    rest = [item.lower() for item in argv[1:]]
    if re.fullmatch(r"(?:python|pypy)(?:3(?:\.\d+)?)?", name) and len(rest)>=2 and rest[0]=="-m":
        name, rest = rest[1], rest[2:]
    first = rest[0] if rest else None
    if name=="git" and first:
        if first=="diff":
            return "git-stat" if "--stat" in rest and not any(x in rest for x in ("-p","--patch")) else "git-patch"
        if first in ("status","log","fetch","pull","push"):
            return "git-"+first
    if name=="php" and first=="artisan":
        return "artisan"
    if name=="docker" and first=="compose":
        return "docker-compose"
    if name=="tsc":
        return "typescript"
    if name=="npx" and first in ("jest","vitest","eslint","tsc"):
        return "typescript" if first=="tsc" else first
    return name if name in RULES or name in RAW else "general"


def eligible(argv, family):
    if family not in RULES or family=="log" or executable_name(argv[0])=="npx":
        return False
    for item in argv[1:]:
        flag = item.lower().split("=",1)[0]
        if (flag in STRUCTURED or flag.startswith(("--output-","--report-","--reporter-","--password","--token","--secret","--credential"))
            or re.search(r"://[^/\s]+@",item)):
            return False
        if item in ("|","||","&&",";","&","<",">",">>","2>") or "\n" in item or "\r" in item:
            return False
    if family in ("npm","yarn","pnpm"):
        words = tuple(argv[1:])
        return words in (("test",),("run","test"),("run","build"),("build",))
    if family=="php":
        return len(argv)==3 and argv[1]=="-l"
    if family=="artisan":
        return tuple(argv[1:])==("artisan","test")
    if family=="pip":
        return "install" in argv[1:] and "--no-input" in argv[1:] and not any(x in argv for x in ("--dry-run","--report"))
    return True


# Each row must match an entire known format. Unknown warnings, locale
# variants, code snippets, and diagnostic continuations preserve the stream.
PYTEST = (
    r"(?:[.]+\s*)?(?:\[\s*\d{1,3}%\])",  # progress
    r"[.]+",
    r"[^\s:]+\.py(?:::[\w.\[\]-]+)+ PASSED(?: \[\s*\d{1,3}%\])?",  # successful case
    r"=+ test session starts =+",
    r"collected \d+ items?",
    r"=+",
)
PYTEST_SUMMARY = r"(?:=+ )?\d+ passed in \d+(?:\.\d+)?s(?: =+)?"
UNIT = (
    r"[.]+",
    r"test[\w]+ \([\w.]+\) \.\.\. ok",
    r"test[\w]+ \([\w.]+\)",
    r"-{5,}",
)
UNIT_SUMMARY = r"(?:Ran \d+ tests? in \d+(?:\.\d+)?s|OK)"
JS_TEST = (
    r"\s*PASS [\w./\\-]+",
    r"\s*[✓✔] [\w./\\-]+\.(?:[cm]?[jt]sx?) \(\d+ tests?\)(?: \d+ms)?",
    r"(?:\s*RUN\s+v[\d.]+\s+[\w./\\:-]+)",
)
JS_SUMMARY = r"\s*(?:(?:Test Suites|Test Files|Tests):?\s+\d+ passed(?:, \d+ total)?|Time:\s+\d+(?:\.\d+)? s(?:ec)?)"
PHP_TEST = (r"[.]+\s*\d+ / \d+ \(\d+%\)", r"[.]+", r"PHPUnit [\d.]+ by Sebastian Bergmann and contributors\.")
PHP_SUMMARY = r"OK \(\d+ tests?, \d+ assertions?\)"
BUILD = (
    r"> [\w@./-]+@[\w.-]+ (?:build|test)",
    r"> (?:vite build|tsc|jest|vitest run)",
    r"(?:vite v[\d.]+ building for production\.\.\.|transforming\.\.\.|rendering chunks\.\.\.|computing gzip size\.\.\.)",
    r"✓ \d+ modules transformed\.",
    r"\s*[\w./-]+\s+[\d.]+ kB(?:\s*│ gzip: +[\d.]+ kB)?",
)
BUILD_SUMMARY = r"✓ built in \d+(?:\.\d+)?s"
RULES = {
    "pytest": (PYTEST, PYTEST_SUMMARY),
    "unittest": (UNIT, UNIT_SUMMARY),
    "pip": ((r"Downloading [\w.%-]+(?: \([\d.]+ [kM]?B\))?",
             r"Collecting [A-Za-z0-9_.-]+",
             r"[━ ]+ [\d.]+/[\d.]+ [kM]?B(?: [\d.]+ [kM]?B/s)?"), r"Successfully installed [\w. -]+"),
    "ruff": ((),r"All checks passed!"),
    "mypy": ((),r"Success: no issues found in \d+ source files?"),
    "npm": (BUILD+JS_TEST, f"(?:{BUILD_SUMMARY}|{JS_SUMMARY})"),
    "yarn": (BUILD+JS_TEST, f"(?:{BUILD_SUMMARY}|{JS_SUMMARY})"),
    "pnpm": (BUILD+JS_TEST, f"(?:{BUILD_SUMMARY}|{JS_SUMMARY})"),
    "jest": (JS_TEST,JS_SUMMARY),
    "vitest": (JS_TEST,JS_SUMMARY),
    "phpunit": (PHP_TEST,PHP_SUMMARY),
    "artisan": (PHP_TEST,PHP_SUMMARY),
    "php": ((),r"No syntax errors detected in [\w./\\:-]+"),
    # Explicit preview profile for timestamp-free fixture/application logs.
    "log": ((),r"INFO [^\r\n]+"),
}
COMPILED = {name: (tuple(map(re.compile, patterns)), re.compile(summary))
            for name,(patterns,summary) in RULES.items()}
SUCCESS_CHECK = re.compile(r"\b(?:FAILED|FAILURE|ERRORS?|WARNING|CRITICAL|EXCEPTION|TRACEBACK)\b", re.I)


def filter_bytes(data, family, mode, code=0):
    if mode=="off":
        return Result(data,"off")
    if code:
        return Result(data,"nonzero")
    if family not in COMPILED:
        return Result(data,"unsupported")
    if len(data)>CAP:
        return Result(data,"too-large")
    if not data:
        return Result(data,"unchanged")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return Result(data,"binary-or-encoding")
    clean = SGR.sub("",text)
    if CONTROL.search(clean) or clean.lstrip().startswith(("{","[","<")) and not clean.lstrip().startswith("[100%]"):
        return Result(data,"binary-or-structured")
    clean = clean.replace("\r\n","\n")
    if "\r" in clean and family not in ("pytest","pip"):
        return Result(data,"unknown-format")
    lines = clean.replace("\r","\n").split("\n")
    final_newline = lines[-1]==""
    if final_newline:
        lines.pop()
    patterns,summary = COMPILED[family]
    tags = []
    for line in lines:
        if not line.strip():
            tags.append("blank")
        elif summary.fullmatch(line):
            tags.append("summary")
        elif SUCCESS_CHECK.search(line) and family!="log":
            return Result(data,"unknown-format")
        elif any(pattern.fullmatch(line) for pattern in patterns):
            tags.append("detail")
        else:
            return Result(data,"unknown-format")
    if "summary" not in tags:
        return Result(data,"unknown-format")
    if family=="unittest" and not ("OK" in lines and any(x.startswith("Ran ") for x in lines)):
        return Result(data,"unknown-format")
    if family in ("npm","yarn","pnpm","jest","vitest") and not any(
        re.fullmatch(BUILD_SUMMARY,x) or re.match(r"\s*(?:Tests:|Tests\s+)",x) for x in lines
    ):
        return Result(data,"unknown-format")
    cooked = []
    index = 0
    trimmed = 0
    while index < len(lines):
        line, tag = lines[index],tags[index]
        end = index+1
        while end < len(lines) and lines[end]==line:
            end += 1
        count = end-index
        test_detail = (
            family=="pytest" and ((" PASSED" in line) or re.fullmatch(r"[.]+(?:\s*\[\s*\d+%\])?",line))
            or family=="unittest" and (line.endswith(" ... ok") or re.fullmatch(r"[.]+",line))
            or family in ("jest","vitest","npm","yarn","pnpm") and line.lstrip().startswith(("PASS ","✓ ","✔ ")) and not re.fullmatch(BUILD_SUMMARY,line) and not re.fullmatch(r"✓ \d+ modules transformed\.",line)
        )
        if mode in ("balanced","aggressive") and tag=="detail" and test_detail:
            trimmed += count
        elif mode=="aggressive" and tag=="blank":
            pass
        elif count>1 and tag=="blank":
            cooked.append("")
        elif count>1 and (tag=="detail" or family=="log"):
            cooked.extend((line,f"[CCO: {count-1} identical repetitions omitted]"))
        else:
            cooked.extend([line]*count)
        index = end
    if trimmed:
        cooked.append(f"[CCO: {trimmed} successful progress lines omitted]")
    output = ("\n".join(cooked)+("\n" if final_newline else "")).encode("utf-8")
    return Result(output,"filtered") if len(output)<len(data) else Result(data,"unchanged")


def line_count(data):
    return data.count(b"\n")+bool(data and not data.endswith(b"\n"))
