# -*- coding: utf-8 -*-
"""
API服务 - 将数据库操作封装为HTTP接口
"""

import os
import json
from flask import Flask, request, jsonify
from flask_cors import CORS
from dotenv import load_dotenv
from dbmanager import DBManager, VectorTable

# 加载环境变量
load_dotenv('db.env')

# 创建Flask应用
app = Flask(__name__)
CORS(app)  # 允许跨域请求

# API配置
API_HOST = os.getenv('API_HOST', '0.0.0.0')
API_PORT = int(os.getenv('API_PORT', 5000))


# ==================== 通用响应格式 ====================

def success_response(data=None, message="操作成功"):
    """成功响应"""
    return jsonify({
        'success': True,
        'message': message,
        'data': data
    })


def error_response(message="操作失败", code=400):
    """错误响应"""
    return jsonify({
        'success': False,
        'message': message,
        'data': None
    }), code


# ==================== 健康检查 ====================

@app.route('/', methods=['GET'])
def index():
    """API首页"""
    return success_response({
        'service': '数据库管理API',
        'version': '1.0.0',
        'endpoints': {
            'POST   /api/create': '创建记录',
            'GET    /api/get/<id>': '获取单条记录',
            'GET    /api/list': '获取记录列表',
            'PUT    /api/update/<id>': '更新记录',
            'DELETE /api/delete/<id>': '删除记录',
            'GET    /api/count': '统计记录数量',
            'POST   /api/sql': '执行原生SQL',
            'GET    /health': '健康检查'
        }
    })


@app.route('/health', methods=['GET'])
def health():
    """健康检查"""
    try:
        with DBManager() as db:
            db.session.execute("SELECT 1")
        return success_response({'status': 'healthy'}, '数据库连接正常')
    except Exception as e:
        return error_response(f'数据库连接失败: {str(e)}', 503)


# ==================== CRUD接口 ====================

@app.route('/api/create', methods=['POST'])
def create_record():
    """
    创建记录

    请求体:
    {
        "text": "文本内容",
        "vector_id": "向量ID",
        "embedding": "[1.0, 2.0, ...]",
        "metadata": "{\"key\": \"value\"}"
    }
    """
    try:
        data = request.get_json()

        with DBManager() as db:
            record = db.create(VectorTable, **data)
            return success_response({
                'id': record.id,
                'created_at': record.created_at.isoformat()
            }, '记录创建成功')
    except Exception as e:
        return error_response(f'创建失败: {str(e)}', 500)


@app.route('/api/get/<int:record_id>', methods=['GET'])
def get_record(record_id):
    """获取单条记录"""
    try:
        with DBManager() as db:
            record = db.get_by_id(VectorTable, record_id)
            if not record:
                return error_response('记录不存在', 404)

            return success_response({
                'id': record.id,
                'text': record.text,
                'vector_id': record.vector_id,
                'embedding': record.embedding,
                'metadata': record.meta_info,
                'created_at': record.created_at.isoformat(),
                'updated_at': record.updated_at.isoformat()
            })
    except Exception as e:
        return error_response(f'查询失败: {str(e)}', 500)


@app.route('/api/list', methods=['GET'])
def list_records():
    """
    获取记录列表

    查询参数:
    - limit: 限制返回数量 (默认100)
    - offset: 偏移量 (默认0)
    - vector_id: 过滤条件（可选）
    """
    try:
        limit = request.args.get('limit', 100, type=int)
        offset = request.args.get('offset', 0, type=int)

        # 构建过滤条件
        filters = {}
        if request.args.get('vector_id'):
            filters['vector_id'] = request.args.get('vector_id')

        with DBManager() as db:
            records = db.get_all(VectorTable, limit=limit, offset=offset, **filters)

            result = []
            for record in records:
                result.append({
                    'id': record.id,
                    'text': record.text,
                    'vector_id': record.vector_id,
                    'embedding': record.embedding,
                    'metadata': record.meta_info,
                    'created_at': record.created_at.isoformat(),
                    'updated_at': record.updated_at.isoformat()
                })

            return success_response({
                'records': result,
                'count': len(result),
                'limit': limit,
                'offset': offset
            })
    except Exception as e:
        return error_response(f'查询失败: {str(e)}', 500)


@app.route('/api/update/<int:record_id>', methods=['PUT'])
def update_record(record_id):
    """
    更新记录

    请求体:
    {
        "text": "更新的文本内容",
        "embedding": "[1.0, 2.0, ...]",
        "metadata": "{\"key\": \"value\"}"
    }
    """
    try:
        data = request.get_json()

        with DBManager() as db:
            record = db.update(VectorTable, record_id, **data)
            if not record:
                return error_response('记录不存在', 404)

            return success_response({
                'id': record.id,
                'updated_at': record.updated_at.isoformat()
            }, '记录更新成功')
    except Exception as e:
        return error_response(f'更新失败: {str(e)}', 500)


@app.route('/api/delete/<int:record_id>', methods=['DELETE'])
def delete_record(record_id):
    """删除记录"""
    try:
        with DBManager() as db:
            success = db.delete(VectorTable, record_id)
            if not success:
                return error_response('记录不存在', 404)

            return success_response({'id': record_id}, '记录删除成功')
    except Exception as e:
        return error_response(f'删除失败: {str(e)}', 500)


@app.route('/api/count', methods=['GET'])
def count_records():
    """
    统计记录数量

    查询参数:
    - vector_id: 过滤条件（可选）
    """
    try:
        filters = {}
        if request.args.get('vector_id'):
            filters['vector_id'] = request.args.get('vector_id')

        with DBManager() as db:
            count = db.count(VectorTable, **filters)
            return success_response({'count': count})
    except Exception as e:
        return error_response(f'统计失败: {str(e)}', 500)


@app.route('/api/sql', methods=['POST'])
def execute_sql():
    """
    执行原生SQL

    请求体:
    {
        "sql": "SELECT * FROM vectors WHERE id > :min_id",
        "params": {"min_id": 10}
    }
    """
    try:
        data = request.get_json()
        sql = data.get('sql')
        params = data.get('params')

        if not sql:
            return error_response('缺少SQL语句', 400)

        # 处理参数格式
        if params == [] or params == '' or params is None:
            params = None
        elif isinstance(params, list) and len(params) == 0:
            params = None
        elif not isinstance(params, dict):
            params = None

        with DBManager() as db:
            result = db.execute_sql(sql, params)
            # 将结果转换为字典列表
            rows = []
            if result:
                for row in result:
                    # SQLAlchemy 2.0 使用 _mapping 或 _asdict()
                    if hasattr(row, '_mapping'):
                        rows.append(dict(row._mapping))
                    elif hasattr(row, '_asdict'):
                        rows.append(row._asdict())
                    else:
                        # 备用方案：手动构建字典
                        rows.append({col: str(row[col]) for col in row._fields})
            return success_response({
                'rows': rows,
                'count': len(rows)
            })
    except Exception as e:
        import traceback
        traceback.print_exc()
        return error_response(f'执行失败: {str(e)}', 500)


# ==================== 启动服务 ====================

if __name__ == '__main__':
    print("=" * 50)
    print("数据库管理API服务")
    print("=" * 50)
    print(f"服务地址: http://{API_HOST}:{API_PORT}")
    print(f"数据库配置: {os.getenv('DB_NAME')}@{os.getenv('DB_HOST')}:{os.getenv('DB_PORT')}")
    print("=" * 50)

    # 创建表（如果不存在）
    try:
        with DBManager() as db:
            db.create_tables()
        print("✓ 数据库表初始化成功")
    except Exception as e:
        print(f"✗ 数据库表初始化失败: {e}")

    print("\n启动API服务...")
    app.run(host=API_HOST, port=API_PORT, debug=True)
