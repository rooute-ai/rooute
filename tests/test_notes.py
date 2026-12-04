from app.notes import note_lines


def test_routing_note_is_readable():
    note = '{"source":"d1","reason":"confident","dept":{"Public Lighting":0.99,"Roads":0.004,"Water":0.003,"Parks":0.001},"private_property":0.12}'
    lines = dict(note_lines(note))
    assert lines["Decided by"] == "Decision model"
    assert lines["Reason"] == "confident match"
    assert lines["Dept"].startswith("Public Lighting 99%") and "Parks" not in lines["Dept"]
    assert lines["Private property"] == "12%"


def test_plain_text_and_empty_notes():
    assert note_lines("Pothole seen again") == [("", "Pothole seen again")]
    assert note_lines(None) == [] and note_lines('{"a": 1') == [("", '{"a": 1')]
