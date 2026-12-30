import os
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

ANDROID_ROOT = Path(__file__).resolve().parent
REPO_ROOT = ANDROID_ROOT.parent
EMBEDDED_FILE = ANDROID_ROOT / "src" / "_embedded_token.py"
TOKEN_FILE = REPO_ROOT / "token.local"
NATIVE_PIP_DIR = ANDROID_ROOT / "native_pip"
FLUTTER_DIR = ANDROID_ROOT / "build" / "flutter"


def read_token() -> str:
    tok = (os.environ.get("TD_API_TOKEN") or os.environ.get("KODIK_API_TOKEN") or "").strip()
    if tok:
        return tok
    for candidate in (ANDROID_ROOT / "token.local", TOKEN_FILE):
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8").strip()
    return ""


def write_embedded_token(token: str):
    if not token:
        if EMBEDDED_FILE.exists():
            EMBEDDED_FILE.unlink()
        return
    raw = token.encode("utf-8")
    key = secrets.token_bytes(len(raw))
    enc = bytes(a ^ b for a, b in zip(raw, key))
    content = (
        f"_K = {list(key)!r}\n"
        f"_D = {list(enc)!r}\n"
        "def get_token() -> str:\n"
        "    return bytes(a ^ b for a, b in zip(_D, _K)).decode('utf-8')\n"
    )
    EMBEDDED_FILE.write_text(content, encoding="utf-8")


def patch_native_pip() -> bool:
    if not FLUTTER_DIR.is_dir():
        return False
    changed = False

    manifest = FLUTTER_DIR / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
    if manifest.is_file():
        txt = manifest.read_text(encoding="utf-8")
        if 'android:supportsPictureInPicture="true"' not in txt:
            target = 'android:name=".MainActivity"'
            if target in txt:
                txt = txt.replace(
                    target,
                    target + '\n            android:supportsPictureInPicture="true"',
                    1,
                )
                manifest.write_text(txt, encoding="utf-8")
                changed = True

    kt_src = NATIVE_PIP_DIR / "MainActivity.kt"
    kt_dst = (
        FLUTTER_DIR
        / "android"
        / "app"
        / "src"
        / "main"
        / "kotlin"
        / "com"
        / "titledownloader"
        / "titledownloader"
        / "MainActivity.kt"
    )
    if kt_src.is_file() and kt_dst.parent.is_dir():
        src_txt = kt_src.read_text(encoding="utf-8")
        if not kt_dst.is_file() or kt_dst.read_text(encoding="utf-8") != src_txt:
            kt_dst.write_text(src_txt, encoding="utf-8")
            changed = True

    dart_src = NATIVE_PIP_DIR / "pip_extension.dart"
    dart_dst = FLUTTER_DIR / "lib" / "pip_extension.dart"
    if dart_src.is_file() and dart_dst.parent.is_dir():
        src_txt = dart_src.read_text(encoding="utf-8")
        if not dart_dst.is_file() or dart_dst.read_text(encoding="utf-8") != src_txt:
            dart_dst.write_text(src_txt, encoding="utf-8")
            changed = True

    main_dart = FLUTTER_DIR / "lib" / "main.dart"
    if main_dart.is_file():
        txt = main_dart.read_text(encoding="utf-8")
        updated = txt
        if "import 'pip_extension.dart';" not in updated:
            updated = updated.replace(
                "import 'flet_generated.dart';",
                "import 'flet_generated.dart';\nimport 'pip_extension.dart';",
                1,
            )
        if "PipExtension()" not in updated:
            updated = updated.replace(
                "for (var ext in extensions) {",
                "if (!extensions.any((e) => e is PipExtension)) {\n    extensions.add(PipExtension());\n  }\n  for (var ext in extensions) {",
                1,
            )
        if updated != txt:
            main_dart.write_text(updated, encoding="utf-8")
            changed = True

    return changed


def find_flutter_bat() -> str:
    found = shutil.which("flutter")
    if found:
        return found
    base = Path.home() / "flutter"
    if base.is_dir():
        for cand in sorted(base.glob("*/bin/flutter.bat"), reverse=True):
            return str(cand)
    return "flutter"


def main():
    token = read_token()
    write_embedded_token(token)
    print("Embedded obfuscated token:", "YES" if token else "NO (empty)")
    flet_exe = Path(sys.executable).parent / ("flet.exe" if sys.platform == "win32" else "flet")
    if not flet_exe.exists():
        flet_exe = Path(shutil.which("flet") or "flet")
    env = os.environ.copy()
    sdk_dir = Path.home() / "AppData" / "Local" / "Android" / "Sdk"
    if sdk_dir.is_dir() and not env.get("ANDROID_HOME"):
        env["ANDROID_HOME"] = str(sdk_dir)
        env["ANDROID_SDK_ROOT"] = str(sdk_dir)

    patch_native_pip()

    args = [str(flet_exe), "build", "apk", "--yes", "--no-rich-output", *sys.argv[1:]]
    print("Running:", " ".join(args))
    try:
        res = subprocess.run(args, cwd=str(ANDROID_ROOT), env=env)
        if res.returncode != 0:
            raise SystemExit(res.returncode)

        if patch_native_pip():
            print("Rebuilding APK with native Android PiP patch...")
            fl = find_flutter_bat()
            r2 = subprocess.run(
                [
                    fl,
                    "build",
                    "apk",
                    "--target-platform",
                    "android-arm64,android-x64,android-arm",
                    "--build-name",
                    "1.0.0",
                    "--no-version-check",
                    "--suppress-analytics",
                ],
                cwd=str(FLUTTER_DIR),
                env=env,
            )
            if r2.returncode != 0:
                raise SystemExit(r2.returncode)
            built_apk = FLUTTER_DIR / "build" / "app" / "outputs" / "flutter-apk" / "app-release.apk"
            out_apk = ANDROID_ROOT / "build" / "apk" / "titledownloader.apk"
            out_apk.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(built_apk, out_apk)
    finally:
        if EMBEDDED_FILE.exists():
            EMBEDDED_FILE.unlink()
    out_dir = ANDROID_ROOT / "build" / "apk"
    print("APK output dir:", out_dir)
    if out_dir.is_dir():
        for f in sorted(out_dir.glob("*.apk")):
            print(f"  {f} ({f.stat().st_size / 1048576:.1f} MB)")


if __name__ == "__main__":
    main()
