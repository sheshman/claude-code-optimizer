"""Repository boundaries, safe reads and language inventory."""
from contextlib import ExitStack
from fnmatch import fnmatchcase
import os
from pathlib import Path, PurePosixPath
import shutil
import re
import stat
import subprocess

LIMIT = 2 * 1024 * 1024
PRUNE = set(".git node_modules vendor __pycache__ .venv venv dist build cache .cache coverage .cco".split())
EXT = {
    ".py":"python", ".pyi":"python", ".php":"php", ".js":"javascript", ".mjs":"javascript",
    ".cjs":"javascript", ".jsx":"javascript", ".ts":"typescript", ".mts":"typescript",
    ".tsx":"typescript", ".vue":"vue", ".html":"html", ".htm":"html", ".css":"css",
    ".sql":"sql", ".sh":"bash", ".bash":"bash", ".ps1":"powershell", ".psm1":"powershell",
    ".json":"json", ".yaml":"yaml", ".yml":"yaml", ".go":"go", ".java":"java",
    ".c":"c", ".h":"c", ".cpp":"cpp", ".hpp":"cpp", ".cc":"cpp", ".cs":"csharp",
    ".rs":"rust", ".conf":"config", ".service":"systemd", ".toml":"toml", ".md":"markdown",
}
BLOCKED_EXT = {".pem",".key",".pfx",".p12",".ppk",".kdbx",".sqlite",".sqlite3",".db",".dump"}
BLOCKED_NAMES = {".git",".gitconfig",".npmrc",".pypirc",".netrc",".htpasswd","id_rsa",
                 "id_ed25519","id_ecdsa","id_dsa",".aws",".ssh",".gnupg",".kube",
                 ".secrets","secrets","credentials","config.json.bak","dump.sql"}
BINARY_CONTROL = re.compile(rb"[\x00-\x08\x0e-\x1f\x7f]")
PRIVATE_MARKERS = re.compile(
    rb"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:gh[pousr]_|github_pat_|sk-ant-)[A-Za-z0-9_-]{20,}"
    rb"|(?:AKIA|ASIA)[A-Z0-9]{16}|(?m:^-- (?:PostgreSQL|MySQL) database dump)"
)


def language(name):
    path = PurePosixPath(name)
    if path.name.lower().startswith("dockerfile"):
        return "dockerfile"
    if name.lower().endswith(".blade.php"):
        return "blade"
    return EXT.get(path.suffix.lower())


def parts(name):
    items = name.split("/")
    if (not name or any(not item or item in (".","..") for item in items)
        or any(c in name for c in ("\\",":","\x00")) or any(ord(c)<32 or 0xD800<=ord(c)<=0xDFFF for c in name)
        or (os.name=="nt" and any(item.rstrip(" .")!=item or PurePosixPath(item).name!=item
                                  or Path(item).is_reserved() for item in items))):
        raise ValueError("Use a safe repository-relative path")
    return items


def sensitive(name):
    for item in parts(name):
        lower = item.lower()
        if (lower in BLOCKED_NAMES or lower.startswith((".env","credentials","password","token.","access-token","secret.","secrets."))
            or PurePosixPath(lower).suffix in BLOCKED_EXT
            or lower.endswith((".dump.sql",".sql.gz")) or "backup" in lower and lower.endswith(".sql")):
            return True
    return False


def linked(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info,"st_file_attributes",0)&getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0)
    )


def inspect(root,name):
    path = root
    names = parts(name)
    if sensitive(name):
        raise ValueError("Sensitive paths are excluded")
    for index,value in enumerate(names):
        path /= value
        info = path.lstat()
        if linked(info) or (index<len(names)-1 and not stat.S_ISDIR(info.st_mode)):
            raise ValueError("Linked paths are excluded")
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Expected a regular source file")
    return path,info


def signature(info):
    return (info.st_size,info.st_mtime_ns,info.st_ctime_ns,info.st_ino)


def windows_handle_path(handle):
    import ctypes
    from ctypes import wintypes
    import msvcrt

    function = ctypes.WinDLL("kernel32",use_last_error=True).GetFinalPathNameByHandleW
    function.argtypes = (wintypes.HANDLE,wintypes.LPWSTR,wintypes.DWORD,wintypes.DWORD)
    function.restype = wintypes.DWORD
    buffer = ctypes.create_unicode_buffer(32768)
    count = function(msvcrt.get_osfhandle(handle.fileno()),buffer,len(buffer),0)
    if count==0 or count>=len(buffer):
        raise OSError("Could not verify the opened Windows path")
    value = buffer.value
    extended = "\\\\?\\"
    if value.startswith(extended+"UNC\\"):
        return "\\\\"+value[len(extended)+4:]
    return value[len(extended):] if value.startswith(extended) else value


def read(root,name,bounded=True):
    path,previous = inspect(root,name)
    if bounded and previous.st_size>LIMIT:
        raise ValueError("Source exceeds the indexing size limit")
    with ExitStack() as stack:
        if os.open in os.supports_dir_fd and hasattr(os,"O_NOFOLLOW"):
            directory_flags = os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW
            parent = os.open(root,directory_flags)
            stack.callback(os.close,parent)
            names = parts(name)
            for item in names[:-1]:
                parent = os.open(item,directory_flags,dir_fd=parent)
                stack.callback(os.close,parent)
            fd = os.open(names[-1],os.O_RDONLY|os.O_NOFOLLOW|getattr(os,"O_NONBLOCK",0),dir_fd=parent)
            handle = stack.enter_context(os.fdopen(fd,"rb"))
        else:
            handle = stack.enter_context(path.open("rb"))
        observed = os.fstat(handle.fileno())
        if not stat.S_ISREG(observed.st_mode):
            raise ValueError("Source is no longer a regular file")
        if os.name=="nt":
            if os.path.normcase(windows_handle_path(handle))!=os.path.normcase(str(path)):
                raise ValueError("Opened source is outside its verified Windows path")
        elif signature(observed)!=signature(previous):
            raise ValueError("Source changed during open")
        raw = handle.read(LIMIT+1 if bounded else -1)
        if signature(os.fstat(handle.fileno()))!=signature(observed):
            raise ValueError("Source changed during read")
        if os.name=="nt":
            _,current = inspect(root,name)
            # Windows path stat and CRT descriptor stat can use different IDs.
            if signature(current)!=signature(previous) or current.st_size!=observed.st_size:
                raise ValueError("Source changed during read")
            observed = current
    if bounded and len(raw)>LIMIT:
        raise ValueError("Source exceeds the indexing size limit")
    if BINARY_CONTROL.search(raw) or PRIVATE_MARKERS.search(raw):
        raise ValueError("Binary or credential-like source is excluded")
    return raw,observed


def git(root,*args):
    executable = shutil.which("git")
    if not executable:
        return None
    native = Path(executable).resolve()
    if root == native or root in native.parents:
        raise ValueError("Refusing a Git executable located inside the indexed project")
    env = {k:v for k,v in os.environ.items() if not k.startswith("GIT_")}
    result = subprocess.run([native,"-c","core.fsmonitor=false","-c","core.untrackedCache=false",
                             "-C",str(root),*args],stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL,env=env)
    return result.stdout if result.returncode==0 else None


def root_for(path):
    candidate = path.resolve()
    if not candidate.is_dir():
        raise ValueError("Project directory does not exist")
    for parent in (candidate,*candidate.parents):
        if (parent/".git").exists():
            return parent
    return candidate


def matches(name,patterns):
    return any(fnmatchcase(name,pattern) for pattern in patterns)


def include_path(name,include,exclude):
    try:
        items = parts(name)
        return (not sensitive(name) and language(name) and not matches(name,exclude)
                and (matches(name,include) or not PRUNE.intersection(item.lower() for item in items[:-1])))
    except ValueError:
        return False


def files(root,include,exclude):
    git_root = (root/".git").exists()
    listing = git(root,"ls-files","--cached","--others","--exclude-standard","-z") if git_root else None
    if git_root and listing is None:
        raise ValueError("Git file enumeration failed. Check Git and repository access.")
    result = set()
    if listing is not None:
        for item in listing.split(b"\0"):
            if item:
                name = os.fsdecode(item)
                if include_path(name,include,exclude):
                    result.add(name)
    if listing is None or include:
        def fail(error):
            raise error

        for directory,dirs,names in os.walk(root,followlinks=False,onerror=fail):
            base = Path(directory)
            dirs[:] = [name for name in dirs if name.lower() not in BLOCKED_NAMES
                       and (include or name.lower() not in PRUNE) and not linked((base/name).lstat())]
            for filename in names:
                name = (base/filename).relative_to(root).as_posix()
                if (listing is None or matches(name,include)) and include_path(name,include,exclude):
                    result.add(name)
    return sorted(result)
