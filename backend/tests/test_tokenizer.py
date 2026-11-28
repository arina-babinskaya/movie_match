import json

import pytest

from app.nlp.tokenizer import BOS_ID, EOS_ID, SPECIAL_TOKENS, UNK_ID, TokenizerConfig, WordTokenizer, words


def test_unicode_punctuation_numbers_and_negation():
    assert words("Ёлки, не сдавайся!  O’Connor и Jean‑Luc. I don't know, 3.14 is a number (2024).") == [
        "ёлки", "не", "сдавайся", "o'connor", "и", "jean-luc", "i", "don't", "know", "3.14", "is", "a", "number", "2024",
    ]
    assert words("Cafe\u0301 Е\u0308ж 東京 हिंदी") == ["café", "ёж", "東京", "हिंदी"]
    assert words("Éric Оля", lowercase=False) == ["Éric", "Оля"]


def test_frequency_ties_limit_and_fixed_ids():
    config = TokenizerConfig(min_freq=2, max_vocab_size=8)
    tokenizer = WordTokenizer.fit(["z a b b c", "Z d a C e b"], config)
    other = WordTokenizer.fit(["Z d a C e b", "z a b b c"], config)
    assert tokenizer.id_to_token == other.id_to_token == (*SPECIAL_TOKENS, "b", "a", "c")
    assert tokenizer.frequencies == (0, 0, 0, 0, 0, 3, 2, 2)
    assert {token: tokenizer.token_to_id[token] for token in SPECIAL_TOKENS} == dict(zip(SPECIAL_TOKENS, range(5)))
    assert tokenizer.encode("b z a !") == [BOS_ID, 5, UNK_ID, 6, EOS_ID]
    assert tokenizer.encode("b", add_boundaries=False) == [5]
    assert tokenizer.decode([0, BOS_ID, 5, UNK_ID, EOS_ID]) == "b [UNK]"
    assert tokenizer.decode([BOS_ID, 5, EOS_ID], skip_boundaries=False) == "[BOS] b [EOS]"
    with pytest.raises(ValueError, match="out of range"):
        tokenizer.decode([-1])


def test_vocabulary_save_and_load(tmp_path):
    path = tmp_path / "vocabulary.json"
    tokenizer = WordTokenizer.fit(["Éric Éric не Не Bonjour"], TokenizerConfig(False, 1, 8))
    tokenizer.save(path)
    restored = WordTokenizer.load(path)
    assert restored.config == tokenizer.config
    assert restored.token_to_id == tokenizer.token_to_id
    assert restored.frequencies == tokenizer.frequencies
    assert restored.encode("Éric не") == tokenizer.encode("Éric не")
    payload = json.loads(path.read_bytes())
    payload["tokens"][0]["id"] = 9
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="contiguous"):
        WordTokenizer.load(path)
