"""The STEP and PowerPoint guides carry their quick answers, real screenshots and
troubleshooting (refreshed 2026-12-30 after the December ranking drop)."""
import os


def test_step_post_explains_the_header_and_shows_the_viewer(client):
    body = client.get("/blog/open-step-stp-file-online").get_data(as_text=True)
    assert "Short answer:" in body
    assert "ISO-10303-21;" in body and "AUTOMOTIVE_DESIGN" in body
    assert "<table>" in body and "AP242" in body
    assert "/static/images/blog/inline/open-step-stp-file-online-viewer.webp" in body
    assert os.path.exists("static/images/blog/inline/open-step-stp-file-online-viewer.webp")


def test_powerpoint_post_has_download_copy_and_troubleshooting(client):
    body = client.get("/blog/add-3d-model-to-powerpoint").get_data(as_text=True)
    assert "Short answer:" in body
    assert "A PowerPoint-ready copy from AcademicAR" in body
    assert "If 3D Models is missing or the model won" in body
    assert "/blog/present-3d-without-wifi-offline-powerpoint-presenter" in body
    assert "/static/images/blog/inline/add-3d-model-to-powerpoint-download.webp" in body
    assert os.path.exists("static/images/blog/inline/add-3d-model-to-powerpoint-download.webp")
