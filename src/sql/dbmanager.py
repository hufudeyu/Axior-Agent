# -*- coding: utf-8 -*-
"""
数据库管理器 - 使用SQLAlchemy提供基础的增删改查接口
"""

import os
from sqlalchemy import create_engine, Column, Integer, String, Float, Boolean, DateTime, Text
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, scoped_session
from datetime import datetime
from dotenv import load_dotenv

# 加载环境变量
load_dotenv('db.env')

# 数据库配置
DB_CONFIG = {
    'host': os.getenv('DB_HOST', 'localhost'),
    'port': os.getenv('DB_PORT', '3306'),
    'database': os.getenv('DB_NAME'),
    'user': os.getenv('DB_USER'),
    'password': os.getenv('DB_PASSWORD')
}

# 创建数据库连接URL
DATABASE_URL = f"postgresql://{DB_CONFIG['user']}:{DB_CONFIG['password']}@{DB_CONFIG['host']}:{DB_CONFIG['port']}/{DB_CONFIG['database']}"

# 创建引擎
engine = create_engine(DATABASE_URL, echo=False)

# 创建会话工厂
SessionLocal = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))

# 声明基类
Base = declarative_base()


class DBManager:
    """数据库管理器类 - 提供通用的增删改查接口"""

    def __init__(self):
        self.session = SessionLocal()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def close(self):
        """关闭会话"""
        self.session.close()

    def create(self, model, **kwargs):
        """
        创建记录

        Args:
            model: SQLAlchemy模型类
            **kwargs: 模型字段值

        Returns:
            创建的模型实例
        """
        instance = model(**kwargs)
        self.session.add(instance)
        self.session.commit()
        self.session.refresh(instance)
        return instance

    def get_by_id(self, model, record_id):
        """
        根据ID获取记录

        Args:
            model: SQLAlchemy模型类
            record_id: 记录ID

        Returns:
            模型实例或None
        """
        return self.session.query(model).filter(model.id == record_id).first()

    def get_all(self, model, limit=None, offset=None, **filters):
        """
        获取所有记录

        Args:
            model: SQLAlchemy模型类
            limit: 限制返回数量
            offset: 偏移量
            **filters: 过滤条件

        Returns:
            模型实例列表
        """
        query = self.session.query(model)

        # 应用过滤条件
        for key, value in filters.items():
            if hasattr(model, key):
                query = query.filter(getattr(model, key) == value)

        # 应用分页
        if offset:
            query = query.offset(offset)
        if limit:
            query = query.limit(limit)

        return query.all()

    def update(self, model, record_id, **kwargs):
        """
        更新记录

        Args:
            model: SQLAlchemy模型类
            record_id: 记录ID
            **kwargs: 要更新的字段值

        Returns:
            更新后的模型实例或None
        """
        instance = self.get_by_id(model, record_id)
        if instance:
            for key, value in kwargs.items():
                if hasattr(instance, key):
                    setattr(instance, key, value)
            self.session.commit()
            self.session.refresh(instance)
        return instance

    def delete(self, model, record_id):
        """
        删除记录

        Args:
            model: SQLAlchemy模型类
            record_id: 记录ID

        Returns:
            bool: 是否删除成功
        """
        instance = self.get_by_id(model, record_id)
        if instance:
            self.session.delete(instance)
            self.session.commit()
            return True
        return False

    def count(self, model, **filters):
        """
        统计记录数量

        Args:
            model: SQLAlchemy模型类
            **filters: 过滤条件

        Returns:
            int: 记录数量
        """
        query = self.session.query(model)
        for key, value in filters.items():
            if hasattr(model, key):
                query = query.filter(getattr(model, key) == value)
        return query.count()

    def execute_sql(self, sql, params=None):
        """
        执行原生SQL

        Args:
            sql: SQL语句
            params: 参数

        Returns:
            查询结果
        """
        from sqlalchemy import text
        result = self.session.execute(text(sql), params or {})
        self.session.commit()
        return result.fetchall()

    def create_tables(self):
        """创建所有表"""
        Base.metadata.create_all(bind=engine)

    def drop_tables(self):
        """删除所有表"""
        Base.metadata.drop_all(bind=engine)


# 示例模型
class BaseModel(Base):
    """基础模型类"""
    __abstract__ = True

    id = Column(Integer, primary_key=True, autoincrement=True, comment='主键ID')
    created_at = Column(DateTime, default=datetime.now, comment='创建时间')
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, comment='更新时间')


# 示例：向量表模型（可根据需要修改）
class VectorTable(BaseModel):
    """向量表示例模型"""
    __tablename__ = 'vectors'

    text = Column(Text, nullable=False, comment='文本内容')
    vector_id = Column(String(100), unique=True, nullable=False, comment='向量ID')
    embedding = Column(Text, comment='向量嵌入（JSON字符串）')
    meta_info = Column(Text, comment='元数据（JSON字符串）')


if __name__ == '__main__':
    # 测试数据库连接
    try:
        with DBManager() as db:
            db.create_tables()
            print(f"数据库连接成功: {DATABASE_URL}")
            print(f"表结构已创建")
    except Exception as e:
        print(f"数据库连接失败: {e}")
