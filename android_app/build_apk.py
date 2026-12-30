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
    args = [str(flet_exe), "build", "apk", "--yes", "--no-rich-output", *sys.argv[1:]]
    print("Running:", " ".join(args))
    try:
        res = subprocess.run(args, cwd=str(ANDROID_ROOT), env=env)
        if res.returncode != 0:
            raise SystemExit(res.returncode)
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
