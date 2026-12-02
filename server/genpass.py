#!/usr/bin/env python3
"""生成一个管理员口令候选。

和 app.py 分开放，是因为 app.py 现在**没有 KINECHO_ADMIN_PASSWORD 就不让导入**，
所以生成口令这一步不能走 app 模块。

    python server/genpass.py
"""

from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from auth import generate_password  # noqa: E402

if __name__ == "__main__":
    print(generate_password())
