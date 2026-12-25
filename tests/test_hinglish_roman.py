import re

from GameplayAutomation.tools import hinglish_captions as hc

DEV = re.compile(r"[\u0900-\u097F]")


def test_to_roman_removes_all_devanagari_and_keeps_english():
    samples = [
        "भाई, क्या सीन है!",
        "अरे यार गाड़ी किधर जा रही है?",
        "AUTO DRIVE MODE भी है",
        "तेरा आवाज कट रहा है, गेम लॉबी बंद हो गया",
        "Already Roman Hinglish bhai!",
    ]
    for s in samples:
        out = hc.to_roman(s)
        assert not DEV.search(out), f"Devanagari leaked: {out}"
    assert "bhai" in hc.to_roman("भाई, क्या सीन है!").lower()
    assert "kya" in hc.to_roman("भाई, क्या सीन है!").lower()
    assert "AUTO DRIVE MODE bhi hai" == hc.to_roman("AUTO DRIVE MODE भी है")
    assert hc.to_roman("Already Roman Hinglish bhai!") == "Already Roman Hinglish bhai!"


def test_subtitles_write_zero_devanagari(tmp_path):
    ass = tmp_path / "words.ass"
    hc.subtitles(
        ass,
        "भाई क्या सीन है",
        [(0.0, 2.0, 0, "अरे भाई जल्दी भागो"), (2.0, 4.0, 1, "गाड़ी बंद हो गया!")],
        5.0,
    )
    content = ass.read_text(encoding="utf-8")
    assert not DEV.search(content)
    assert "BHAI KYA SCENE HAI" in content
    assert "are bhai jaldi bhaago" in content
