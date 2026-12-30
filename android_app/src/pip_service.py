from typing import Optional

import flet as ft


@ft.control("TitlePip")
class TitlePip(ft.Service):
    on_change: Optional[ft.ControlEventHandler["TitlePip"]] = None

    async def is_supported(self) -> bool:
        try:
            return bool(await self._invoke_method("is_supported"))
        except Exception:
            return False

    async def enter_pip(self, width: int = 16, height: int = 9) -> bool:
        try:
            return bool(
                await self._invoke_method(
                    "enter_pip",
                    {"width": int(width), "height": int(height)},
                )
            )
        except Exception:
            return False

    async def is_in_pip(self) -> bool:
        try:
            return bool(await self._invoke_method("is_in_pip"))
        except Exception:
            return False

    async def scan_media(self, path: str) -> bool:
        try:
            return bool(await self._invoke_method("scan_media", {"path": str(path)}))
        except Exception:
            return False
