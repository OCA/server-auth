# Copyright 2026 Trobz (<https://trobz.com>)
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl.html).
"""Matching helpers for the common and contextual password checks.

Pure Python, no ORM access: the model gathers the tokens, these helpers
normalize them and decide whether a password is derived from one of them.
"""

import unicodedata

# Default of the ``password_security.max_extra_letters`` system parameter.
# Maximum number of letters typed by the user that may be appended to (or
# prepended to) a token while the password is still considered a variant.
# Digits and letters produced by leet reversal are not counted.
MAX_EXTRA_LETTERS = 2

# Default of the ``password_security.min_token_length`` system parameter.
# Normalized tokens and entries shorter than this are ignored.
MIN_TOKEN_LENGTH = 4

# Default of the ``password_security.min_login_token_length`` system
# parameter. The login and the local part of the email are checked down to
# this length: copying them into the password is what the contextual check
# targets, even when they are short (``bob``).
MIN_LOGIN_TOKEN_LENGTH = 3

# Default of the ``password_security.min_substring_length`` system parameter.
# A company name must be at least this long to be searched anywhere (R3).
MIN_SUBSTRING_LENGTH = 5

# Limited, curated list of obvious defaults. Variants (case, years,
# trailing symbols, leetspeak) are caught by the matching rules, so they are
# not listed. This is not a breach corpus.
COMMON_PASSWORDS = (
    # Generic
    "admin",
    "password",
    "123456",
    "1234567890",
    "qwerty",
    "asdf",
    "welcome",
    "changeme",
    "tochange",
    "abc123",
    "123456a",
    "admin123",
    "password123",
    "P@ssw0rd",
    # Odoo
    "odoo",
    "odoo123",
    "demo",
    "portal",
    "test",
    # French
    "azerty",
    "motdepasse",
    # German
    "passwort",
    "qwertz",
    # Vietnamese
    "matkhau",
    "matkhau123",
)

LEET_MAP = {
    "4": "a",
    "@": "a",
    "3": "e",
    "0": "o",
    "1": "i",
    "!": "i",
    "5": "s",
    "$": "s",
    "7": "t",
}

# Letters that NFKD does not decompose but users transliterate anyway.
EXTRA_FOLDING = {
    "đ": "d",
    "Đ": "d",
}

# Error message categories, in the order used to pick the message when the
# same token comes from several sources.
CATEGORY_PRIORITY = ("name", "company", "phone", "login", "database")
COMMON = "common"


def _normalize_chars(text, leet=False):
    """Normalize ``text`` character by character.

    Return a list of ``(char, was_letter)`` tuples, where ``was_letter``
    tells whether the original character was a letter. Leet reversal, when
    requested, happens before non-alphanumerics are stripped, and the
    letters it produces are flagged as not typed by the user.
    """
    result = []
    for char in text:
        if leet and char in LEET_MAP:
            result.append((LEET_MAP[char], False))
            continue
        was_letter = char.isalpha()
        char = EXTRA_FOLDING.get(char, char)
        for part in unicodedata.normalize("NFKD", char):
            if unicodedata.combining(part):
                continue
            for lower in part.lower():
                if lower.isalnum():
                    result.append((lower, was_letter))
    return result


def normalize(text):
    """Normalize a token or list entry (no leet reversal)."""
    return "".join(char for char, _flag in _normalize_chars(text or ""))


def password_forms(password):
    """Return the plain and leet-reversed normalized forms of ``password``.

    Each form is a ``(value, letter_flags)`` tuple. Both are checked,
    because ``!`` and ``1`` are as often trailing characters as leetspeak.
    """
    forms = []
    for leet in (False, True):
        chars = _normalize_chars(password, leet=leet)
        value = "".join(char for char, _flag in chars)
        if value and value not in (form[0] for form in forms):
            forms.append((value, tuple(flag for _char, flag in chars)))
    return forms


def _strip_digits(value):
    return "".join(char for char in value if not char.isdigit())


def find_match(
    forms,
    tokens,
    pieces,
    max_extra_letters=MAX_EXTRA_LETTERS,
    min_substring_length=MIN_SUBSTRING_LENGTH,
):
    """Return the category of the first rule matching the password.

    :param forms: result of :func:`password_forms`
    :param tokens: ``{normalized_token: (category, substring_allowed)}``,
        the tokens owned by the check being run (R1, R2, R3, R4)
    :param pieces: ``{normalized_token: category}``, every token or entry of
        the enabled checks, used as the second piece of a compound (R4)
    :param max_extra_letters: letters allowed around a token (R2)
    :param min_substring_length: minimum length of a token searched
        anywhere in the password (R3)
    :return: the category to report, or ``None`` if the password is allowed
    """
    for value, flags in forms:
        for token, (category, substring_allowed) in tokens.items():
            size = len(token)
            # R1: the password is the token
            if value == token:
                return category
            if value.startswith(token):
                # R2: token + a short tail
                if sum(flags[size:]) <= max_extra_letters:
                    return category
                # R4: token + another token, digits aside
                if _strip_digits(value[size:]) in pieces:
                    return category
            if value.endswith(token):
                # R2: a short head + token
                if sum(flags[:-size]) <= max_extra_letters:
                    return category
                # R4: another token + token; report the first piece
                head = _strip_digits(value[:-size])
                if head in pieces:
                    return pieces[head]
            # R3: a full company name anywhere in the password
            if substring_allowed and size >= min_substring_length and token in value:
                return category
    return None


def build_tokens(sources, min_token_length=MIN_TOKEN_LENGTH):
    """Normalize and merge raw token sources.

    :param sources: iterable of ``(raw_value, category, substring_allowed)``,
        optionally followed by a ``min_length`` that overrides
        ``min_token_length`` for that source
    :param min_token_length: normalized tokens shorter than this are ignored
    :return: ``{normalized_token: (category, substring_allowed)}``; a token
        coming from several sources keeps the highest priority category and
        is substring-eligible if any of its sources is
    """
    merged = {}
    for raw, category, substring_allowed, *min_length in sources:
        token = normalize(raw)
        if len(token) < (min_length[0] if min_length else min_token_length):
            continue
        categories, allowed = merged.get(token, (set(), False))
        categories.add(category)
        merged[token] = (categories, allowed or substring_allowed)
    return {
        token: (
            next(c for c in CATEGORY_PRIORITY + (COMMON,) if c in categories),
            allowed,
        )
        for token, (categories, allowed) in merged.items()
    }
