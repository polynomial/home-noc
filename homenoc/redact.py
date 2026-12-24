"""Take credentials out of configuration exports before they reach git.

Two passes. The first finds values that are secret because of the setting they
belong to. The second removes those same values wherever else they appear in
the file: a password that is `password = "..."` in one place is often a bare
command-line argument in another, where no pattern would recognise it.

This is a safety net for a private backup repository, not a licence to publish it.
"""

from __future__ import annotations

import re

MARK = "<redacted>"
MIN_REPEAT = 6      # shorter values ("admin") would match ordinary words in the second pass

# Each rule keeps `keep` and drops `secret`.
RULES = [re.compile(p, f) for p, f in (
    # RouterOS key=value. A plain /export hides most of these, but not on every version.
    (r'(?P<keep>\b[\w-]*(?:password|secret|passphrase|pre-shared-key|preshared-key|private-key|'
     r'authentication-key|encryption-key)=)(?P<secret>"(?:[^"\\]|\\.)*"|[^\s;"]+)', re.I),
    # TP-Link / Cisco: user name admin privilege admin secret 5 $1$...
    (r"(?P<keep>^\s*(?:user name|username|enable)\b.*?\b(?:secret|password)\s+(?:\d\s+)?)(?P<secret>\S.*)$", re.I | re.M),
    (r'(?P<keep>^\s*snmp-server community\s+)(?P<secret>"[^"]*"|\S+)', re.I | re.M),
    # Nix and most config languages: psk = "..."; wpaPassword: '...'
    (r'(?P<keep>\b\w*(?:psk|password|passwd|passphrase|secret|token|api_?key)["\']?\s*[:=]\s*)'
     r'(?P<secret>"(?:[^"\\]|\\.)+"|\'[^\']+\')', re.I),
    # Env files: SMTP_PASSWORD=...
    (r"(?P<keep>^\s*(?:export\s+)?\w*(?:PASSWORD|PASSWD|PASS|SECRET|TOKEN|API_?KEY)(?:_\w+)?=)(?P<secret>\S.*)$", re.M),
    # https://user:password@host
    (r"(?P<keep>\b[a-z][a-z0-9+.-]*://[^\s:/@]+:)(?P<secret>[^\s@/]+)(?=@)", re.I),
)]
# RouterOS prints the SNMP community as a plain name= under its own heading.
ROUTEROS_SNMP = re.compile(r"^/snmp community\n(?:(?!/).*\n?)+", re.M)
SNMP_NAME = re.compile(r'(?P<keep>\bname=)(?P<secret>"[^"]*"|\S+)')
PRIVATE_KEY = re.compile(r"-----BEGIN ([A-Z ]*PRIVATE KEY)-----.*?-----END \1-----", re.S)


def redact(text: str) -> str:
    found: set[str] = set()

    def drop(m: re.Match) -> str:
        value = m["secret"]
        quote = value[0] if value[:1] in "\"'" and value[-1:] == value[:1] and len(value) > 1 else ""
        bare = value.strip("\"'")
        if bare and bare != MARK and "${" not in bare:
            found.add(bare)
        return f"{m['keep']}{quote}{MARK}{quote}"

    text = PRIVATE_KEY.sub(f"{MARK} (private key)", text)
    text = ROUTEROS_SNMP.sub(lambda m: SNMP_NAME.sub(drop, m[0]), text)
    for rule in RULES:
        text = rule.sub(drop, text)
    for value in sorted(found, key=len, reverse=True):
        if len(value) >= MIN_REPEAT:
            text = text.replace(value, MARK)
    return text
