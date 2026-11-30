from functools import cache

from opencc import OpenCC


@cache
def _traditional_to_simplified():
    return OpenCC("t2s.json")


def simplified(text: str) -> str:
    return _traditional_to_simplified().convert(text) if text and not text.isascii() else text
