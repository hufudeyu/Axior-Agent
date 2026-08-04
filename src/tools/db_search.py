import re
import json
import pymysql
from config import config


# 标识符（表名/字段名）安全校验：
# 允许 ASCII 字母、数字、下划线，以及 CJK 统一汉字（utf8mb4 + 反引号包裹即可安全使用）。
# 首字符必须是字母、下划线或汉字（不能以数字开头）。
_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z_\u4e00-\u9fff][A-Za-z0-9_\u4e00-\u9fff]*$")


def _validate_identifier(name: str, field_label: str = "标识符") -> str:
    """校验 SQL 标识符（表名 / 字段名），防止 SQL 注入。

    Args:
        name: 待校验的标识符
        field_label: 字段中文名，用于错误提示

    Returns:
        校验通过的标识符原值

    Raises:
        ValueError: 当标识符非法时抛出
    """
    if not isinstance(name, str) or not name:
        raise ValueError(f"{field_label}不能为空")
    if not _IDENTIFIER_PATTERN.match(name):
        raise ValueError(
            f"{field_label}非法: {name!r}，仅允许字母、数字、下划线、中文，"
            "且首字符必须为字母、下划线或汉字"
        )
    return name


class MySQLClient:
    def __init__(self):
        self.host = config.DB_HOST
        self.port = config.DB_PORT
        self.user = config.DB_USER
        self.password = config.DB_PASSWORD
        self.database = config.DB_NAME

    def _get_connection(self):
        return pymysql.connect(
            host=self.host,
            port=self.port,
            user=self.user,
            password=self.password,
            database=self.database,
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
        )

    # ------------------------------------------------------------------
    # 查询相关
    # ------------------------------------------------------------------
    def query(self, sql: str, params=None):
        try:
            conn = self._get_connection()
            cursor = conn.cursor()
            cursor.execute(sql, params or ())
            results = cursor.fetchall()
            conn.close()
            return json.dumps(results, ensure_ascii=False, default=str)
        except Exception as e:
            return json.dumps({"error": str(e)}, ensure_ascii=False)

    def get_tables(self):
        try:
            conn = self._get_connection()
            cursor = conn.cursor()
            cursor.execute("SHOW TABLES")
            results = cursor.fetchall()
            conn.close()
            # tables = [list(r.values())[0] for r in results]
            return results
        except Exception as e:
            print(f"获取表列表失败: {e}")
            return []

    def get_table_structure(self, table_name: str):
        try:
            conn = self._get_connection()
            cursor = conn.cursor()
            _validate_identifier(table_name, "表名")
            cursor.execute(f"DESCRIBE `{table_name}`")
            results = cursor.fetchall()
            conn.close()
            return json.dumps(results, ensure_ascii=False, default=str)
        except Exception as e:
            return json.dumps({"error": str(e)}, ensure_ascii=False)

    # ------------------------------------------------------------------
    # 插入相关
    # ------------------------------------------------------------------
    def insert_data(self, table_name: str, columns: list, rows: list):
        """向指定表批量插入数据。

        Args:
            table_name: 目标表名
            columns: 字段名列表，如 ["id", "name", "region"]
            rows: 二维数据列表，每项对应一行，顺序与 columns 一致；
                  如 [[]] 会被视为空数据。

        Returns:
            JSON 字符串，包含 affected_rows 与 inserted_rows 信息，或 error。
        """
        try:
            _validate_identifier(table_name, "表名")
            if not isinstance(columns, list) or len(columns) == 0:
                raise ValueError("columns 必须是非空字符串列表")
            for col in columns:
                _validate_identifier(col, "字段名")

            if not isinstance(rows, list):
                raise ValueError("rows 必须是列表")

            # 过滤空行并校验每行长度与 columns 对齐
            normalized_rows = [r for r in rows if r is not None and len(r) > 0]
            for idx, row in enumerate(normalized_rows):
                if not isinstance(row, list):
                    raise ValueError(f"第 {idx + 1} 行不是列表")
                if len(row) != len(columns):
                    raise ValueError(
                        f"第 {idx + 1} 行字段数({len(row)})与 columns({len(columns)})不匹配"
                    )

            if not normalized_rows:
                return json.dumps(
                    {"affected_rows": 0, "inserted_rows": 0, "message": "无数据需要插入"},
                    ensure_ascii=False,
                )

            quoted_cols = ", ".join(f"`{c}`" for c in columns)
            placeholders = ", ".join(["%s"] * len(columns))
            sql = f"INSERT INTO `{table_name}` ({quoted_cols}) VALUES ({placeholders})"

            conn = self._get_connection()
            try:
                cursor = conn.cursor()
                cursor.executemany(sql, normalized_rows)
                conn.commit()
                affected = cursor.rowcount
                return json.dumps(
                    {
                        "affected_rows": affected,
                        "inserted_rows": len(normalized_rows),
                        "table": table_name,
                    },
                    ensure_ascii=False,
                )
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
        except Exception as e:
            return json.dumps({"error": str(e)}, ensure_ascii=False)

    def create_table(self, table_name: str, columns_definition: dict, if_not_exists: bool = True):
        """创建一张新表。

        Args:
            table_name: 表名
            columns_definition: 字段定义字典，形如
                {"id": "INT AUTO_INCREMENT PRIMARY KEY", "name": "VARCHAR(100) NOT NULL"}
                键为字段名（会被校验），值为该字段的类型与约束（原样拼接）。
            if_not_exists: 是否加上 IF NOT EXISTS，避免已存在时报错。

        Returns:
            JSON 字符串，包含创建结果或 error。
        """
        try:
            _validate_identifier(table_name, "表名")
            if not isinstance(columns_definition, dict) or not columns_definition:
                raise ValueError("columns_definition 必须是非空字典")

            col_parts = []
            for col_name, col_type in columns_definition.items():
                _validate_identifier(col_name, "字段名")
                if not isinstance(col_type, str) or not col_type.strip():
                    raise ValueError(f"字段 {col_name} 的类型定义为空")
                col_parts.append(f"`{col_name}` {col_type.strip()}")

            exists_clause = "IF NOT EXISTS " if if_not_exists else ""
            sql = (
                f"CREATE TABLE {exists_clause}`{table_name}` ("
                + ", ".join(col_parts)
                + ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
            )

            conn = self._get_connection()
            try:
                cursor = conn.cursor()
                cursor.execute(sql)
                conn.commit()
                return json.dumps(
                    {
                        "success": True,
                        "table": table_name,
                        "columns": list(columns_definition.keys()),
                        "sql": sql,
                    },
                    ensure_ascii=False,
                )
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
        except Exception as e:
            return json.dumps({"error": str(e)}, ensure_ascii=False)


mysql_client = MySQLClient()


# ----------------------------------------------------------------------
# 模块级工具函数（供 agent / 业务层调用）
# ----------------------------------------------------------------------
def query_database(sql: str) -> str:
    """查询安全资源数据库。可查询防汛物资、安置点、消防设备等数据。
    生成的SQL需使用LIMIT限制返回行数，防止信息过载。

    Args:
        sql: SQL查询语句，如 "SELECT * FROM flood_materials WHERE region='XX区域' LIMIT 10"

    Returns:
        查询结果的JSON格式字符串
    """
    return mysql_client.query(sql)


def get_database_tables() -> str:
    """获取数据库中所有可用的表名列表，用于了解数据库结构。

    Returns:
        所有表名的列表
    """


    print(f"调用get_database_tables ")
    tables = mysql_client.get_tables()
    print(f"结果: {tables}")
    if not tables:
        return "无法获取数据库表列表，请检查数据库连接。"
    return json.dumps(tables, ensure_ascii=False)


def get_table_structure(table_name: str) -> str:
    """查询特定表的结构信息，包括字段名、类型、是否可空等，用于生成正确的SQL查询语句。

    Args:
        table_name: 表名，如"flood_materials"、"shelters"等

    Returns:
        表结构信息的JSON格式字符串
    """
    return mysql_client.get_table_structure(table_name)


def insert_database_data(table_name: str, columns: list, rows: list) -> str:
    """向数据库表中批量插入数据。

    Args:
        table_name: 目标表名，如 "flood_materials"
        columns: 字段名列表，如 ["region", "material_name", "quantity"]
        rows: 二维数据列表，每项为一行数据，顺序需与 columns 对齐。
              示例: [["城东区", "沙袋", 1000], ["城北区", "抽水泵", 20]]

    Returns:
        插入结果的JSON格式字符串，包含 affected_rows / inserted_rows 或 error
    """
    return mysql_client.insert_data(table_name, columns, rows)


def create_database_table(table_name: str, columns_definition: dict) -> str:
    """在数据库中创建一张新表。

    Args:
        table_name: 表名（仅允许字母、数字、下划线）
        columns_definition: 字段定义字典。
            键为字段名，值为 MySQL 类型与约束字符串。
            示例: {
                "id": "INT AUTO_INCREMENT PRIMARY KEY",
                "name": "VARCHAR(100) NOT NULL",
                "quantity": "INT DEFAULT 0"
            }

    Returns:
        创建结果的JSON格式字符串
    """
    return mysql_client.create_table(table_name, columns_definition)

if __name__=="__main__":
    print(get_database_tables())