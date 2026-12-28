# -*- coding: utf-8 -*-
"""plsstandby : 起動済みの Maya を裏で 1 つ待たせ、呼ばれたら前に出す部品（標準ライブラリだけ）。

使う側（MFM など、Maya の外のアプリ）は Host だけを使う。フォルダごと写して使う。使い方は README.md。
"""
from .host import Host, request_hold, release_hold, default_base

__version__ = "0.1.8"
__all__ = ["Host", "request_hold", "release_hold", "default_base", "__version__"]
