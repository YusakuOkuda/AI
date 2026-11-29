"""Panda3D entry point for the LAN FPS prototype."""

from __future__ import annotations

import logging
import sys

from panda3d.core import loadPrcFileData

from config import Settings, load_settings, save_settings


def configure_engine(settings: Settings) -> None:
    loadPrcFileData("warehouse-fps", f"win-size {settings.width} {settings.height}")
    loadPrcFileData("warehouse-fps", f"fullscreen {'true' if settings.fullscreen else 'false'}")
    loadPrcFileData("warehouse-fps", "window-title Warehouse Numbers FPS")
    loadPrcFileData("warehouse-fps", "sync-video true")
    loadPrcFileData("warehouse-fps", "show-frame-rate-meter false")
    loadPrcFileData("warehouse-fps", "audio-library-name null")
    loadPrcFileData("warehouse-fps", "notify-level warning")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = load_settings()
    configure_engine(settings)

    try:
        from direct.showbase.ShowBase import ShowBase
        from direct.gui.OnscreenText import OnscreenText
        from panda3d.core import TextNode
    except ImportError:
        logging.exception("Panda3D is unavailable. Install dependencies with: python -m pip install -r requirements.txt")
        return 1

    class WarehouseFPSApp(ShowBase):
        def __init__(self) -> None:
            super().__init__()
            self.disableMouse()
            self.setBackgroundColor(0.035, 0.055, 0.075, 1)
            self.accept("escape", self.userExit)
            self.accept("f11", self.toggle_fullscreen)
            self.accept("enter", self.enter_prototype)
            self.title = OnscreenText(
                text="WAREHOUSE\nNUMBERS FPS",
                pos=(0, 0.22),
                scale=0.105,
                fg=(0.91, 0.95, 1, 1),
                align=TextNode.ACenter,
                mayChange=False,
            )
            self.subtitle = OnscreenText(
                text=f"LAN TEAM DEATHMATCH  |  {settings.display_name}\n\nENTER  START     ESC  QUIT\nF11  WINDOW / FULLSCREEN",
                pos=(0, -0.12),
                scale=0.043,
                fg=(0.45, 0.76, 0.86, 1),
                align=TextNode.ACenter,
                mayChange=True,
            )
            self.started = False
            self.accept("window-event", self.on_window_event)

        def enter_prototype(self) -> None:
            if self.started:
                return
            self.started = True
            self.title.setText("DEVELOPMENT STAGE 1")
            self.subtitle.setText("Panda3D launch and local settings are ready.\nNext: menu flow and the warehouse map.")

        def toggle_fullscreen(self) -> None:
            properties = self.win.getProperties()
            properties.setFullscreen(not properties.getFullscreen())
            self.win.requestProperties(properties)

        def on_window_event(self, window) -> None:
            if window is None:
                return
            properties = window.getProperties()
            if properties.getOpen() and properties.getXSize() > 0 and properties.getYSize() > 0:
                try:
                    save_settings(Settings(
                        display_name=settings.display_name,
                        width=properties.getXSize(),
                        height=properties.getYSize(),
                        fullscreen=properties.getFullscreen(),
                        mouse_sensitivity=settings.mouse_sensitivity,
                    ))
                except OSError:
                    logging.exception("Could not save local settings")

    try:
        app = WarehouseFPSApp()
        app.run()
    except Exception:
        logging.exception("The game stopped because of an unexpected error")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
