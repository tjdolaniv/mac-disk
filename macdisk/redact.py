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

    def scrub(self, obj, *, keys: bool = True):
        if isinstance(obj, str):
            return self.text(obj)
        if isinstance(obj, dict):
            return {self.text(k) if keys and isinstance(k, str) else k: self.scrub(v, keys=keys)
                    for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [self.scrub(v, keys=keys) for v in obj]
        return obj

    def assert_clean_values(self, obj) -> None:
        """Check data values without interpreting fixed schema keys as identities."""
        if isinstance(obj, str):
            self.assert_clean(obj)
        elif isinstance(obj, dict):
            for value in obj.values():
                self.assert_clean_values(value)
        elif isinstance(obj, (list, tuple)):
            for value in obj:
                self.assert_clean_values(value)

    def assert_clean(self, text: str, extra: list[str] = (), *, names: bool = True) -> None:
        """Final guard: refuse to emit output containing identifying terms."""
        names_to_check = [self.user, *self.hostnames] if names else []
        terms = [t for t in [self.home, *names_to_check, *extra] if t]
        low = text.lower()
        for t in terms:
            if t.lower() in low:
                raise LeakError(f"output contains a forbidden term ({len(t)} chars)")
        if EMAIL_RE.search(text):
            raise LeakError("output contains an email address")
