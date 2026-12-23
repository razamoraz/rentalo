"""Pruebas del selector y la cámara de Android con dobles de jnius y python-for-android."""
import importlib
import importlib.util
import os
import sys
import threading
import types
from pathlib import Path
from unittest.mock import MagicMock, patch
from xml.etree import ElementTree

import pytest

from ui import android_bridge

CANCELED = 0
OK = -1


class FakeUri:
    def __init__(self, text):
        self.text = text

    def toString(self):
        return self.text


class FakeAndroid:
    """Simula lo indispensable de Android: contenido por URI, permisos y resultados."""

    def __init__(self, cache_dir: Path):
        self.contents = {}
        self.names = {}
        self.deleted = []
        self.sdk = 36
        self.granted = set()
        self.requested = []
        self.scheduled = []
        self.listeners = []
        self.launched = []

        self.resolver = MagicMock()
        self.resolver.openFileDescriptor.side_effect = self._open
        self.resolver.query.side_effect = self._query
        self.resolver.insert.side_effect = self._insert
        self.resolver.delete.side_effect = lambda uri, *a: self.deleted.append(uri.text)
        self.activity = MagicMock()
        self.activity.getContentResolver.return_value = self.resolver
        self.activity.getCacheDir.return_value.getAbsolutePath.return_value = str(cache_dir)
        self.activity.startActivityForResult.side_effect = (
            lambda intent, code: self.launched.append((intent, code))
        )
        self.classes = {}

    def _open(self, uri, mode):
        if uri.text not in self.contents:
            raise RuntimeError("SecurityException")
        read_fd, write_fd = os.pipe()
        os.write(write_fd, self.contents[uri.text])
        os.close(write_fd)
        return MagicMock(**{"detachFd.return_value": read_fd})

    def _query(self, uri, *args):
        return MagicMock(**{"moveToFirst.return_value": True,
                            "getString.return_value": self.names.get(uri.text)})

    def _insert(self, collection, values):
        return FakeUri("content://media/new")

    def autoclass(self, name):
        if name == "android.net.Uri":
            return types.SimpleNamespace(parse=FakeUri)
        if name == "android.os.Build$VERSION":
            return types.SimpleNamespace(SDK_INT=self.sdk)
        if name == "android.content.Intent":
            cls = self.classes.setdefault(name, MagicMock())
            cls.FLAG_GRANT_READ_URI_PERMISSION = 1
            cls.FLAG_GRANT_WRITE_URI_PERMISSION = 2
            return cls
        return self.classes.setdefault(name, MagicMock())

    def request_permissions(self, permissions, callback):
        self.requested.append((permissions, callback))

    def finish(self, result_code, uri_text=None, request_code=None):
        """Entrega el resultado desde otro hilo, como hace Android."""
        code = self.launched[-1][1] if request_code is None else request_code
        intent = MagicMock(**{"getData.return_value": FakeUri(uri_text)}) if uri_text else None
        t = threading.Thread(target=lambda: [cb(code, result_code, intent) for cb in self.listeners])
        t.start()
        t.join()

    def run_scheduled(self):
        while self.scheduled:
            self.scheduled.pop(0)(0)


@pytest.fixture
def fake(tmp_path):
    fk = FakeAndroid(tmp_path)
    android = types.ModuleType("android")
    android.mActivity = fk.activity
    android.activity = types.SimpleNamespace(
        bind=lambda on_activity_result: fk.listeners.append(on_activity_result)
    )
    permissions = types.ModuleType("android.permissions")
    permissions.check_permission = lambda p: p in fk.granted
    permissions.request_permissions = fk.request_permissions
    jnius = types.ModuleType("jnius")
    jnius.autoclass = fk.autoclass
    jnius.cast = lambda name, obj: obj

    sys.modules.pop("ui.android_media", None)
    with patch.dict(sys.modules, {"android": android, "android.permissions": permissions,
                                  "jnius": jnius}), \
            patch("kivy.utils.platform", "android"):
        module = importlib.import_module("ui.android_media")
        with patch.object(module, "Clock", types.SimpleNamespace(
                schedule_once=lambda fn, dt=0: fk.scheduled.append(fn))):
            yield fk
    sys.modules.pop("ui.android_media", None)


def test_gallery_copies_uri_without_requesting_permissions(fake):
    fake.contents["content://photos/1"] = b"jpeg-bytes"
    fake.names["content://photos/1"] = "../recibo SPEI.jpg"
    got = []

    assert android_bridge.pick_image_file(got.append) is True
    fake.launched[-1][0].setType.assert_called_with("image/*")
    fake.finish(OK, "content://photos/1")
    assert got == [], "el callback no debe ejecutarse en el hilo de UI de Android"
    fake.run_scheduled()

    assert fake.requested == []
    path = Path(got[0])
    assert path.read_bytes() == b"jpeg-bytes"
    assert path.suffix == ".jpg" and "/.." not in str(path)


def test_two_picks_with_same_name_do_not_overwrite(fake):
    got = []
    for i, data in enumerate((b"frente", b"reverso")):
        uri = f"content://photos/{i}"
        fake.contents[uri], fake.names[uri] = data, "foto.jpg"
        android_bridge.pick_image_file(got.append)
        fake.finish(OK, uri)
        fake.run_scheduled()
    assert [Path(p).read_bytes() for p in got] == [b"frente", b"reverso"]
    assert len(fake.listeners) == 1


@pytest.mark.parametrize("code,uri", [(CANCELED, None), (OK, None), (OK, "content://unreadable")])
def test_gallery_cancel_or_failure_returns_none(fake, code, uri):
    got = []
    android_bridge.pick_image_file(got.append)
    fake.finish(code, uri)
    fake.run_scheduled()
    assert got == [None]


def test_unrelated_activity_result_is_ignored(fake):
    got = []
    android_bridge.pick_image_file(got.append)
    fake.finish(OK, "content://x", request_code=1)
    fake.run_scheduled()
    assert got == []


def test_camera_copies_photo_and_removes_it_from_gallery(fake):
    fake.contents["content://media/new"] = b"foto"
    got = []
    assert android_bridge.capture_camera_photo(got.append, "ine_1_front") is True
    fake.finish(OK)
    fake.run_scheduled()
    assert Path(got[0]).read_bytes() == b"foto"
    assert fake.deleted == ["content://media/new"]
    assert fake.requested == []


def test_camera_cancel_and_launch_failure_clean_up(fake):
    got = []
    android_bridge.capture_camera_photo(got.append)
    fake.finish(CANCELED)
    fake.run_scheduled()
    assert got == [None] and len(fake.deleted) == 1

    fake.activity.startActivityForResult.side_effect = RuntimeError("ActivityNotFound")
    assert android_bridge.capture_camera_photo(got.append) is False
    assert got == [None, None] and len(fake.deleted) == 2


@pytest.mark.parametrize("grants,launches", [([True], 1), ([False], 0), ([], 0)])
def test_camera_requests_storage_before_android_10(fake, grants, launches):
    fake.sdk = 28
    got = []
    android_bridge.capture_camera_photo(got.append)
    permissions, callback = fake.requested[0]
    assert permissions == ["android.permission.WRITE_EXTERNAL_STORAGE"]
    callback(permissions, grants)
    fake.run_scheduled()
    assert len(fake.launched) == launches
    assert got == ([] if launches else [None])


@pytest.mark.parametrize("grants,expected", [([True], ["ok"]), ([False], [])])
def test_notifications_wait_for_permission(fake, grants, expected):
    got = []
    android_bridge.request_notification_permission(lambda: got.append("ok"))
    assert got == []
    fake.requested[0][1](fake.requested[0][0], grants)
    fake.run_scheduled()
    assert got == expected


def test_notifications_need_no_request_when_granted_or_old_android(fake):
    got = []
    fake.sdk = 32
    android_bridge.request_notification_permission(lambda: got.append("old"))
    fake.sdk = 36
    fake.granted.add("android.permission.POST_NOTIFICATIONS")
    android_bridge.request_notification_permission(lambda: got.append("granted"))
    assert got == ["old", "granted"] and fake.requested == []


def test_share_grants_read_access_to_provider_uri(fake, tmp_path):
    backup = tmp_path / "respaldo.zip"
    backup.write_bytes(b"zip")
    fake.activity.getPackageName.return_value = "org.rentalo.rentalo"

    result = android_bridge.share_file(str(backup), mime_type="application/zip")

    assert result["success"] is True
    provider = fake.classes["androidx.core.content.FileProvider"]
    assert provider.getUriForFile.call_args[0][1] == "org.rentalo.rentalo.fileprovider"
    uri = provider.getUriForFile.return_value
    Intent = fake.classes["android.content.Intent"]
    intent = Intent.return_value
    intent.setType.assert_called_with("application/zip")
    intent.putExtra.assert_called_with(Intent.EXTRA_STREAM, uri)
    intent.setClipData.assert_called_once()
    intent.addFlags.assert_called_with(1)
    fake.activity.startActivity.assert_called_once_with(Intent.createChooser.return_value)


def test_share_and_view_report_failure(fake, tmp_path):
    photo = tmp_path / "ine.jpg"
    photo.write_bytes(b"x")
    assert android_bridge.view_image_file(str(photo)) is True

    fake.activity.startActivity.side_effect = RuntimeError("ActivityNotFound")
    with patch("webbrowser.open") as browser:
        assert android_bridge.view_image_file(str(photo)) is False
        assert android_bridge.share_file(str(photo))["success"] is False
        browser.assert_not_called()


def test_build_hook_adds_provider_once(tmp_path, monkeypatch):
    path = Path(__file__).parent.parent / "build_android" / "p4a_hook.py"
    spec = importlib.util.spec_from_file_location("p4a_hook", path)
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    manifest = tmp_path / "src" / "main" / "AndroidManifest.xml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
        "<application></application></manifest>", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    hook.before_apk_assemble(None)
    hook.before_apk_assemble(None)
    providers = ElementTree.parse(manifest).getroot().findall("application/provider")
    assert len(providers) == 1


def test_database_lives_outside_the_program_folder(fake, tmp_path):
    storage = types.ModuleType("android.storage")
    storage.app_storage_path = lambda: str(tmp_path / "files")
    with patch.dict(sys.modules, {"android.storage": storage}):
        assert android_bridge.get_database_path() == tmp_path / "files" / "rentalo.db"

    # Sin la ruta segura debe fallar, no usar la carpeta que se borra al actualizar
    with patch.dict(sys.modules, {"android.storage": None}), pytest.raises(ImportError):
        android_bridge.get_database_path()


def test_spec_keeps_data_out_of_google_backup():
    spec = (Path(__file__).parent.parent / "buildozer.spec").read_text(encoding="utf-8")
    assert "android.allow_backup = False" in spec.splitlines()


def test_spec_does_not_declare_blocking_permissions():
    spec = (Path(__file__).parent.parent / "buildozer.spec").read_text(encoding="utf-8")
    line = next(l for l in spec.splitlines() if l.startswith("android.permissions"))
    declared = {p.strip() for p in line.split("=", 1)[1].split(",")}
    assert not declared & {"CAMERA", "READ_MEDIA_IMAGES"}
    assert "POST_NOTIFICATIONS" in declared
