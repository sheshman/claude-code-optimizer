"""Opt-in, bounded raw-output archive outside Git worktrees."""

from datetime import datetime, timezone
import io
import re
import secrets
import stat
import time
import zipfile

NAME = re.compile(r"[0-9a-f]{32}\.zip\Z")


class Archive:
    def __init__(self, directory, days, quota, atomic, lock):
        if directory.is_symlink():
            raise ValueError("Refusing a symbolic link as the output archive directory")
        self.path = directory.resolve()
        if any((parent/".git").exists() or (parent/".git").is_symlink()
               for parent in (self.path,*self.path.parents)):
            raise ValueError("Output archive must be outside Git worktrees")
        self.days = days
        self.quota = quota
        self.atomic = atomic
        self.lock = lock

    def entries(self):
        for path in self.path.iterdir():
            if NAME.fullmatch(path.name):
                metadata = path.lstat()
                if stat.S_ISREG(metadata.st_mode):
                    yield path,metadata

    def prune(self, all_logs=False):
        cutoff = time.time() - self.days*86400
        removed = 0
        for path,info in self.entries():
            if all_logs or info.st_mtime<=cutoff:
                path.unlink()
                removed += 1
        return removed

    def save(self, stdout, stderr):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer,"w",compression=zipfile.ZIP_STORED) as archive:
            archive.writestr("stdout",stdout)
            archive.writestr("stderr",stderr)
        data = buffer.getvalue()
        self.path.mkdir(mode=0o700,parents=True,exist_ok=True)
        with self.lock(self.path,".lock"):
            self.prune()
            if len(data)+sum(info.st_size for _,info in self.entries())>self.quota:
                return False
            path = self.path/(secrets.token_hex(16)+".zip")
            self.atomic(path,data)
        return True

    def clean(self, all_logs=False):
        if not self.path.is_dir():
            return 0
        with self.lock(self.path,".lock"):
            return self.prune(all_logs)

    def logs(self, log_id=None, stream="stdout"):
        if not self.path.is_dir():
            if log_id:
                raise ValueError("Archive log is unavailable")
            return []
        with self.lock(self.path,".lock"):
            self.prune()
            if log_id:
                if not NAME.fullmatch(log_id+".zip"):
                    raise ValueError("Invalid archive log identifier")
                entry = self.path/(log_id+".zip")
                if entry.is_symlink() or not entry.is_file():
                    raise ValueError("Archive log is unavailable or expired")
                try:
                    with zipfile.ZipFile(entry) as raw:
                        info = raw.getinfo(stream)
                        if info.file_size>self.quota:
                            raise ValueError("Archived stream exceeds the configured quota")
                        return raw.read(info)
                except (zipfile.BadZipFile,KeyError) as error:
                    raise ValueError("Unreadable archived output") from error
            return [{"id":path.stem,"bytes":info.st_size,
                     "created":datetime.fromtimestamp(info.st_mtime,timezone.utc).isoformat()}
                    for path,info in sorted(self.entries(),key=lambda pair:pair[1].st_mtime,reverse=True)]
