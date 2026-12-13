"""
Chosti Disk Cleanup - doing slow disk work with several threads, and remembering duplicate checks.

Windows can answer many questions about files at the same time, so reading folders and comparing files is
much faster with several threads on an SSD. On a spinning hard disk one thread is best: more make it jump around.
"""
import ctypes
import hashlib
import json
import logging
import os
import threading
import time

log = logging.getLogger("chosti")
CHUNK = 1 << 20
READERS = 4          # most threads for reading folders: more only costs extra processor time (measured)


def seek_penalty(path):
    """True for a spinning hard disk, False for an SSD, None if Windows does not say (network, some USB)."""
    drive = os.path.splitdrive(os.path.abspath(path))[0]
    if os.name != "nt" or len(drive) != 2:
        return None
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                              wintypes.DWORD, wintypes.HANDLE]
    k.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                  wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k.CreateFileW("\\\\.\\" + drive, 0, 3, None, 3, 0, None)     # 0 = only ask questions, no access to data
    if h in (None, ctypes.c_void_p(-1).value):
        return None
    try:
        query = (ctypes.c_uint32 * 3)(7, 0, 0)                       # StorageDeviceSeekPenaltyProperty
        answer, n = (ctypes.c_ubyte * 12)(), wintypes.DWORD()
        ok = k.DeviceIoControl(h, 0x2D1400, query, 12, answer, 12, ctypes.byref(n), None)
        return bool(answer[8]) if ok and n.value >= 9 else None
    finally:
        k.CloseHandle(h)


def threads_for(path):
    """How many threads suit the drive that holds 'path'."""
    try:
        penalty = seek_penalty(path)
    except Exception:
        log.exception("cannot ask what kind of drive %s is", path)
        penalty = None
    n = 1 if penalty else 2 if penalty is None else max(1, min(8, os.cpu_count() or 1))
    log.info("drive of %s: %s, using %d thread(s)", path,
             {True: "hard disk", False: "SSD", None: "unknown kind"}[penalty], n)
    return n


class _Job:
    __slots__ = ("key", "started", "ready", "result", "error")

    def __init__(self, key):
        self.key, self.started, self.ready, self.result, self.error = key, False, threading.Event(), None, None


class Pool:
    """Runs fn(key) ahead of time in other threads. add() gives a job, get(job) its result (or its error).

    The newest job goes first, like the stack of a folder walk. get() does the work itself if nobody started it,
    so one thread simply means: no extra threads.
    """
    def __init__(self, fn, threads):
        self.fn, self.todo, self.stop = fn, [], False
        self.cond = threading.Condition()
        for i in range(threads if threads > 1 else 0):
            threading.Thread(target=self._work, daemon=True, name=f"reader-{i + 1}").start()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        with self.cond:
            self.stop = True
            self.todo.clear()
            self.cond.notify_all()

    def add(self, key):
        job = _Job(key)
        with self.cond:
            self.todo.append(job)
            self.cond.notify()
        return job

    def _run(self, job):
        try:
            job.result = self.fn(job.key)
        except BaseException as exc:           # handed to whoever asks for the result
            job.error = exc
        job.ready.set()

    def _work(self):
        while True:
            with self.cond:
                while not self.todo and not self.stop:
                    self.cond.wait()
                if self.stop:
                    return
                job = self.todo.pop()
                if job.started:
                    continue
                job.started = True
            self._run(job)

    def get(self, job):
        with self.cond:
            mine = not job.started
            job.started = True
            if mine and self.todo and self.todo[-1] is job:
                self.todo.pop()
        if mine:
            self._run(job)
        job.ready.wait()
        if job.error is not None:
            raise job.error
        return job.result

    def map(self, keys):
        """Results in the order of 'keys'."""
        keys = list(keys)
        jobs = [self.add(k) for k in reversed(keys)]      # the first one on top
        for job in reversed(jobs):
            yield self.get(job)


def list_folder(path):
    """All entries of a folder. Their size and dates come along for free on Windows."""
    with os.scandir(path) as it:
        return list(it)


# --------------------------------------------------------------------------
# Duplicates
# --------------------------------------------------------------------------
def _fingerprint(st):
    return [st.st_size, st.st_mtime_ns, st.st_ino]


class HashMemory:
    """Remembers file hashes between scans. Used only while size, date and file number are unchanged.

    It only makes FINDING duplicates faster. same_content() compares the real files before one is deleted.
    """
    KEEP_DAYS, MOST = 120, 200_000

    def __init__(self, path):
        self.path, self.files, self.changed, self.hits = path, {}, False, 0
        self.today = int(time.time() // 86400)
        try:
            with open(path or "", encoding="utf-8") as f:
                data = json.load(f)
            if data.get("version") == 1 and isinstance(data.get("files"), dict):
                self.files = {k: v for k, v in data["files"].items()
                              if isinstance(v, list) and len(v) == 6 and isinstance(v[5], int)}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError) as exc:
            log.warning("cannot read the remembered duplicate checks, starting again: %s", exc)

    def hash(self, path, partial, cancel):
        """Hash of the first and last 64 KB (partial) or of the whole file. None if unreadable or cancelled."""
        key, slot = os.path.normcase(path), 3 if partial else 4
        try:
            with open(path, "rb") as f:
                before = _fingerprint(os.fstat(f.fileno()))
                known = self.files.get(key)
                if known and known[:3] == before and isinstance(known[slot], str):
                    self.hits += 1
                    if known[5] != self.today:
                        known[5], self.changed = self.today, True
                    return known[slot]
                h = hashlib.blake2b(digest_size=20)
                if partial:
                    h.update(f.read(65536))
                    try:
                        f.seek(-65536, os.SEEK_END)
                    except OSError:
                        pass
                    h.update(f.read(65536))
                else:
                    while chunk := f.read(CHUNK):
                        if cancel.is_set():
                            return None
                        h.update(chunk)
                unchanged = _fingerprint(os.fstat(f.fileno())) == before
        except OSError as exc:
            log.debug("cannot read for duplicate check: %s (%s)", path, exc)
            return None
        digest = h.hexdigest()
        if unchanged:
            new = known[:] if known and known[:3] == before else before + [None, None, 0]
            new[slot], new[5] = digest, self.today
            self.files[key], self.changed = new, True
        return digest

    def save(self):
        if not self.path or not self.changed:
            return
        keep = {k: v for k, v in self.files.items() if v[5] >= self.today - self.KEEP_DAYS}
        if len(keep) > self.MOST:
            keep = dict(sorted(keep.items(), key=lambda kv: -kv[1][5])[:self.MOST])
        try:
            with open(self.path + ".new", "w", encoding="utf-8") as f:
                json.dump({"version": 1, "files": keep}, f, separators=(",", ":"))
            os.replace(self.path + ".new", self.path)
            self.changed = False
        except (OSError, ValueError) as exc:       # ValueError: names that are not valid text
            log.warning("cannot remember the duplicate checks: %s", exc)


def same_content(a, b):
    """True only if both files can be read and every byte is the same right now."""
    with open(a, "rb") as fa, open(b, "rb") as fb:
        if os.fstat(fa.fileno()).st_size != os.fstat(fb.fileno()).st_size:
            return False
        while True:
            x, y = fa.read(CHUNK), fb.read(CHUNK)
            if x != y:
                return False
            if not x:
                return True


def check_duplicates(pairs, going, threads):
    """{path: why it must stay} for [(extra copy, kept copy)]. 'going' = normcased paths that are being deleted."""
    def check(pair):
        extra, kept = pair
        if os.path.normcase(kept) in going:
            return "the newer copy of it is ticked too, so this one was kept"
        try:
            if os.path.islink(kept) or not os.path.isfile(kept):
                return "the newer copy of it is gone, so this one was kept"
            return "" if same_content(extra, kept) else "it is no longer the same as the newer copy, so it was kept"
        except OSError as exc:
            return f"could not compare it with the newer copy ({exc.strerror or exc}), so it was kept"
    with Pool(check, threads) as pool:
        return {p[0]: why for p, why in zip(pairs, pool.map(pairs)) if why}
