"""Build app_icon.ico from your own Noita install (Haavoittajamestari, data/ui_gfx/animal_icons/wizard_hearty.png).

The icon is generated locally instead of being stored in the repository, because it is game art.
Usage:  python make_icon.py  [path to Noita install]
"""
import os
import sys

from PIL import Image

from noita_assets import Wak, find_noita_install


def main():
    install = find_noita_install(sys.argv[1] if len(sys.argv) > 1 else None)
    if not install:
        sys.exit("Noita install not found. Pass its folder as an argument.")
    with Wak(os.path.join(install, "data", "data.wak")) as wak:
        ic = wak.image("data/ui_gfx/animal_icons/wizard_hearty.png")
    ic = ic.crop(ic.getbbox())
    side = max(ic.size) + 2
    sq = Image.new("RGBA", (side, side))
    sq.alpha_composite(ic, ((side - ic.width) // 2, (side - ic.height) // 2))
    sq.resize((256, 256), Image.NEAREST).save(
        "app_icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("wrote app_icon.ico")


if __name__ == "__main__":
    main()
