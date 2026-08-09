import io
import json
import zipfile

import pytest

from tomato.admin.views.desktop_downloads import _preconfig_arcname
from tomato.models import User


def test_preconfig_arcname_platforms():
    mac = ["tomato-darwin-arm64/tomato.app/Contents/MacOS/tomato",
           "tomato-darwin-arm64/tomato.app/Contents/Resources/app/package.json"]
    assert _preconfig_arcname(mac) == "tomato-darwin-arm64/tomato.app/Contents/Resources/tomato-preconfig.json"

    win = ["tomato-win32-x64/tomato.exe", "tomato-win32-x64/resources/app/package.json"]
    assert _preconfig_arcname(win) == "tomato-win32-x64/resources/tomato-preconfig.json"

    assert _preconfig_arcname(["random.txt"]) is None


@pytest.mark.django_db
def test_download_injects_preconfig(client, settings, tmp_path):
    settings.DESKTOP_DOWNLOADS_DIR = str(tmp_path)
    with zipfile.ZipFile(tmp_path / "tomato-client-linux.zip", "w") as zf:
        zf.writestr("tomato-linux-x64/tomato", "fake-binary")
        zf.writestr("tomato-linux-x64/resources/app/package.json", "{}")

    user = User.objects.create_superuser(username="admin", password="test-password")
    client.force_login(user)

    response = client.get("/utils/desktop_downloads/", {"download": "linux"})
    assert response.status_code == 200
    payload = io.BytesIO(b"".join(response.streaming_content))
    with zipfile.ZipFile(payload) as zf:
        preconfig = json.loads(zf.read("tomato-linux-x64/resources/tomato-preconfig.json"))
    assert preconfig["host"] == "testserver"

    # Unknown platform and missing build both 404
    assert client.get("/utils/desktop_downloads/", {"download": "beos"}).status_code == 404
    assert client.get("/utils/desktop_downloads/", {"download": "windows"}).status_code == 404
