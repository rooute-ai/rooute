from app.geo import distance_km, inside_area
from tests.conftest import make_jpeg

PRAGUE = (50.0755, 14.4378)
PASSWORD = "test-password-123"
DESC = "Street lights, lamp posts and the electrical cabinets that power them."


def login(client):
    r = client.post("/admin/login", data={"password": PASSWORD}, follow_redirects=False)
    assert r.status_code == 303


def set_area(client, lat=PRAGUE[0], lng=PRAGUE[1], radius="5", name="Test Municipality"):
    return client.post("/admin/setup/area", data={"name": name, "lat": str(lat), "lng": str(lng),
                                                  "radius": radius}, follow_redirects=False)


def add_department(client, name="Public lighting", email="light@city.example", phone="", desc=DESC):
    return client.post("/admin/setup/departments",
                       data={"name": name, "contact_email": email, "contact_phone": phone,
                             "description": desc}, follow_redirects=False)


def post_report(client, lat=PRAGUE[0], lng=PRAGUE[1]):
    return client.post("/report", data={"lat": str(lat), "lng": str(lng), "accuracy": "10", "notes": "x"},
                       files={"photo": ("p.jpg", make_jpeg(), "image/jpeg")}, follow_redirects=False)


def test_distance_is_about_right():
    assert 180 < distance_km(50.0755, 14.4378, 49.1951, 16.6068) < 190
    assert inside_area(50.08, 14.44, (50.0755, 14.4378, 5))
    assert not inside_area(51.5074, -0.1278, (50.0755, 14.4378, 5))


def test_seed_catalogue_is_loaded_on_start(client):
    login(client)
    page = client.get("/admin/setup/catalogue").text
    assert "Roads &amp; traffic" in page or "Roads & traffic" in page
    assert "Pothole" in page


def test_admin_is_sent_to_setup_until_onboarded(client):
    login(client)
    r = client.get("/admin", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/admin/setup"


def test_setup_pages_require_admin(client):
    r = client.get("/admin/setup/area", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/admin"


def test_area_validation(client):
    login(client)
    bad = client.post("/admin/setup/area", data={"name": "", "lat": "999", "lng": "0", "radius": "0"})
    assert bad.status_code == 400
    assert "Give the municipality a name" in bad.text
    assert "radius must be between" in bad.text


def test_department_needs_contact_and_description(client):
    login(client)
    r = add_department(client, email="", phone="", desc="short")
    assert r.status_code == 400
    assert "shared inbox or a shared phone line" in r.text
    assert "at least 20 characters" in r.text


def test_finish_blocked_without_area_and_departments(client):
    login(client)
    r = client.post("/admin/setup/finish", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/admin/setup/review"
    assert client.get("/admin", follow_redirects=False).headers["location"] == "/admin/setup"


def test_full_onboarding_flow(client):
    login(client)
    assert set_area(client).status_code == 303
    assert add_department(client, "Public lighting", "light@city.example").status_code == 303
    assert add_department(client, "Waste office", "waste@city.example",
                          desc="Bins, illegal dumping and cleaning of public spaces.").status_code == 303
    review = client.get("/admin/setup/review").text
    assert "Public lighting" in review and "Waste office" in review
    assert client.post("/admin/setup/finish", follow_redirects=False).status_code == 303
    assert "Reports" in client.get("/admin").text


def test_reports_outside_the_area_are_rejected(client):
    login(client)
    set_area(client, radius="5")
    add_department(client)
    assert post_report(client, *PRAGUE).status_code == 303
    outside = post_report(client, lat=51.5074, lng=-0.1278)
    assert outside.status_code == 400
    assert "outside Test Municipality" in outside.text


def test_deleting_a_department(client):
    login(client)
    add_department(client, "Temp", "temp@city.example")
    import re
    dept_list = client.get("/admin/setup/departments").text
    dept_id = re.search(r'/admin/setup/departments/([0-9a-f-]+)/delete', dept_list).group(1)
    assert client.post(f"/admin/setup/departments/{dept_id}/delete", follow_redirects=False).status_code == 303
    assert "Temp" not in client.get("/admin/setup/departments").text
