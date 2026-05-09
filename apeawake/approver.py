import re
from typing import Literal

ApprovalMode = Literal["all", "edits_only", "ask"]

_EDIT_PATTERNS = [
    re.compile(r"\bedit\b", re.IGNORECASE),
    re.compile(r"\bwrite\b.*\bfile\b", re.IGNORECASE),
    re.compile(r"\bcreate\b.*\bfile\b", re.IGNORECASE),
    re.compile(r"\bmodif", re.IGNORECASE),
    re.compile(r"\bupdate\b.*\bfile\b", re.IGNORECASE),
    re.compile(r"\boverwrite\b", re.IGNORECASE),
    re.compile(r"\bsave\b.*\bfile\b", re.IGNORECASE),
]

_PROMPT_PATTERNS = [
    re.compile(r"Do you want to", re.IGNORECASE),
    re.compile(r"\bAllow\b", re.IGNORECASE),
    re.compile(r"\(y/n\)", re.IGNORECASE),
    re.compile(r"\[y/n\]", re.IGNORECASE),
    re.compile(r"\[Y/n\]", re.IGNORECASE),
    re.compile(r"Press.*to (?:approve|allow|confirm)", re.IGNORECASE),
]


def looks_like_prompt(text: str) -> bool:
    return any(p.search(text) for p in _PROMPT_PATTERNS)


def looks_like_edit(text: str) -> bool:
    return any(p.search(text) for p in _EDIT_PATTERNS)


def should_auto_approve(prompt_text: str, mode: ApprovalMode) -> bool:
    """
    Returns True if the given prompt_text should be auto-approved
    given the current approval mode.
    """
    if mode == "all":
        return True
    if mode == "edits_only":
        return looks_like_edit(prompt_text)
    return False  # "ask"
