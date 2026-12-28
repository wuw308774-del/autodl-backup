import re

from .errors import diagnosis


def validate_cookie(cookie: str) -> str:
    if len(cookie) > 32_000 or any(not 32 <= ord(char) <= 126 for char in cookie):
        raise diagnosis("cookie")
    entries = []
    for piece in cookie.strip().rstrip(";").split(";"):
        match = re.fullmatch(
            r"\s*([!#$%&'*+.^_\x60|~0-9A-Za-z-]+)=([!#-\x2b\x2d-\x3a<-\x5b\x5d-\x7e]+)\s*", piece
        )
        if not match:
            raise diagnosis("cookie")
        entries.append((match[1], match[2]))
    keys = [key.upper() for key, _ in entries]
    if "BDUSS" not in keys or len(keys) != len(set(keys)):
        raise diagnosis("cookie")
    return "; ".join(f"{key}={value}" for key, value in entries)
