# -*- coding: utf-8 -*-
"""
Excel数据导入数据库工具
将Excel文件数据导入到PostgreSQL数据库，表名与文件名一致
"""

import os
import sys
import pandas as pd
from sqlalchemy import create_engine, MetaData, Table, Column, Integer, String, Float, Boolean, DateTime, Text, \
    BigInteger
from sqlalchemy.types import TypeDecorator
from sqlalchemy.orm import sessionmaker
from dotenv import load_dotenv
from datetime import datetime
import re

# 加载环境变量
load_dotenv('db.env')


class ExcelImporter:
    """Excel数据导入器"""

    def __init__(self):
        """初始化数据库连接"""
        self.db_config = {
            'host': os.getenv('DB_HOST', 'localhost'),
            'port': os.getenv('DB_PORT', '5432'),
            'database': os.getenv('DB_NAME'),
            'user': os.getenv('DB_USER'),
            'password': os.getenv('DB_PASSWORD')
        }

        self.database_url = f"postgresql://{self.db_config['user']}:{self.db_config['password']}@{self.db_config['host']}:{self.db_config['port']}/{self.db_config['database']}"
        self.engine = create_engine(self.database_url, echo=False)
        self.Session = sessionmaker(bind=self.engine)

    def _sanitize_table_name(self, filename):
        """
        将文件名转换为合法的表名

        Args:
            filename: Excel文件名

        Returns:
            str: 清理后的表名
        """
        # 移除文件扩展名
        table_name = os.path.splitext(filename)[0]

        # 转换为小写
        table_name = table_name.lower()

        # 替换空格和特殊字符为下划线
        table_name = re.sub(r'[^\w\u4e00-\u9fff]', '_', table_name)

        # 移除连续的下划线
        table_name = re.sub(r'_+', '_', table_name)

        # 移除首尾的下划线
        table_name = table_name.strip('_')

        # 如果表名为空，使用默认名称
        if not table_name:
            table_name = f"table_{datetime.now().strftime('%Y%m%d%H%M%S')}"

        return table_name

    def _infer_sql_type(self, dtype):
        """
        根据pandas数据类型推断SQL类型

        Args:
            dtype: pandas数据类型

        Returns:
            SQLAlchemy类型
        """
        if pd.api.types.is_integer_dtype(dtype):
            return BigInteger
        elif pd.api.types.is_float_dtype(dtype):
            return Float
        elif pd.api.types.is_bool_dtype(dtype):
            return Boolean
        elif pd.api.types.is_datetime64_any_dtype(dtype):
            return DateTime
        else:
            # 字符串类型根据最大长度选择
            return Text

    def _create_table_from_dataframe(self, df, table_name):
        """
        根据DataFrame创建数据库表

        Args:
            df: pandas DataFrame
            table_name: 表名

        Returns:
            SQLAlchemy Table对象
        """
        metadata = MetaData()

        columns = []
        columns.append(Column('id', Integer, primary_key=True, autoincrement=True, comment='主键ID'))

        for column_name, dtype in df.dtypes.items():
            sql_type = self._infer_sql_type(dtype)

            # 处理列名（替换特殊字符）
            sanitized_name = re.sub(r'[^\w\u4e00-\u9fff]', '_', str(column_name))

            columns.append(Column(
                sanitized_name,
                sql_type,
                nullable=True,
                comment=str(column_name)
            ))

        # 添加时间戳字段
        columns.append(Column('created_at', DateTime, default=datetime.now, comment='创建时间'))
        columns.append(Column('updated_at', DateTime, default=datetime.now, onupdate=datetime.now, comment='更新时间'))

        table = Table(table_name, metadata, *columns, comment=f'从Excel文件导入: {table_name}')

        # 创建表
        metadata.create_all(self.engine)

        return table

    def import_excel(self, excel_path, sheet_name=0, if_exists='fail', batch_size=1000):
        """
        导入Excel文件到数据库

        Args:
            excel_path: Excel文件路径
            sheet_name: 工作表名称或索引，默认为第一个
            if_exists: 表已存在时的处理方式
                - 'fail': 抛出异常（默认）
                - 'replace': 删除原表并创建新表
                - 'append': 追加数据
            batch_size: 批量插入大小

        Returns:
            dict: 导入结果
        """
        try:
            # 检查文件是否存在
            if not os.path.exists(excel_path):
                return {
                    'success': False,
                    'message': f'文件不存在: {excel_path}',
                    'table_name': None,
                    'rows_imported': 0
                }

            # 读取Excel文件
            print(f"正在读取Excel文件: {excel_path}")
            df = pd.read_excel(excel_path, sheet_name=sheet_name)

            # 处理空值
            df = df.where(pd.notnull(df), None)

            # 获取表名
            filename = os.path.basename(excel_path)
            table_name = self._get_table_name(filename, if_exists)

            print(f"表名: {table_name}")
            print(f"数据行数: {len(df)}")
            print(f"列数: {len(df.columns)}")

            # 删除旧表（如果需要）
            if if_exists == 'replace':
                self._drop_table_if_exists(table_name)

            # 创建表（如果不存在）
            if not self._table_exists(table_name):
                self._create_table_from_dataframe(df, table_name)

            # 插入数据
            rows_imported = self._insert_data(df, table_name, batch_size)

            return {
                'success': True,
                'message': '导入成功',
                'table_name': table_name,
                'rows_imported': rows_imported,
                'columns': len(df.columns)
            }

        except Exception as e:
            return {
                'success': False,
                'message': f'导入失败: {str(e)}',
                'table_name': None,
                'rows_imported': 0
            }

    def _get_table_name(self, filename, if_exists):
        """获取表名"""
        table_name = self._sanitize_table_name(filename)

        # 如果表已存在且不是追加模式，添加后缀
        if self._table_exists(table_name) and if_exists == 'fail':
            counter = 1
            while self._table_exists(f"{table_name}_{counter}"):
                counter += 1
            table_name = f"{table_name}_{counter}"

        return table_name

    def _table_exists(self, table_name):
        """检查表是否存在"""
        from sqlalchemy import inspect
        inspector = inspect(self.engine)
        return table_name in inspector.get_table_names()

    def _drop_table_if_exists(self, table_name):
        """删除表（如果存在）"""
        if self._table_exists(table_name):
            from sqlalchemy import text
            with self.engine.connect() as conn:
                conn.execute(text(f"DROP TABLE IF EXISTS {table_name} CASCADE"))
                conn.commit()
            print(f"已删除表: {table_name}")

    def _insert_data(self, df, table_name, batch_size):
        """批量插入数据"""
        # 清理列名
        df.columns = [re.sub(r'[^\w\u4e00-\u9fff]', '_', str(col)) for col in df.columns]

        total_inserted = 0
        for i in range(0, len(df), batch_size):
            batch = df.iloc[i:i + batch_size]
            batch.to_sql(
                table_name,
                self.engine,
                if_exists='append',
                index=False,
                method='multi'
            )
            total_inserted += len(batch)
            print(f"已插入 {total_inserted}/{len(df)} 行")

        return total_inserted

    def import_multiple_excel(self, directory, pattern='*.xlsx', sheet_name=0, if_exists='fail'):
        """
        批量导入目录下的Excel文件

        Args:
            directory: 目录路径
            pattern: 文件匹配模式
            sheet_name: 工作表名称或索引
            if_exists: 表已存在时的处理方式

        Returns:
            list: 导入结果列表
        """
        import glob

        excel_files = glob.glob(os.path.join(directory, pattern))
        results = []

        print(f"找到 {len(excel_files)} 个Excel文件")

        for excel_file in excel_files:
            print(f"\n{'=' * 50}")
            print(f"正在处理: {os.path.basename(excel_file)}")
            print(f"{'=' * 50}")

            result = self.import_excel(excel_file, sheet_name, if_exists)
            results.append({
                'file': os.path.basename(excel_file),
                **result
            })

        # 打印汇总
        print(f"\n{'=' * 50}")
        print("导入汇总")
        print(f"{'=' * 50}")
        success_count = sum(1 for r in results if r['success'])
        total_rows = sum(r.get('rows_imported', 0) for r in results)

        print(f"成功: {success_count}/{len(results)}")
        print(f"总行数: {total_rows}")

        return results


def main():
    """交互式入口"""
    importer = ExcelImporter()

    while True:
        print("\n" + "=" * 50)
        print("Excel数据导入数据库工具")
        print("=" * 50)
        print("1. 导入单个Excel文件")
        print("2. 批量导入目录下的所有Excel文件")
        print("0. 退出")
        print("=" * 50)

        choice = input("\n请选择操作 [0-2]: ").strip()

        if choice == '0':
            print("退出程序")
            break

        elif choice == '1':
            # 导入单个文件
            file_path = input("请输入Excel文件路径: ").strip()

            if not os.path.exists(file_path):
                print(f"✗ 文件不存在: {file_path}")
                continue

            # 选择工作表
            sheet_input = input("请输入工作表名称或索引 [默认: 0]: ").strip()
            sheet_name = int(sheet_input) if sheet_input.isdigit() else (sheet_input if sheet_input else 0)

            # 选择导入模式
            print("\n导入模式:")
            print("  1. fail - 表存在时报错（默认）")
            print("  2. replace - 删除原表并创建新表")
            print("  3. append - 追加数据到现有表")
            mode_choice = input("请选择模式 [1-3, 默认: 1]: ").strip()
            mode_map = {'1': 'fail', '2': 'replace', '3': 'append'}
            if_exists = mode_map.get(mode_choice, 'fail')

            # 批量插入大小
            batch_input = input("请输入批量插入大小 [默认: 1000]: ").strip()
            batch_size = int(batch_input) if batch_input.isdigit() else 1000

            # 执行导入
            print(f"\n{'=' * 50}")
            result = importer.import_excel(
                file_path,
                sheet_name=sheet_name,
                if_exists=if_exists,
                batch_size=batch_size
            )

            if result['success']:
                print(f"\n✓ {result['message']}")
                print(f"  表名: {result['table_name']}")
                print(f"  导入行数: {result['rows_imported']}")
            else:
                print(f"\n✗ {result['message']}")

        elif choice == '2':
            # 批量导入目录
            dir_path = input("请输入目录路径: ").strip()

            if not os.path.isdir(dir_path):
                print(f"✗ 目录不存在: {dir_path}")
                continue

            # 选择工作表
            sheet_input = input("请输入工作表名称或索引 [默认: 0]: ").strip()
            sheet_name = int(sheet_input) if sheet_input.isdigit() else (sheet_input if sheet_input else 0)

            # 选择导入模式
            print("\n导入模式:")
            print("  1. fail - 表存在时报错（默认）")
            print("  2. replace - 删除原表并创建新表")
            print("  3. append - 追加数据到现有表")
            mode_choice = input("请选择模式 [1-3, 默认: 1]: ").strip()
            mode_map = {'1': 'fail', '2': 'replace', '3': 'append'}
            if_exists = mode_map.get(mode_choice, 'fail')

            # 执行批量导入
            print(f"\n{'=' * 50}")
            results = importer.import_multiple_excel(
                dir_path,
                sheet_name=sheet_name,
                if_exists=if_exists
            )

            # 打印汇总
            print(f"\n{'=' * 50}")
            print("导入汇总")
            print(f"{'=' * 50}")
            success_count = sum(1 for r in results if r['success'])
            total_rows = sum(r.get('rows_imported', 0) for r in results)
            print(f"成功: {success_count}/{len(results)}")
            print(f"总行数: {total_rows}")

        else:
            print("✗ 无效选择，请重新输入")


if __name__ == '__main__':
    main()
