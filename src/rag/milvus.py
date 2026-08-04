import json
from typing import List, Dict, Any, Optional
from dataclasses import dataclass, field

from tqdm import tqdm
from pymilvus import MilvusClient, DataType

@dataclass
class VectorDBConfig:
    """
    向量数据库配置基类。

    所有具体向量库配置类继承此类。``collection_name`` / ``dim`` / ``metric_type`` /
    ``drop_old`` 是各引擎通用的字段，统一在基类声明；引擎特有字段在子类中补充。

    Attributes:
        collection_name: 集合 / 表名（向量库的核心概念）。
        dim: 向量维度，需与 Embedding 输出维度一致。
        metric_type: 距离度量，默认 ``COSINE``，常用取值 ``COSINE / L2 / EUCLID / DOT / IP``。
        drop_old: 初始化时是否丢弃已存在的集合（演示 / 重建场景使用）。
    """
    collection_name: str
    dim: int = 1024
    metric_type: str = "COSINE"
    drop_old: bool = False

    @property
    def mode(self) -> str:
        """返回配置对应的向量库类型标识（取类名去除 ``Config`` 后缀的小写形式）。"""
        return self.__class__.__name__.replace("Config", "").lower()


# ---------------------------------------------------------------------- #
#  Milvus
# ---------------------------------------------------------------------- #

@dataclass
class MilvusConfig(VectorDBConfig):
    """
    Milvus 配置。

    三种部署形态（通过 ``uri`` 区分）：
      - Milvus Lite    : ``uri="milvus_lite.db"``（默认，单文件，无需部署服务）
      - Milvus Standalone (Docker) : ``uri="http://localhost:19530"``
      - Milvus Distributed (K8s)   : ``uri="https://..."`` + ``token``

    Attributes:
        uri: 连接地址。
        token: 鉴权令牌（服务端部署常用 ``"root:Milvus"``）。
        user / password / db_name: 其它鉴权 / 命名空间参数。
        index_type: 索引类型，默认 ``AUTOINDEX``。
        id_field / vector_field / text_field / metadata_field: 集合字段名自定义。
        id_max_length / text_max_length: VARCHAR 字段长度上限。
    """
    uri: str = "milvus_lite.db"
    token: Optional[str] = None
    user: Optional[str] = None
    password: Optional[str] = None
    db_name: Optional[str] = None
    index_type: str = "AUTOINDEX"
    # 字段名自定义
    id_field: str = "id"
    vector_field: str = "vector"
    text_field: str = "text"
    metadata_field: str = "metadata"
    id_max_length: int = 256
    text_max_length: int = 65535


class MilvusEngine():
    """
    基于 Milvus 的向量数据库引擎实现。

    底层使用 pymilvus 的 MilvusClient 高层 API，兼容三种部署形态：
      - Milvus Lite（本地文件，uri 为 *.db）
      - Milvus Standalone（Docker，uri 为 http://localhost:19530）
      - Milvus Distributed（K8s）

    Schema 设计（与标准化 chunk 结构一一对应）：
      - id        : VARCHAR，主键，存储外部生成的 hash 标识
      - vector    : FLOAT_VECTOR，文本向量
      - text      : VARCHAR，原始文本
      - metadata  : JSON，任意附加元数据（支持过滤）

    所有连接参数通过 :class:`MilvusConfig` 传入，本类不再读取 connection_args。
    """

    def __init__(self, collection_name: str, uri: str = "milvus_lite.db", dimension: int = 1024,
                 metric_type: str = "COSINE", drop_old: bool = False, **kwargs):
        """
        初始化 MilvusEngine。
        将传入的参数构造成 MilvusConfig 对象，并初始化连接。
        """
        # 1. 创建配置对象
        self.config = MilvusConfig(
            collection_name=collection_name,
            uri=uri,
            dim=dimension,
            metric_type=metric_type,
            drop_old=drop_old,
            **kwargs  # 接收其他可能的配置参数
        )

        # 2. 设置集合名称（必须在 _initialize_connection 之前）
        self.collection_name = collection_name

        # 3. 初始化连接和集合
        self._initialize_connection()
    def _initialize_connection(self):
        """
        根据 ``self.config`` (:class:`MilvusConfig`) 建立 Milvus 连接并（按需）创建集合。
        """
        cfg = self.config  # type: MilvusConfig

        # ---------- 1. 建立 MilvusClient 连接 ----------
        client_kwargs: Dict[str, Any] = {"uri": cfg.uri}
        for key in ("token", "user", "password", "db_name"):
            value = getattr(cfg, key)
            if value is not None:
                client_kwargs[key] = value
        self.client = MilvusClient(**client_kwargs)

        # ---------- 2. 解析引擎级配置（直接取自 config，均为带默认值的字段） ----------
        self.dimension = cfg.dim
        self.metric_type = cfg.metric_type
        self.index_type = cfg.index_type
        self.drop_old = cfg.drop_old

        # 字段名（允许使用方自定义，默认与 chunk 结构字段同名）
        self.id_field = cfg.id_field
        self.vector_field = cfg.vector_field
        self.text_field = cfg.text_field
        self.metadata_field = cfg.metadata_field
        self.id_max_length = cfg.id_max_length
        self.text_max_length = cfg.text_max_length

        # ---------- 3. 按需重建 / 创建集合 ----------
        if self.drop_old and self.client.has_collection(self.collection_name):
            self.client.drop_collection(self.collection_name)

        if self.dimension:
            # 已知维度则立即建表；未知则延迟到首次 DB_insert
            self._ensure_collection(self.dimension)

    # ------------------------------------------------------------------ #
    #  集合 / Schema 管理
    # ------------------------------------------------------------------ #
    def _ensure_collection(self, dimension: int) -> bool:
        """
        确保目标集合存在并处于可用（已加载）状态。
        - 已存在：加载集合；
        - 不存在：按固定 Schema 创建并构建向量索引。
        """
        if self.client.has_collection(self.collection_name):
            # 复用已存在集合时显式加载（重复加载在多数部署下可安全忽略）
            try:
                self.client.load_collection(self.collection_name)
            except Exception:
                pass
            self.dimension = dimension
            return True

        # 检测是否为 Milvus Lite（本地文件模式）
        is_milvus_lite = self.config.uri.endswith('.db') or not self.config.uri.startswith(('http://', 'https://'))

        # Milvus Lite 只支持 FLAT 索引
        if is_milvus_lite:
            effective_index_type = "FLAT"
        else:
            effective_index_type = self.index_type

        # 主键 VARCHAR 承载外部 hash id；auto_id=False 表示由调用方提供主键
        schema = MilvusClient.create_schema(auto_id=False, enable_dynamic_field=True)
        schema.add_field(
            field_name=self.id_field,
            datatype=DataType.VARCHAR,
            is_primary=True,
            max_length=self.id_max_length,
        )
        schema.add_field(
            field_name=self.vector_field,
            datatype=DataType.FLOAT_VECTOR,
            dim=dimension,
        )
        schema.add_field(
            field_name=self.text_field,
            datatype=DataType.VARCHAR,
            max_length=self.text_max_length,
        )
        schema.add_field(
            field_name=self.metadata_field,
            datatype=DataType.JSON,
        )

        # 向量索引（与创建一并提交，Milvus 会自动加载集合）
        index_params = self.client.prepare_index_params()
        index_params.add_index(
            field_name=self.vector_field,
            index_type=effective_index_type,
            metric_type=self.metric_type,
        )

        self.client.create_collection(
            collection_name=self.collection_name,
            schema=schema,
            index_params=index_params,
        )
        self.dimension = dimension
        return True

    def _build_filter(self, filter_condition: Optional[Dict[str, Any]]) -> str:
        """
        将 {key: value} 形式的元数据过滤条件翻译为 Milvus 表达式。
        针对 JSON 字段 metadata 生成形如：metadata["key"] == 'value'
        支持 str / bool / int / float / list(in) 类型。
        """
        if not filter_condition:
            return ""

        parts = []
        for key, value in filter_condition.items():
            access = f'{self.metadata_field}["{key}"]'
            if isinstance(value, bool):
                parts.append(f"{access} == {'true' if value else 'false'}")
            elif isinstance(value, str):
                escaped = value.replace("\\", "\\\\").replace("'", "\\'")
                parts.append(f"{access} == '{escaped}'")
            elif isinstance(value, (int, float)):
                parts.append(f"{access} == {value}")
            elif isinstance(value, (list, tuple, set)):
                # Milvus 不支持 JSON 字段使用 'in' 操作符，需要用 or 连接
                or_parts = []
                for item in value:
                    if isinstance(item, str):
                        escaped = item.replace("\\", "\\\\").replace("'", "\\'")
                        or_parts.append(f"{access} == '{escaped}'")
                    else:
                        or_parts.append(f"{access} == {item}")
                # 用 or 连接所有条件
                if or_parts:
                    parts.append(f"({' or '.join(or_parts)})")
            else:
                escaped = str(value).replace("\\", "\\\\").replace("'", "\\'")
                parts.append(f"{access} == '{escaped}'")

        return " and ".join(parts)

    # ------------------------------------------------------------------ #
    #  基类抽象方法实现
    # ------------------------------------------------------------------ #
    def DB_insert(self, chunks: List[Dict[str, Any]], **kwargs) -> bool:
        """
        批量插入 / 更新数据（带进度条）。
        chunks 每个元素需包含: id(str), vector(List[float]), text(str), metadata(Dict, 可选)
        默认采用 upsert 语义。

        新增支持:
            - batch_size: 每批插入的数据量，默认100条。
            - tqdm进度条: 自动显示插入进度。
        """
        if not chunks:
            return True

        # 尚未建表时，按首个向量长度推断维度并创建集合
        if not self.client.has_collection(self.collection_name):
            first_vector = chunks[0].get("vector")
            if not first_vector:
                raise ValueError("chunk 缺少 'vector' 字段，无法推断维度以创建集合")
            self._ensure_collection(len(first_vector))

        # 获取批量大小，默认100条
        batch_size = kwargs.get('batch_size', 100)
        if batch_size <= 0:
            batch_size = 100  # 防御性编程，防止非法值

        # 获取操作模式（insert 或 upsert）
        mode = kwargs.get("mode", "upsert")

        # 计算总批次数
        total_chunks = len(chunks)
        num_batches = (total_chunks + batch_size - 1) // batch_size  # 向上取整

        # 定义进度条描述
        desc_str = f"Inserting into {self.collection_name}"

        # --- 开始分批处理 ---
        # 使用 tqdm 包裹 range 对象来显示进度
        for i in tqdm(range(num_batches), desc=desc_str, unit="batch"):
            start_idx = i * batch_size
            end_idx = min(start_idx + batch_size, total_chunks)
            current_batch = chunks[start_idx:end_idx]

            # 构建当前批次的数据
            data = []
            for chunk in current_batch:
                # 简单校验
                if "id" not in chunk or "vector" not in chunk or "text" not in chunk:
                    # 为了避免进度条中断，这里可以选择记录错误日志并跳过，或者直接抛出
                    raise ValueError("每个 chunk 必须包含 'id', 'vector' 和 'text' 字段")

                entity = {
                    self.id_field: str(chunk["id"]),
                    self.vector_field: chunk["vector"],
                    self.text_field: chunk["text"],
                    self.metadata_field: chunk.get("metadata", {}),
                }
                data.append(entity)

            # 执行插入或更新
            try:
                if mode == "insert":
                    self.client.insert(collection_name=self.collection_name, data=data)
                else:
                    self.client.upsert(collection_name=self.collection_name, data=data)
            except Exception as e:
                # 打印错误信息，但进度条会继续
                print(f"\n[Error] 批次 {i + 1} 插入失败: {e}")
                # 根据需求，这里可以选择 return False 中止，或者 continue 忽略
                return False

        return True

    def DB_search(self, query_vector: List[float], top_k: int = 5,
                  filter_condition: Optional[Dict[str, Any]] = None, **kwargs) -> List[Dict[str, Any]]:
        """
        基于向量的相似度检索。
        :return: [{"id", "text", "metadata", "score"}]
                 score 为 Milvus 返回的距离 / 相似度（COSINE 下越大越相似）
        """
        if not self.client.has_collection(self.collection_name):
            return []

        filter_expr = self._build_filter(filter_condition)
        search_params = {"metric_type": self.metric_type}

        res = self.client.search(
            collection_name=self.collection_name,
            data=[query_vector],
            anns_field=self.vector_field,
            limit=top_k,
            filter=filter_expr,
            output_fields=[self.text_field, self.metadata_field],
            search_params=search_params,
        )

        results = []
        # res[0] 对应第一个查询向量的命中列表
        for hit in res[0]:
            entity = hit.get("entity", {}) or {}
            meta = entity.get(self.metadata_field, {}) or {}
            # 某些客户端版本会把 JSON 字段返回为字符串
            if isinstance(meta, str):
                try:
                    meta = json.loads(meta)
                except Exception:
                    meta = {"raw": meta}
            results.append({
                "id": str(hit.get("id")),
                "text": entity.get(self.text_field, ""),
                "metadata": meta,
                "score": hit.get("distance"),
            })
        return results

    def DB_delete(self, ids: Optional[List[str]] = None,
                  filter_condition: Optional[Dict[str, Any]] = None, **kwargs) -> bool:
        """
        删除数据：支持按主键 id 列表与按元数据过滤条件（二者可组合使用）。
        """
        if not self.client.has_collection(self.collection_name):
            return True

        if ids:
            self.client.delete(
                collection_name=self.collection_name,
                ids=[str(i) for i in ids],
            )

        if filter_condition:
            filter_expr = self._build_filter(filter_condition)
            if filter_expr:
                self.client.delete(
                    collection_name=self.collection_name,
                    filter=filter_expr,
                )
        return True

    # ------------------------------------------------------------------ #
    #  SOTA 扩展接口
    # ------------------------------------------------------------------ #
    def get_collection_stats(self) -> Dict[str, Any]:
        """获取集合状态：是否存在、文档数量、维度、度量类型、字段列表。"""
        if not self.client.has_collection(self.collection_name):
            return {"exists": False, "collection_name": self.collection_name}

        desc = self.client.describe_collection(self.collection_name)
        stats = self.client.get_collection_stats(self.collection_name)
        return {
            "exists": True,
            "collection_name": self.collection_name,
            "num_entities": stats.get("row_count"),
            "dimension": self.dimension,
            "metric_type": self.metric_type,
            "index_type": self.index_type,
            "fields": [f.get("name") for f in desc.get("fields", [])],
        }


if __name__ == "__main__":
    # ---------- Milvus Lite 本地模式示例 ----------
    dim = 1024

    print("初始化 Milvus Lite 本地数据库...")
    engine = MilvusEngine(
        collection_name="demo_collection",
        uri="milvus_demo.db",        # 本地 Lite 文件
        dimension=dim,
        metric_type="COSINE",
        drop_old=True,               # 演示用：每次运行重建集合
    )
    print("[OK] 集合创建成功")

    chunks = [
        {
            "id": "hash_id_001",
            "vector": [float(i % 7) for i in range(dim)],
            "text": "Python 是一种广泛使用的高级编程语言。",
            "metadata": {"source": "python_docs.pdf", "author": "张三"},
        },
        {
            "id": "hash_id_002",
            "vector": [float(i % 5) for i in range(dim)],
            "text": "Milvus 是一款开源向量数据库。",
            "metadata": {"source": "milvus_docs.pdf", "author": "李四"},
        },
    ]

    # engine.DB_insert(chunks)
    print("集合状态:", engine.get_collection_stats())

    results = engine.DB_search(query_vector=chunks[0]["vector"], top_k=2)
    print("检索结果:")
    for r in results:
        print(f"  - id={r['id']} | score={r['score']:.4f}")
        print(f"    text={r['text']}")
        print(f"    metadata={r['metadata']}")

    # # 元数据过滤示例
    # filtered = engine.DB_search(
    #     query_vector=chunks[0]["vector"],
    #     top_k=2,
    #     filter_condition={"author": "李四"},
    # )
    # print("按 author=李四 过滤后命中数:", len(filtered))
    #
    # # 删除示例
    # engine.DB_delete(ids=["hash_id_001"])
    # print("删除后文档数:", engine.get_collection_stats().get("num_entities"))
