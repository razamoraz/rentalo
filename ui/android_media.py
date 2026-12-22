"""
Selección de archivos y captura de fotos nativas en Android.

Sustituye a plyer.filechooser y plyer.camera, que no funcionan en Android moderno:
- filechooser convierte la URI content:// en una ruta física, ilegible sin READ_MEDIA_IMAGES.
- camera entrega una URI file://, prohibida desde Android 7 (FileUriExposedException).

Aquí se lee directamente la URI que concede el selector y la cámara escribe en una URI de
MediaStore, por lo que no hace falta ningún permiso de fotos ni de cámara. CAMERA no debe
declararse en buildozer.spec: si se declara sin estar concedido, Android bloquea el intent.

Solo debe importarse en Android (requiere jnius y el paquete android de python-for-android).
"""
import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Callable, Dict, Optional

from android import activity, mActivity  # type: ignore
from android.permissions import check_permission, request_permissions  # type: ignore
from jnius import autoclass, cast  # type: ignore
from kivy.clock import Clock
from kivy.logger import Logger

PathCallback = Callable[[Optional[str]], None]

RESULT_OK = -1  # android.app.Activity.RESULT_OK
WRITE_STORAGE = "android.permission.WRITE_EXTERNAL_STORAGE"
POST_NOTIFICATIONS = "android.permission.POST_NOTIFICATIONS"
TEMP_PREFIX = "rentalo_sel_"
TEMP_MAX_AGE_SECONDS = 24 * 3600

# Un único listener permanente: desregistrarlo dentro de onActivityResult modificaría la
# lista que PythonActivity está recorriendo (ConcurrentModificationException).
_pending: Dict[int, Callable[[bool, Optional[str]], None]] = {}
_next_request_code = 0x5200
_listener_bound = False


def _on_activity_result(request_code, result_code, intent) -> None:
    """Se ejecuta en el hilo de UI de Android; solo extrae datos y delega al hilo de Kivy."""
    handler = _pending.pop(request_code, None)
    if handler is None:
        return
    uri = intent.getData() if intent else None
    uri_text = uri.toString() if uri else None
    ok = result_code == RESULT_OK
    # SQLite y los widgets solo pueden usarse desde el hilo de Kivy.
    Clock.schedule_once(lambda dt: handler(ok, uri_text), 0)


def _start_for_result(intent, handler: Callable[[bool, Optional[str]], None]) -> None:
    global _next_request_code, _listener_bound
    if not _listener_bound:
        activity.bind(on_activity_result=_on_activity_result)
        _listener_bound = True
    code = _next_request_code
    _next_request_code += 1
    _pending[code] = handler
    try:
        mActivity.startActivityForResult(intent, code)
    except Exception:
        _pending.pop(code, None)
        raise


def _parse_uri(uri_text: str):
    return autoclass("android.net.Uri").parse(uri_text)


def _display_name(uri) -> str:
    """Nombre visible del archivo, saneado para usarse como nombre local."""
    name = None
    try:
        cursor = mActivity.getContentResolver().query(uri, ["_display_name"], None, None, None)
        if cursor:
            try:
                if cursor.moveToFirst():
                    name = cursor.getString(0)
            finally:
                cursor.close()
    except Exception as e:
        Logger.warning(f"renTalo: no se pudo leer el nombre del archivo: {e}")
    return re.sub(r"[^\w.\- ]", "_", name or "").strip(". ")[-100:] or "archivo"


def _purge_old_temp_files(cache_dir: Path) -> None:
    """Las copias pueden contener identificaciones; no se conservan más de un día."""
    for folder in cache_dir.glob(f"{TEMP_PREFIX}*"):
        try:
            if time.time() - folder.stat().st_mtime > TEMP_MAX_AGE_SECONDS:
                shutil.rmtree(folder, ignore_errors=True)
        except OSError:
            pass


def _copy_uri_to_cache(uri_text: str) -> str:
    """Copia el contenido de una URI content:// a la caché privada de la app."""
    uri = _parse_uri(uri_text)
    cache_dir = Path(mActivity.getCacheDir().getAbsolutePath())
    _purge_old_temp_files(cache_dir)

    descriptor = mActivity.getContentResolver().openFileDescriptor(uri, "r")
    if descriptor is None:
        raise OSError(f"No se pudo abrir {uri_text}")
    with os.fdopen(descriptor.detachFd(), "rb") as src:
        folder = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX, dir=cache_dir))
        dest = folder / _display_name(uri)
        with open(dest, "wb") as out:
            shutil.copyfileobj(src, out)
    if dest.stat().st_size == 0:
        raise OSError(f"El archivo está vacío: {uri_text}")
    return str(dest)


def _copy_or_none(uri_text: str) -> Optional[str]:
    try:
        return _copy_uri_to_cache(uri_text)
    except Exception as e:
        Logger.error(f"renTalo: no se pudo leer el archivo elegido: {e}")
        return None


def pick_file(on_selected: PathCallback, mime_type: str) -> None:
    """Abre el selector del sistema y entrega la ruta de una copia local (o None)."""
    Intent = autoclass("android.content.Intent")
    intent = Intent(Intent.ACTION_GET_CONTENT)
    intent.setType(mime_type)
    intent.addCategory(Intent.CATEGORY_OPENABLE)

    def _handle(ok: bool, uri_text: Optional[str]) -> None:
        on_selected(_copy_or_none(uri_text) if ok and uri_text else None)

    _start_for_result(intent, _handle)


def _delete_uri(uri_text: str) -> None:
    try:
        mActivity.getContentResolver().delete(_parse_uri(uri_text), None, None)
    except Exception as e:
        Logger.warning(f"renTalo: no se pudo borrar la foto temporal: {e}")


def _launch_camera(on_captured: PathCallback, filename_prefix: str) -> None:
    Intent = autoclass("android.content.Intent")
    MediaStore = autoclass("android.provider.MediaStore")
    ImagesMedia = autoclass("android.provider.MediaStore$Images$Media")
    ContentValues = autoclass("android.content.ContentValues")

    values = ContentValues()
    values.put("_display_name", f"{filename_prefix}_{int(time.time())}.jpg")
    values.put("mime_type", "image/jpeg")
    uri = mActivity.getContentResolver().insert(ImagesMedia.EXTERNAL_CONTENT_URI, values)
    if uri is None:
        raise OSError("MediaStore no pudo crear la foto")
    photo_uri = uri.toString()

    def _handle(ok: bool, _uri_text: Optional[str]) -> None:
        path = _copy_or_none(photo_uri) if ok else None
        # La foto de la INE no debe quedarse en la galería pública.
        _delete_uri(photo_uri)
        on_captured(path)

    try:
        intent = Intent(MediaStore.ACTION_IMAGE_CAPTURE)
        intent.putExtra(MediaStore.EXTRA_OUTPUT, cast("android.os.Parcelable", uri))
        intent.addFlags(
            Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
        )
        _start_for_result(intent, _handle)
    except Exception:
        _delete_uri(photo_uri)
        raise


def _with_permission(permission: str, on_result: Callable[[bool], None]) -> None:
    """Solicita un permiso si falta y responde siempre en el hilo de Kivy."""
    if check_permission(permission):
        on_result(True)
        return

    def _on_permissions(_permissions, grants) -> None:
        granted = bool(grants) and all(grants)
        Clock.schedule_once(lambda dt: on_result(granted), 0)

    request_permissions([permission], _on_permissions)


def _sdk_int() -> int:
    return autoclass("android.os.Build$VERSION").SDK_INT


def take_photo(on_captured: PathCallback, filename_prefix: str) -> None:
    """Abre la cámara del sistema y entrega la ruta de una copia local (o None)."""
    if _sdk_int() >= 29:
        _launch_camera(on_captured, filename_prefix)
        return

    # Antes de Android 10, insertar en MediaStore requiere permiso de almacenamiento.
    def _after_permission(granted: bool) -> None:
        if not granted:
            on_captured(None)
            return
        try:
            _launch_camera(on_captured, filename_prefix)
        except Exception as e:
            Logger.error(f"renTalo: no se pudo abrir la cámara: {e}")
            on_captured(None)

    _with_permission(WRITE_STORAGE, _after_permission)


def request_notifications(on_result: Callable[[bool], None]) -> None:
    """Desde Android 13 las notificaciones requieren permiso en tiempo de ejecución."""
    if _sdk_int() < 33:
        on_result(True)
        return
    _with_permission(POST_NOTIFICATIONS, on_result)


def _provider_uri(file_path: str):
    """URI content:// de un archivo propio (carpetas permitidas en build_android/file_paths.xml)."""
    File = autoclass("java.io.File")
    FileProvider = autoclass("androidx.core.content.FileProvider")
    authority = f"{mActivity.getPackageName()}.fileprovider"
    return FileProvider.getUriForFile(mActivity, authority, File(str(Path(file_path).resolve())))


def view_image(image_path: str) -> None:
    """Abre una imagen propia en otra app, con acceso de solo lectura a ese archivo."""
    Intent = autoclass("android.content.Intent")
    intent = Intent(Intent.ACTION_VIEW)
    intent.setDataAndType(_provider_uri(image_path), "image/*")
    intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    mActivity.startActivity(intent)


def share(file_path: str, mime_type: str, title: str) -> None:
    """Abre el menú Compartir del sistema, con acceso de solo lectura a ese archivo."""
    Intent = autoclass("android.content.Intent")
    ClipData = autoclass("android.content.ClipData")
    uri = _provider_uri(file_path)
    intent = Intent(Intent.ACTION_SEND)
    intent.setType(mime_type)
    intent.putExtra(Intent.EXTRA_STREAM, cast("android.os.Parcelable", uri))
    # El permiso de lectura solo se propaga a través del chooser si la URI va en ClipData.
    intent.setClipData(ClipData.newRawUri("", uri))
    intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    mActivity.startActivity(Intent.createChooser(intent, title))
