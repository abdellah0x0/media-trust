import pytest

from app.services.vision import hamming_hex


def test_hamming_distance_for_perceptual_hashes():
    assert hamming_hex("0000000000000000", "0000000000000000") == 0
    assert hamming_hex("0000000000000000", "0000000000000001") == 1
    assert hamming_hex("00000000000000ff", "0000000000000000") == 8


def test_hamming_rejects_malformed_or_different_length_hashes():
    with pytest.raises(ValueError, match="mal formée"):
        hamming_hex("xyz", "000")
    with pytest.raises(ValueError, match="longueur"):
        hamming_hex("00", "0000")
