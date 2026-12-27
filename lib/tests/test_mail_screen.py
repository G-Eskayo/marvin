"""mail_screen hides what no model should see: one-time codes, magic/sign-in links and reset links (ticket 1406, from
the Nod trial's privacy screen). Tests try to break it: codes in every phrasing we've seen, links that hide their
purpose, and ordinary text (prices, years, zip codes, job req numbers, posting links) that must survive."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import mail_screen as ms  # noqa: E402

H = ms.HIDDEN


# ── one-time codes ──────────────────────────────────────────────────────────

def test_hides_a_verification_code_after_its_label():
    assert ms.screen("Your verification code is 482913.") == f"Your verification code is {H}."


def test_hides_codes_in_the_phrasings_vendors_use():
    for text in ("Use code 7734 to sign in", "one-time passcode: 55 12 98", "Your OTP is 019283",
                 "security code - 448812", "Enter 384756 to verify your email", "PIN: 9921",
                 "Your Workday verification code: A7K-29Q"):
        out = ms.screen(text)
        assert not any(ch.isdigit() for ch in out.replace(H, "")), (text, out)


def test_hides_a_code_on_its_own_line_after_a_code_sentence():
    text = "Here is your one-time code:\n\n    613 204\n\nIt expires in 10 minutes."
    out = ms.screen(text)
    assert "613" not in out and "204" not in out and "expires in 10 minutes" in out


def test_keeps_numbers_that_are_not_codes():
    text = ("Salary $125,000–$135,000. Posted 2026-12-01. Req REF089009W, 3 years of experience, "
            "Highlands Ranch, CO 80129. Interview on Dec 9 at 10:20.")
    assert ms.screen(text) == text


# ── links ───────────────────────────────────────────────────────────────────

def test_hides_magic_sign_in_and_reset_links():
    for url in ("https://accounts.example.com/reset-password?token=abc123",
                "https://app.greenhouse.io/users/magic_link/eyJhbGciOi",
                "https://login.example.com/verify?code=99812&email=x",
                "https://example.myworkdayjobs.com/en-US/External/login?redirect=1&otp=1",
                "https://id.example.com/auth/confirm/8f2c9a1e-77aa-4c55-9d1e-0b9f3e2a1c44",
                "https://example.com/unsubscribe?u=1234&sig=ff09"):
        out = ms.screen(f"Click here: {url} to continue")
        assert url not in out and H in out, url


def test_keeps_ordinary_job_posting_links():
    text = ("Apply: https://boards.greenhouse.io/anduril/jobs/4567890 or "
            "https://jobs.lever.co/acme/3f1c2d7e-role and https://www.linkedin.com/jobs/view/3901234567/")
    assert ms.screen(text) == text


def test_a_long_opaque_token_in_any_link_is_hidden():
    url = "https://click.example.com/ls/click?upn=u001.Qk9xYz1mZ2h0aXR5LW5vdGhpbmctdG8tc2VlLWhlcmU0Mzk4"
    assert url not in ms.screen(url)


# ── shape and robustness ───────────────────────────────────────────────────

def test_empty_and_none_give_empty():
    assert ms.screen("") == "" and ms.screen(None) == ""


def test_is_idempotent():
    text = "code 482913 and https://x.com/reset?token=abc"
    once = ms.screen(text)
    assert ms.screen(once) == once


def test_large_input_is_linear_not_catastrophic():
    import time
    text = ("a" * 5000 + " https://x.com/" + "b" * 5000 + " code " + "1" * 50 + "\n") * 40
    t = time.perf_counter()
    ms.screen(text)
    assert time.perf_counter() - t < 1.0


def test_reports_what_it_hid_without_the_values():
    out, counts = ms.screen_with_counts("code 482913, reset https://x.com/reset?token=abc")
    assert counts == {"codes": 1, "links": 1}
    assert "482913" not in repr(counts)
