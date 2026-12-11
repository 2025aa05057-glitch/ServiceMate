from datetime import date

from helpers import ROOT  # noqa: F401

from agent.language import classify_confirmation, detect_language, extract_reading, normalise, resolve_month

D = date(2026, 11, 15)


def test_detect_language():
    assert detect_language("What was my bill for October?")["lang"] == "en"
    assert detect_language("Mera October ka bijli bill kitna hai?")["lang"] == "hinglish"
    assert detect_language("मेरा बिल कितना है")["lang"] == "hi"


def test_resolve_month():
    assert resolve_month("October", D) == "2026-10"
    assert resolve_month("pichle mahine ka", D) == "2026-10"
    assert resolve_month("is mahine", D) == "2026-11"
    assert resolve_month("December", D) == "2025-12"          # most recent December
    assert resolve_month("December 2026", D) == "2026-12"
    assert resolve_month("navambar", D) == "2026-11"
    assert resolve_month("I may pay later", D) is None        # 'may' is not a month here


def test_extract_reading():
    assert extract_reading("reading 5,620 hai") == 5620
    assert extract_reading("Sector 21 reading 4521 on 2026-11-10") == 4521
    assert extract_reading("bill for October 2026") is None


def test_confirmation_edge_cases():
    assert classify_confirmation("haan") == "yes"
    assert classify_confirmation("ji theek hai") == "yes"
    assert classify_confirmation("mat karo") == "no"
    assert classify_confirmation("rehne do") == "no"
    assert classify_confirmation("no wait yes") == "unclear"   # mixed signal -> ask again
    assert classify_confirmation("what is the weather like today in Pune") == "unclear"


def test_normalise():
    assert "outage" in normalise("Mere area mein power cut hai kya?")
    assert "remember" in normalise("yaad rakhna")
