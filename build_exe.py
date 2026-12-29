import os
import secrets
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ICON = str(ROOT / "app" / "assets" / "icon.ico")
STATIC_DATA = f"{ROOT / 'app' / 'static'};app/static"
ASSETS_DATA = f"{ROOT / 'app' / 'assets'};app/assets"
EMBEDDED_MOD = ROOT / "app" / "_embedded_token.py"


def resolve_build_token() -> str:
    tok = (os.environ.get("TD_API_TOKEN") or os.environ.get("KODIK_API_TOKEN") or "").strip()
    if tok:
        return tok
    local_file = ROOT / "token.local"
    if local_file.is_file():
        return local_file.read_text(encoding="utf-8").strip()
    return ""


def write_embedded_token_module(token: str) -> bool:
    if not token:
        if EMBEDDED_MOD.exists():
            EMBEDDED_MOD.unlink()
        return False
    raw = token.encode("utf-8")
    mask = secrets.token_bytes(len(raw))
    xored = bytes(a ^ b for a, b in zip(raw, mask))
    code = (
        f"_M = {list(mask)!r}\n"
        f"_D = {list(xored)!r}\n\n\n"
        "def get_token() -> str:\n"
        "    return bytes(a ^ b for a, b in zip(_D, _M)).decode('utf-8')\n"
    )
    EMBEDDED_MOD.write_text(code, encoding="utf-8")
    return True


def cleanup_embedded_token_module():
    if EMBEDDED_MOD.exists():
        try:
            EMBEDDED_MOD.unlink()
        except OSError:
            pass


def run_build(args: list):
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", *args]
    print("Building:", " ".join(cmd), flush=True)
    res = subprocess.run(cmd, cwd=str(ROOT))
    if res.returncode != 0:
        raise SystemExit(res.returncode)


def build_main(has_embedded: bool):
    extra = ["--hidden-import", "app._embedded_token"] if has_embedded else []
    run_build(
        [
            "--onefile",
            "--windowed",
            "--name",
            "TitleDownloader",
            "--icon",
            ICON,
            "--add-data",
            STATIC_DATA,
            "--add-data",
            ASSETS_DATA,
            "--collect-all",
            "webview",
            "--collect-all",
            "pythonnet",
            "--collect-all",
            "clr_loader",
            "--collect-binaries",
            "imageio_ffmpeg",
            "--hidden-import",
            "aiohttp_socks",
            "--hidden-import",
            "python_socks.async_.asyncio",
            *extra,
            str(ROOT / "main.py"),
        ]
    )


def build_lite(has_embedded: bool):
    extra = ["--hidden-import", "app._embedded_token"] if has_embedded else []
    run_build(
        [
            "--onefile",
            "--windowed",
            "--name",
            "TitleDownloader-Lite",
            "--icon",
            ICON,
            "--add-data",
            STATIC_DATA,
            "--add-data",
            ASSETS_DATA,
            "--collect-binaries",
            "imageio_ffmpeg",
            "--hidden-import",
            "aiohttp_socks",
            "--hidden-import",
            "python_socks.async_.asyncio",
            "--exclude-module",
            "webview",
            "--exclude-module",
            "pythonnet",
            "--exclude-module",
            "clr_loader",
            "--exclude-module",
            "bottle",
            *extra,
            str(ROOT / "lite.py"),
        ]
    )


def main():
    targets = sys.argv[1:] or ["main", "lite"]
    token = resolve_build_token()
    has_embedded = write_embedded_token_module(token)
    print(f"Embedded obfuscated token: {'YES' if has_embedded else 'NO'}", flush=True)
    try:
        if "main" in targets:
            build_main(has_embedded)
        if "lite" in targets:
            build_lite(has_embedded)
    finally:
        cleanup_embedded_token_module()
    print("Done. Output in:", ROOT / "dist")


if __name__ == "__main__":
    main()
