from openai import OpenAI
import pandas as pd
import os

from tqdm import tqdm_notebook, tqdm

from src.rag.milvus import MilvusEngine
import hashlib

class RAG:
    def __init__(self, base_url, api_key, model, collection_name="demo_collection"):
        # 初始化定义一个空的向量数据库
        self.client = OpenAI(base_url=base_url, api_key=api_key)
        self.model = model
        self.dbengine = MilvusEngine(
            collection_name=collection_name,
            uri=r"D:\File\Desktop\项目\agent\src\rag\milvus_demo.db",  # 本地 Lite 文件
            dimension=1024,
            metric_type="COSINE",
            drop_old=False,  # 演示用：每次运行重建集合
        )

    def process_excel(self, path):
        """
        解析 Excel 文件，将其转换为文本数据列表。
        格式: [{"text": "...", "metadata": {...}}, ...]
        新增功能：为每条数据生成基于文件名和行索引的唯一ID。
        """
        if not os.path.exists(path):
            raise FileNotFoundError(f"文件未找到: {path}")

        # 读取 Excel 文件
        try:
            df = pd.read_excel(path)
        except Exception as e:
            raise ValueError(f"读取 Excel 文件失败: {e}")

        data = []
        # 获取文件名用于生成哈希
        filename = os.path.basename(path)

        # 遍历每一行
        for index, row in df.iterrows():
            # 将每一行转换为字典，然后拼接成字符串
            row_dict = row.to_dict()
            # 处理 NaN 值，避免拼接时出现问题
            row_dict = {k: (v if pd.notna(v) else "") for k, v in row_dict.items()}

            # 拼接文本: "列名1：值a，列名2：值b"
            text_content = "，".join([f"{k}：{v}" for k, v in row_dict.items()])

            # --- 新增逻辑：生成唯一 ID ---
            # 将文件名和当前索引(index)组合作为哈希源
            # 如果数据行可能重复，建议使用 json.dumps(row_dict, sort_keys=True) 替代 str(index) 以保证内容级别的唯一性
            hash_source = f"{filename}_{index}"
            # 计算 MD5 哈希值并取前 16 位作为 ID (也可用 hashlib.sha256)
            unique_id = hashlib.md5(hash_source.encode('utf-8')).hexdigest()[:16]
            # --------------------------

            # 构造元数据
            metadata = {
                "source": filename,
                "row": index + 1,  # 记录行号
                "raw_data": row_dict  # 保存原始数据
            }

            data.append({
                "id": unique_id,
                "text": text_content,
                "metadata": metadata
            })

        return data

    def embedding(self, text):
        """
        对文本进行向量化
        Args:
            text: 输入文本
        Returns:
            向量（1024维）
        """
        try:
            completion = self.client.embeddings.create(
                model=self.model,
                input=text,
                dimensions=1024,  # 指定向量维度
                encoding_format="float"
            )
            res = completion.data[0].embedding
            return res
        except Exception as e:
            print(f"向量化错误: {e}")
            raise Exception(f"向量化失败: {e}")

    def batch_embedding(self,batch_text):
        try:
            completion = self.client.embeddings.create(
                model=self.model,
                input=batch_text,
                dimensions=1024,  # 指定向量维度
                encoding_format="float"
            )
            res = [item.embedding for item in completion.data]
            return res  # 返回结果是[[文本1的向量],[文本2的向量],[xxxx],。。。]
        except Exception as e:
            print(f"向量化错误: {e}")
            raise Exception(f"向量化失败: {e}")

    def insert_file(self, path, batch_size=10):
        """
        往知识库中插入数据。
        解析 Excel -> 批量向量化 -> 立即批量存入 Milvus
        """
        print(f"开始处理文件: {path}")
        # 1. 解析文件获取文本数据
        parsed_data = self.process_excel(path)

        total_inserted = 0

        # 2. 按批次进行处理和插入
        # 使用 tqdm 包装 range，以显示批次处理的进度条
        for i in tqdm(range(0, len(parsed_data), batch_size), desc="处理进度"):
            # --- 步骤 2.1: 准备当前批次的数据 ---
            batch = parsed_data[i: i + batch_size]
            batch_texts = [sample["text"] for sample in batch]

            # --- 步骤 2.2: 调用批量向量化接口 ---
            try:
                batch_vectors = self.batch_embedding(batch_texts)
            except Exception as e:
                print(f"\n第 {i // batch_size + 1} 批数据向量化失败: {e}")
                continue  # 跳过此批次，处理下一批

            # --- 步骤 2.3: 重组数据并立即插入数据库 ---
            batch_chunks = []
            for j, sample in enumerate(batch):
                if j < len(batch_vectors):
                    batch_chunks.append({
                        "id": sample["id"],
                        "text": sample["text"],
                        "metadata": sample["metadata"],
                        "vector": batch_vectors[j]
                    })

            # 核心修改：每批处理完，立即插入
            if batch_chunks:
                try:
                    self.dbengine.DB_insert(batch_chunks)
                    total_inserted += len(batch_chunks)
                except Exception as e:
                    print(f"\n第 {i // batch_size + 1} 批数据插入数据库失败: {e}")

        print(f"\n文件处理完毕！共成功插入 {total_inserted} 条数据。")

    def query(self, query_text, top_k=5, debug=False):
        """
        查询知识库
        Args:
            query_text: 查询文本
            top_k: 返回前几个结果
            debug: 是否输出调试信息
        Returns:
            list: 查询结果列表
        """
        # 调试信息：检查集合状态
        if debug:
            stats = self.dbengine.get_collection_stats()
            print(f"[调试] 集合状态: {stats}")

        # 1. 将查询文本向量化
        try:
            query_vector = self.embedding(query_text)
            if debug:
                print(f"[调试] 查询向量维度: {len(query_vector)}")
        except Exception as e:
            print(f"查询文本向量化失败: {e}")
            return []

        # 2. 在向量数据库中搜索
        # 返回格式通常包含: [ { "text": "...", "metadata": {}, "distance": 0.x }, ... ]
        try:
            results = self.dbengine.DB_search(
                query_vector=query_vector,  # 搜索接口通常接收向量列表
                top_k=top_k  # 修复：使用正确的参数名 top_k
            )
            if debug:
                print(f"[调试] 查询返回 {len(results)} 条结果")
            return results
        except Exception as e:
            print(f"向量数据库查询失败: {e}")
            return []


# ================= 使用示例 =================
if __name__ == "__main__":
    # 配置信息，请替换为你的实际信息
    CONFIG = {
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",  # 示例地址，请根据实际情况修改
        "api_key": "sk-a406359bc3814281ba589414203af5be",
        "model": "text-embedding-v4",  # 确保使用支持 1024 维的模型
        "collection_name": "problem_rule_db"
    }

    # 初始化 RAG
    rag = RAG(
        base_url=CONFIG["base_url"],
        api_key=CONFIG["api_key"],
        model=CONFIG["model"],
        collection_name=CONFIG["collection_name"]
    )

    # # 1. 插入数据 (假设有一个名为 data.xlsx 的文件)
    excel_path = r"D:\File\Desktop\项目\agent\workspace\相似用户问题检查表.xlsx"
    if os.path.exists(excel_path):
        rag.insert_file(excel_path)

    # 2. 查询数据（使用调试模式）
    question = "这条项链的材质是什么？"
    print(f"正在查询: {question}")
    search_results = rag.query(question, debug=True)  # 启用调试模式

    if search_results:
        print(f"查询到 {len(search_results)} 条相关结果：")
        for i, res in enumerate(search_results):
            print(f"--- 结果 {i + 1} ---")
            print(f"相似度: {res.get('score', 'N/A')}")  # 修复：使用 score 而不是 distance
            print(f"内容: {res.get('text', 'N/A')}")
            print(f"来源: {res.get('metadata', {}).get('source', 'N/A')}")
            print(f"行号: {res.get('metadata', {}).get('row', 'N/A')}")
    else:
        print("未找到相关结果。")
