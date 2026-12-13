import json
import tempfile
import uuid
from pathlib import Path

from openpyxl import Workbook

from ..core.config import Problem


def safe(value):
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    if isinstance(value, str):
        if value.lstrip().startswith(("=", "+", "-", "@")):
            value = "'" + value
        if len(value) > 32767:
            raise Problem("单元格超出 Excel 字符上限", "over_limit")
    return value


def export(root, rows, mock):
    if not rows:
        raise Problem("结果为空，不导出", "empty")
    cols = list(dict.fromkeys(k for r in rows for k in r))
    if len(rows) > 1048575 or len(cols) > 16384:
        raise Problem("超过 Excel 单表上限", "over_limit")
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("模拟数据" if mock else "数据导出")
    ws.append([safe(c) for c in cols])
    for r in rows:
        ws.append([safe(r.get(c)) for c in cols])
    path = root / (("mock_" if mock else "") + uuid.uuid4().hex + ".xlsx")
    with tempfile.NamedTemporaryFile(dir=root, delete=False) as f:
        tmp = Path(f.name)
    try:
        wb.save(tmp)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return path
