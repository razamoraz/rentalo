[app]

# (str) Title of your application
title = renTalo

# (str) Package name
package.name = rentalo

# (str) Package domain (needed for android/ios packaging)
package.domain = org.rentalo

# (str) Source code where the main.py lives
source.dir = .

# (list) Source files to include
source.include_exts = py,png,jpg,kv,atlas,json,db

# (list) Source files to exclude
source.exclude_dirs = tests,build_android,bin,.venv,.pytest_cache,.git,exportaciones_rentalo,exportaciones_rentafacil

# (str) Application versioning
version = 1.0.0

# (list) Application requirements
requirements = python3,kivy==2.3.2,kivymd==1.2.0,pillow,plyer==2.1.0

# (str) Supported orientation (one of landscape, sensorLandscape, portrait or all)
orientation = portrait

# (bool) Indicate if the application should be fullscreen or not
fullscreen = 0

# (list) Permissions for WhatsApp links, storage backup, local notifications
# Do NOT add CAMERA or READ_MEDIA_IMAGES: photos go through the system picker and camera app,
# which need no permission, and declaring CAMERA without holding it blocks the camera intent.
android.permissions = INTERNET,WRITE_EXTERNAL_STORAGE,POST_NOTIFICATIONS,VIBRATE,WAKE_LOCK,RECEIVE_BOOT_COMPLETED

# (int) Target Android API
android.api = 34

# (int) Minimum API your APK will support
android.minapi = 21

# (int) Android SDK version to use
android.sdk = 34

# (str) Android NDK version to use
android.ndk = 25b

# (bool) Automatically accept SDK license
android.accept_sdk_license = True

# (str) The Android archs to build for
android.archs = arm64-v8a

# FileProvider: lets other apps read a shared backup or photo through a content:// URI.
# The hook adds its <provider> entry to the manifest, which buildozer has no option for.
android.enable_androidx = True
android.gradle_dependencies = androidx.core:core:1.6.0
android.res_xml = build_android/file_paths.xml
p4a.hook = build_android/p4a_hook.py

# (bool) Android auto backup would upload the database and ID photos to the Google account
android.allow_backup = False

[buildozer]

# (int) Log level (0 = error only, 1 = info, 2 = debug)
log_level = 2

# (int) Display warning if buildozer is run as root
warn_on_root = 1
