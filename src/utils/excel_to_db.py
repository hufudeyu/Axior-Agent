"""Excel 文件导入数据库工具。

特性：
- 支持单个 Excel 文件导入，也支持整个目录批量导入
- 表名默认取文件名（去除扩展名后，做安全清洗）
- 自动根据列数据推断 MySQL 类型并建表
- 正确处理合并单元格（纵向填充、横向表头补名）
- 通过终端交互接收用户输入的文件/目录路径

依赖：
    pip install pandas openpyxl pymysql
"""
import os
import re
import sys
import json
from pathlib import Path

import openpyxl
import pandas as pd

# 将项目根目录加入 sys.path，便于直接以脚本方式运行此文件
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from src.tools.db_search import mysql_client, _validate_identifier  # noqa: E402


# 非法字符正则：除 ASCII 字母数字下划线、CJK 统一汉字外的字符都会被替换为下划线
_SAFE_NAME_PATTERN = re.compile(r"[^A-Za-z0-9_\u4e00-\u9fff]")


# ----------------------------------------------------------------------
# 工具函数
# ----------------------------------------------------------------------
def sanitize_table_name(file_path: Path) -> str:
    """从文件路径生成合法的 MySQL 表名。

    规则：
    1. 取文件名（去扩展名）
    2. 将所有非法字符替换为下划线
    3. 若首字符为数字，则前缀补 `t_`

    Args:
        file_path: Excel 文件路径对象

    Returns:
        合法的表名字符串
    """
    stem = file_path.stem
    name = _SAFE_NAME_PATTERN.sub("_", stem)
    if not name:
        raise ValueError(f"文件名 {file_path.name} 无法转为合法表名")
    if name[0].isdigit():
        name = f"t_{name}"
    # 二次校验
    _validate_identifier(name, "由文件名生成的表名")
    return name


def infer_mysql_type(series: pd.Series) -> str:
    """根据 pandas Series 的 dtype 与样本值推断 MySQL 字段类型。

    Args:
        series: DataFrame 的某一列

    Returns:
        MySQL 类型字符串，如 "BIGINT", "DOUBLE", "DATETIME", "TEXT" 等
    """
    dtype = series.dtype

    # 整数类型
    if pd.api.types.is_integer_dtype(dtype):
        # 取非空值的最大最小值，选择合适整型
        non_null = series.dropna()
        if len(non_null) == 0:
            return "BIGINT"
        min_val = non_null.min()
        max_val = non_null.max()
        # 小整数
        if -128 <= min_val and max_val <= 127:
            return "TINYINT"
        if -32768 <= min_val and max_val <= 32767:
            return "SMALLINT"
        if -2147483648 <= min_val and max_val <= 2147483647:
            return "INT"
        return "BIGINT"

    # 浮点类型
    if pd.api.types.is_float_dtype(dtype):
        return "DOUBLE"

    # 布尔
    if pd.api.types.is_bool_dtype(dtype):
        return "TINYINT(1)"

    # 日期时间
    if pd.api.types.is_datetime64_any_dtype(dtype):
        return "DATETIME"

    # object / str：根据最大字符长度选择 VARCHAR 或 TEXT
    if pd.api.types.is_object_dtype(dtype) or pd.api.types.is_string_dtype(dtype):
        non_null = series.dropna().astype(str)
        if len(non_null) == 0:
            return "VARCHAR(255)"
        max_len = non_null.map(len).max()
        if max_len <= 64:
            return f"VARCHAR({max(max_len * 2, 64)})"
        if max_len <= 255:
            return "VARCHAR(255)"
        if max_len <= 65535:
            return "TEXT"
        return "LONGTEXT"

    return "VARCHAR(255)"


def build_columns_definition(df: pd.DataFrame) -> dict:
    """根据 DataFrame 推断所有列的 MySQL 定义。

    Args:
        df: 已读取的 DataFrame

    Returns:
        dict: {列名: MySQL 类型约束字符串}
    """
    definition = {}
    for col in df.columns:
        # 列名清洗：空格/特殊字符替换为下划线
        safe_col = _SAFE_NAME_PATTERN.sub("_", str(col)).strip("_")
        if not safe_col:
            raise ValueError(f"列名 {col!r} 清洗后为空，请修改 Excel 表头")
        if safe_col[0].isdigit():
            safe_col = f"c_{safe_col}"
        _validate_identifier(safe_col, f"由列名 {col!r} 生成的字段名")
        definition[safe_col] = infer_mysql_type(df[col])
    return definition


def normalize_dataframe(df: pd.DataFrame, columns_definition: dict) -> tuple:
    """将 DataFrame 转换为可执行 INSERT 的 (columns, rows) 结构。

    处理：
    - NaN → None（避免 MySQL 报错或写入字符串 "nan"）
    - pandas Timestamp → 字符串
    - 列名同步到清洗后的字段名

    Args:
        df: 原始 DataFrame
        columns_definition: build_columns_definition 的输出

    Returns:
        (columns, rows)
    """
    # 同步列名
    original_cols = list(df.columns)
    renamed = {}
    for orig in original_cols:
        safe = _SAFE_NAME_PATTERN.sub("_", str(orig)).strip("_")
        if safe[0].isdigit():
            safe = f"c_{safe}"
        renamed[orig] = safe
    df_renamed = df.rename(columns=renamed)

    columns = list(columns_definition.keys())
    rows = []
    for _, row in df_renamed.iterrows():
        values = []
        for col in columns:
            val = row[col]
            # NaN / NaT 处理
            if val is None or (isinstance(val, float) and pd.isna(val)) or pd.isna(val):
                values.append(None)
            elif isinstance(val, pd.Timestamp):
                values.append(val.strftime("%Y-%m-%d %H:%M:%S"))
            else:
                values.append(val.item() if hasattr(val, "item") else val)
        rows.append(values)
    return columns, rows


def _collect_merged_ranges(path: Path, sheet_name):
    """用 openpyxl 读取合并单元格的范围及其左上角值。

    Args:
        path: Excel 文件路径
        sheet_name: sheet 名/索引/None

    Returns:
        list[dict]: 每项含 min_row/max_row/min_col/max_col/top_val，
        读取失败时返回空列表。
    """
    try:
        wb = openpyxl.load_workbook(path, data_only=True)
    except Exception:
        return []

    try:
        if isinstance(sheet_name, str):
            ws = wb[sheet_name]
        elif isinstance(sheet_name, int):
            ws = wb.worksheets[sheet_name]
        else:
            ws = wb.worksheets[0]

        merged_info = []
        for mr in ws.merged_cells.ranges:
            try:
                top_val = ws.cell(row=mr.min_row, column=mr.min_col).value
            except Exception:
                top_val = None
            merged_info.append(
                {
                    "min_row": mr.min_row,
                    "max_row": mr.max_row,
                    "min_col": mr.min_col,
                    "max_col": mr.max_col,
                    "top_val": top_val,
                }
            )
        return merged_info
    except Exception:
        return []
    finally:
        try:
            wb.close()
        except Exception:
            pass


def _resolve_merged_cells(path: Path, df: pd.DataFrame, sheet_name) -> pd.DataFrame:
    """根据真实合并单元格范围还原 DataFrame。

    pandas 的 read_excel 只把合并单元格的值放在左上角，其余位置写成 NaN，
    直接落库会导致大段数据缺失。本函数依据 openpyxl 解析出的合并范围，
    精确地把值回填到对应位置，避免对合法空值使用 ffill 造成误填。

    处理两类合并：
    1. 数据区纵向合并（同列多行）：把顶部值复制到范围内所有数据行；
    2. 表头行横向合并（第 1 行多列）：把合并表头的值传播到底层各列，
       多列时追加位置后缀（_2、_3 ...）以保证列名唯一。

    Args:
        path: Excel 文件路径
        df: pd.read_excel 读到的 DataFrame（不会被修改）
        sheet_name: sheet 名/索引/None

    Returns:
        处理后的 DataFrame（入参不变，返回新对象）
    """
    merged_info = _collect_merged_ranges(path, sheet_name)
    if not merged_info:
        return df

    n_cols = len(df.columns)
    n_rows = len(df)

    # 1) 表头横向合并：替换 "Unnamed: X" 列名
    new_columns = list(df.columns)
    header_changed = False
    for mi in merged_info:
        if mi["min_row"] != 1 or mi["max_row"] != 1:
            continue
        if mi["min_col"] == mi["max_col"]:
            continue
        if mi["top_val"] is None:
            continue
        top_str = str(mi["top_val"]).strip()
        for offset, col_idx in enumerate(range(mi["min_col"], mi["max_col"] + 1)):
            if col_idx < 1 or col_idx > n_cols:
                continue
            if offset == 0:
                # 第一列若被 pandas 命名为 "Unnamed: X" 则用真实表头替换
                if str(new_columns[col_idx - 1]).startswith("Unnamed:"):
                    new_columns[col_idx - 1] = top_str
                    header_changed = True
            else:
                # 其余列用 "表头_序号" 命名，保留语义且避免重复
                new_columns[col_idx - 1] = f"{top_str}_{offset + 1}"
                header_changed = True

    if header_changed:
        # 兜底去重，防止与既有列名冲突
        seen = {}
        for i, c in enumerate(new_columns):
            if c in seen:
                seen[c] += 1
                new_columns[i] = f"{c}_{seen[c]}"
            else:
                seen[c] = 1
        df = df.rename(columns=dict(zip(df.columns, new_columns)))

    # 2) 数据区纵向合并：把顶部值回填到合并范围内的每一行
    # Excel 第 1 行为表头，第 2 行对应 df.iloc[0]
    updates = []
    for mi in merged_info:
        if mi["min_col"] != mi["max_col"]:
            continue  # 仅处理单列多行的纵向合并
        excel_col = mi["min_col"]
        if excel_col < 1 or excel_col > n_cols:
            continue
        first_data_row = max(mi["min_row"], 2)
        last_data_row = mi["max_row"]
        if first_data_row >= last_data_row:
            continue
        top_df_idx = first_data_row - 2
        if top_df_idx < 0 or top_df_idx >= n_rows:
            continue
        top_value = df.iat[top_df_idx, excel_col - 1]
        if top_value is None or (isinstance(top_value, float) and pd.isna(top_value)):
            continue
        for excel_row in range(first_data_row + 1, last_data_row + 1):
            df_idx = excel_row - 2
            if 0 <= df_idx < n_rows:
                updates.append((df_idx, excel_col - 1, top_value))

    if updates:
        df = df.copy()
        for row_idx, col_idx, value in updates:
            df.iat[row_idx, col_idx] = value

    return df


# ----------------------------------------------------------------------
# 核心导入逻辑
# ----------------------------------------------------------------------
def import_excel_file(file_path: str, client=mysql_client, sheet_name=None) -> str:
    """将单个 Excel 文件导入数据库。

    流程：
    1. 读取 Excel
    2. 推断字段类型
    3. 自动建表（IF NOT EXISTS）
    4. 批量插入数据

    Args:
        file_path: Excel 文件路径
        client: MySQLClient 实例
        sheet_name: 指定 sheet，None 表示第一个 sheet

    Returns:
        JSON 字符串，包含 table / columns / inserted_rows 等信息
    """
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"文件不存在: {file_path}")
    if path.suffix.lower() not in (".xlsx", ".xls"):
        raise ValueError(f"仅支持 .xlsx / .xls 文件，当前: {path.suffix}")

    table_name = sanitize_table_name(path)
    resolved_sheet = sheet_name or 0
    df = pd.read_excel(path, sheet_name=resolved_sheet)
    if df.empty:
        return json.dumps(
            {"table": table_name, "message": "Excel 无数据，跳过插入"},
            ensure_ascii=False,
        )
    # 处理合并单元格：纵向填充数据、横向补全表头
    df = _resolve_merged_cells(path, df, resolved_sheet)
    if len(df.columns) != len(set(df.columns)):
        raise ValueError(f"Excel {path.name} 存在重复列名，请先去重")

    columns_definition = build_columns_definition(df)
    columns, rows = normalize_dataframe(df, columns_definition)

    # 建表
    create_result = client.create_table(table_name, columns_definition, if_not_exists=True)
    create_payload = json.loads(create_result)
    if "error" in create_payload:
        return json.dumps(
            {"table": table_name, "stage": "create_table", "error": create_payload["error"]},
            ensure_ascii=False,
        )

    # 插入数据
    insert_result = client.insert_data(table_name, columns, rows)
    insert_payload = json.loads(insert_result)
    if "error" in insert_payload:
        return json.dumps(
            {"table": table_name, "stage": "insert_data", "error": insert_payload["error"]},
            ensure_ascii=False,
        )

    return json.dumps(
        {
            "table": table_name,
            "source_file": str(path),
            "columns": columns,
            "column_types": columns_definition,
            "inserted_rows": insert_payload.get("inserted_rows", 0),
            "affected_rows": insert_payload.get("affected_rows", 0),
        },
        ensure_ascii=False,
    )


def import_excel_directory(dir_path: str, client=mysql_client, recursive: bool = False) -> str:
    """批量导入目录下所有 Excel 文件。

    Args:
        dir_path: 目录路径
        client: MySQLClient 实例
        recursive: 是否递归子目录

    Returns:
        JSON 字符串，包含每个文件的处理结果与汇总统计
    """
    directory = Path(dir_path)
    if not directory.exists() or not directory.is_dir():
        raise FileNotFoundError(f"目录不存在或不是目录: {dir_path}")

    pattern = "**/*.xlsx" if recursive else "*.xlsx"
    files = sorted(
        p for p in directory.glob(pattern)
        if p.is_file() and p.suffix.lower() in (".xlsx", ".xls")
    )
    # 同时补充 .xls
    xls_pattern = "**/*.xls" if recursive else "*.xls"
    files.extend(sorted(p for p in directory.glob(xls_pattern) if p.is_file()))

    if not files:
        return json.dumps(
            {"directory": str(directory), "message": "未找到任何 Excel 文件"},
            ensure_ascii=False,
        )

    results = []
    success_count = 0
    fail_count = 0
    for fp in files:
        try:
            r = import_excel_file(str(fp), client=client)
            payload = json.loads(r)
            if "error" in payload:
                fail_count += 1
            else:
                success_count += 1
            results.append({"file": str(fp), "result": payload})
        except Exception as e:
            fail_count += 1
            results.append({"file": str(fp), "error": str(e)})

    return json.dumps(
        {
            "directory": str(directory),
            "total": len(files),
            "success": success_count,
            "failed": fail_count,
            "details": results,
        },
        ensure_ascii=False,
    )


# ----------------------------------------------------------------------
# 终端交互入口
# ----------------------------------------------------------------------
def _prompt_mode() -> str:
    """提示用户选择导入模式。"""
    print("=" * 60)
    print(" Excel 导入数据库工具")
    print("=" * 60)
    print("请选择导入模式：")
    print("  1. 单个文件导入")
    print("  2. 批量导入（整个目录下所有 Excel）")
    print("  3. 批量导入（包含子目录，递归）")
    print("  0. 退出")
    while True:
        choice = input("请输入选项 [0-3]: ").strip()
        if choice in {"0", "1", "2", "3"}:
            return choice
        print("无效选项，请重新输入。")


def _prompt_path(prompt_text: str) -> str:
    """提示用户输入路径，自动去除两端引号（拖拽到终端时常带引号）。"""
    raw = input(prompt_text).strip()
    if not raw:
        return ""
    # 去除 Windows 拖拽常见的首尾双引号
    if (raw.startswith('"') and raw.endswith('"')) or (
        raw.startswith("'") and raw.endswith("'")
    ):
        raw = raw[1:-1]
    return raw


def main():
    """终端交互主入口。"""
    try:
        while True:
            mode = _prompt_mode()
            if mode == "0":
                print("已退出。")
                break
            if mode == "1":
                path = _prompt_path("请输入 Excel 文件路径: ")
                if not path:
                    print("路径为空，已跳过。")
                    continue
                print(f"\n正在导入文件: {path}")
                result = import_excel_file(path)
                print("\n" + result)
            else:
                path = _prompt_path("请输入目录路径: ")
                if not path:
                    print("路径为空，已跳过。")
                    continue
                recursive = mode == "3"
                print(
                    f"\n正在{'递归' if recursive else ''}导入目录: {path}"
                )
                result = import_excel_directory(path, recursive=recursive)
                print("\n" + result)
            print()
    except KeyboardInterrupt:
        print("\n已中断。")
    except Exception as e:
        print(f"\n运行失败: {e}")


if __name__ == "__main__":
    main()
