"""Remove identifying strings (home path, username, computer names, emails)."""
from __future__ import annotations

import re

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


class LeakError(RuntimeError):
    pass


class Redactor:
    def __init__(self, home: str, user: str, hostnames: list[str] = ()):
        self.home = str(home).rstrip("/")
        self.user = user
        names = set()
        for h in hostnames:
            if h:
                names.update({h, h.replace("’", "'"), h.replace("'", "’")})
        # longest first so full names win over fragments
        self.hostnames = sorted(names, key=len, reverse=True)

    def text(self, s: str) -> str:
        if self.home and s.startswith(self.home):
            s = "~" + s[len(self.home):]
        s = s.replace(self.home, "~")
        s = EMAIL_RE.sub("<email>", s)
        for h in self.hostnames:
            s = s.replace(h, "<computer>")
        if self.user:
            s = re.sub(re.escape(self.user), "<user>", s, flags=re.IGNORECASE)
        return s

    def scrub(self, obj):
        if isinstance(obj, str):
            return self.text(obj)
        if isinstance(obj, dict):
            return {self.scrub(k) if isinstance(k, str) else k: self.scrub(v)
                    for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [self.scrub(v) for v in obj]
        return obj

    def assert_clean(self, text: str, extra: list[str] = ()) -> None:
        """Final guard: refuse to emit output containing identifying terms."""
        terms = [t for t in [self.home, self.user, *self.hostnames, *extra] if t]
        low = text.lower()
        for t in terms:
            if t.lower() in low:
                raise LeakError(f"output contains a forbidden term ({len(t)} chars)")
        if EMAIL_RE.search(text):
            raise LeakError("output contains an email address")
