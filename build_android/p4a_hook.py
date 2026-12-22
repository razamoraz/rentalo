"""
Hook de python-for-android: declara el FileProvider en AndroidManifest.xml.

Buildozer no ofrece una opción para añadir un <provider>, así que se inserta después de que
p4a genera el manifiesto y antes de que Gradle compila (el directorio actual es el dist).
"""
from pathlib import Path

MANIFEST = Path("src/main/AndroidManifest.xml")
PROVIDER = """
        <provider
            android:name="androidx.core.content.FileProvider"
            android:authorities="${applicationId}.fileprovider"
            android:exported="false"
            android:grantUriPermissions="true">
            <meta-data
                android:name="android.support.FILE_PROVIDER_PATHS"
                android:resource="@xml/file_paths" />
        </provider>
"""


def before_apk_assemble(toolchain) -> None:
    text = MANIFEST.read_text(encoding="utf-8")
    if "androidx.core.content.FileProvider" in text:
        return
    if text.count("</application>") != 1:
        raise RuntimeError("AndroidManifest.xml inesperado: no se pudo añadir el FileProvider")
    MANIFEST.write_text(
        text.replace("</application>", PROVIDER + "    </application>"), encoding="utf-8"
    )
