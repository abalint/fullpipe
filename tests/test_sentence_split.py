"""Sentence merging must not cut Japanese text at an ASCII dot that is a
decimal point, a domain or an abbreviation (2026-12-01: the punctuation gate
split 23.5センチ / 0.6度 / R.I.J. / 乗り換え.com in 6 of 12 episodes)."""
from engine import srt_parser as SP
from engine.punctuation import get_language_config

ENDERS = get_language_config("Japanese")["sentence_enders"]


def texts(subs):
    return [t for _, _, t in SP.merge_to_sentences(subs, ENDERS)]


def test_decimal_across_blocks_stays_whole():
    assert texts([(0, 2, "長さが23."), (2, 4, "5センチです。")]) == ["長さが23.5センチです。"]


def test_decimal_domain_and_abbreviation_inside_a_block():
    out = texts([(0, 6, "次は0.6度。R.I.J.の走者です。乗り換え.comで買った。")])
    assert out == ["次は0.6度。", "R.I.J.の走者です。", "乗り換え.comで買った。"]


def test_japanese_enders_still_split():
    assert texts([(0, 4, "行く？行かない！終わり。")]) == ["行く？", "行かない！", "終わり。"]
