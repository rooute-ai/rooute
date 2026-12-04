import io

from PIL import Image

from app.glyph import glyph_svg
from app.images import InvalidImage, save_report_image
from app.bootstrap import hash_password, verify_password
from tests.conftest import make_jpeg

VALID_FORM = {"lat": "50.0755", "lng": "14.4378", "accuracy": "12", "notes": "Pothole"}


def post_report(client, photo=None, **overrides):
    data = {**VALID_FORM, **overrides}
    files = {"photo": ("p.jpg", photo if photo is not None else make_jpeg(), "image/jpeg")}
    return client.post("/report", data=data, files=files, follow_redirects=False)


def test_form_renders(client):
    r = client.get("/report")
    assert r.status_code == 200
    assert 'id="report-form"' in r.text
    assert "leaflet.js" in r.text


def test_valid_report_redirects_to_tracker_and_sets_citizen_cookie(client):
    r = post_report(client)
    assert r.status_code == 303
    assert r.headers["location"].startswith("/r/")
    assert "rouute_citizen" in r.cookies or "rouute_citizen" in client.cookies
    tracker = client.get(r.headers["location"])
    assert tracker.status_code == 200
    assert "Looking for an owner" in tracker.text


def test_report_appears_on_my_page_for_same_device(client):
    r = post_report(client)
    page = client.get("/my")
    assert r.headers["location"] in page.text or r.headers["location"].split("/r/")[1] in page.text


def test_report_without_photo_needs_notes(client):
    r = client.post("/report", data={**VALID_FORM, "notes": ""}, files={"photo": ("", b"", "application/octet-stream")})
    assert r.status_code == 400
    assert "photo or describe the problem" in r.text


def test_report_without_photo_is_accepted_with_notes(client):
    r = client.post("/report", data=VALID_FORM, files={"photo": ("", b"", "application/octet-stream")},
                    follow_redirects=False)
    assert r.status_code == 303
    page = client.get(r.headers["location"])
    assert page.status_code == 200 and "Pothole" in page.text


def test_missing_location_is_rejected(client):
    r = post_report(client, lat="", lng="")
    assert r.status_code == 400
    assert "location" in r.text.lower()


def test_imprecise_location_is_rejected(client):
    r = post_report(client, accuracy="800")
    assert r.status_code == 400
    assert "imprecise" in r.text


def test_non_image_upload_is_rejected(client):
    r = client.post("/report", data=VALID_FORM,
                    files={"photo": ("p.txt", b"not an image", "text/plain")})
    assert r.status_code == 400


def test_unknown_tracker_slug_is_404(client):
    assert client.get("/r/doesnotexist").status_code == 404
    assert client.get("/r/../../etc").status_code == 404


def test_uploaded_photo_has_exif_stripped(client, tmp_path):
    r = post_report(client, photo=make_jpeg(exif_gps=True))
    slug = r.headers["location"].split("/r/")[1]
    row = client.get(f"/r/{slug}").text
    name = row.split('/media/')[1].split('"')[0]
    served = client.get(f"/media/{name}")
    assert served.status_code == 200
    img = Image.open(io.BytesIO(served.content))
    assert 0x8825 not in img.getexif()


def test_media_rejects_path_traversal(client):
    assert client.get("/media/..%2Fqr.png").status_code == 404
    assert client.get("/media/abc.jpg").status_code == 404


def test_save_report_image_rejects_non_photo(tmp_path):
    try:
        save_report_image(b"garbage", tmp_path)
    except InvalidImage:
        return
    raise AssertionError("expected InvalidImage")


def test_glyph_is_deterministic_and_svg():
    assert glyph_svg("abc123") == glyph_svg("abc123")
    assert glyph_svg("abc123").startswith("<svg")


def test_password_hash_roundtrip():
    stored = hash_password("correct horse")
    assert verify_password("correct horse", stored)
    assert not verify_password("wrong", stored)


def test_admin_login_flow(client):
    assert "Sign in" in client.get("/admin").text
    bad = client.post("/admin/login", data={"password": "nope"})
    assert bad.status_code == 401
    good = client.post("/admin/login", data={"password": "test-password-123"}, follow_redirects=False)
    assert good.status_code == 303
    # Not onboarded yet, so the admin is sent to setup.
    page = client.get("/admin")
    assert "Set up" in page.text


def test_admin_reports_hidden_without_login(client):
    post_report(client)
    assert "Sign in" in client.get("/admin").text
