import copy
import csv
import inspect
import os
import json
from typing import get_origin, Callable, get_type_hints, Literal, get_args,Annotated

def python_type_to_json_type(t):
        """Map Python types to JSON types."""
        if t is str:
            return "string"
        elif t is int:
            return "integer"
        elif t is float:
            return "number"
        elif t is bool:
            return "boolean"
        elif t is list or get_origin(t) is list:
            return "array"
        elif t is dict or get_origin(t) is dict:
            return "object"
        return "string"

def function_to_schema(func: Callable) -> dict:
        """
        Convert a Python function to an OpenAI API Tool Schema.
        """
        type_hints = get_type_hints(func)
        signature = inspect.signature(func)

        parameters = {"type": "object", "properties": {}, "required": []}

        for name, param in signature.parameters.items():
            if name in ("self", "cls"):
                continue

            annotation = type_hints.get(name, str)
            param_type = python_type_to_json_type(annotation)

            param_info = {"type": param_type}

            if get_origin(annotation) == Literal:
                param_info["enum"] = list(get_args(annotation))
                param_info["type"] = python_type_to_json_type(type(get_args(annotation)[0]))

            parameters["properties"][name] = param_info
            if param.default == inspect.Parameter.empty:
                parameters["required"].append(name)

        return {
            "type": "function",
            "function": {
                "name": func.__name__,
                "description": (func.__doc__ or "").strip(),
                "parameters": parameters,
            },
        }

class DictToObject(dict):
    """
    【终极修复版】
    继承自 dict，解决 JSON serializable 问题。
    同时支持 .属性 访问 和 字典操作。
    """

    def __init__(self, dictionary):
        # 1. 必须先调用父类初始化，把数据真正存入字典结构
        # 这样 json.dumps 才能识别并序列化它
        super().__init__(dictionary)

        # 2. 将值设置为属性，支持 .xxx 访问
        for key, value in dictionary.items():
            if isinstance(value, dict):
                # 递归转换，确保嵌套对象也能被序列化
                setattr(self, key, DictToObject(value))
            elif isinstance(value, list):
                # 处理列表 (如 choices)
                new_list = []
                for item in value:
                    if isinstance(item, dict):
                        new_list.append(DictToObject(item))
                    else:
                        new_list.append(item)
                setattr(self, key, new_list)
            else:
                setattr(self, key, value)

    def __getattr__(self, name):
        # 尝试从字典中获取，如果不存在返回 None
        return self.get(name)

    def __setattr__(self, name, value):
        # 同步更新：既更新属性，也更新字典内容
        super().__setitem__(name, value)
        super().__setattr__(name, value)

    def __delattr__(self, name):
        try:
            del self[name]
        except KeyError:
            raise AttributeError(f"'{type(self).__name__}' object has no attribute '{name}'")


def stream_tool_results(tool_response_msg):
    """
    【万能工具结果流式封装器】
    """
    base_delta = {
        "system":"0",
        "type": tool_response_msg.get("type"),
        "name": tool_response_msg.get("name"),
        "result": tool_response_msg.get("result"),  # 修复：使用 "result" 字段
    }

    final_response_dict = {
        "id": tool_response_msg.get("tool_call_id", "tool-resp"),
        "object": "chat.completion.chunk",
        "choices": [
            {
                "index": 0,
                "delta": base_delta,  #
                "finish_reason": "stop"
            }
        ],
    }

    # ⭐️ 注意：这里必须是 yield，不能是 return！
    yield DictToObject(final_response_dict)


def stream_forwarder(stream_iter, on_chunk_callback=None,agentType="mainAgent",agentName="default"):
    """
    【万能流式中间件 - 对象返回版】

    :return: Object (模拟 OpenAI ChatCompletion 对象，支持 .choices 访问)
    """
    # --- 1. 初始化缓冲区 ---
    response_id = None
    response_model = None
    response_created = None

    accumulated_content = ""
    accumulated_reasoning = ""
    accumulated_tool_calls = {}
    finish_reason = None
    usage_info = None

    # print(">>> [Forwarder] 管道已连接，开始转发数据...")

    for chunk in stream_iter:
        # 转发
        yield {"agentType":agentType,"agentName":agentName,"chunks":chunk}

        # 解析元数据
        if not response_id and hasattr(chunk, 'id') and chunk.id:
            response_id = chunk.id
        if not response_model and hasattr(chunk, 'model') and chunk.model:
            response_model = chunk.model
        if not response_created and hasattr(chunk, 'created') and chunk.created:
            response_created = chunk.created

        if hasattr(chunk, 'usage') and chunk.usage:
            usage_info = chunk.usage

        if chunk.choices:
            choice = chunk.choices[0]
            delta = choice.delta

            if choice.finish_reason:
                finish_reason = choice.finish_reason

            if delta.content:
                accumulated_content += delta.content

            if hasattr(delta, 'reasoning_content') and delta.reasoning_content:
                accumulated_reasoning += delta.reasoning_content

            if delta.tool_calls:
                for tc in delta.tool_calls:
                    idx = tc.index
                    if idx not in accumulated_tool_calls:
                        accumulated_tool_calls[idx] = {
                            "id": "",
                            "type": "function",
                            "function": {"name": "", "arguments": ""}
                        }

                    if tc.id:
                        accumulated_tool_calls[idx]["id"] = tc.id
                    if tc.function:
                        if tc.function.name:
                            accumulated_tool_calls[idx]["function"]["name"] += tc.function.name
                        if tc.function.arguments:
                            accumulated_tool_calls[idx]["function"]["arguments"] += tc.function.arguments

            if on_chunk_callback:
                should_stop = on_chunk_callback(chunk, accumulated_content, accumulated_reasoning)
                if should_stop:
                    print(">>> [Forwarder] 收到中断指令，停止流传输。")
                    finish_reason = "interrupted"
                    break

    # --- 构造标准字典结构 ---
    message_dict = {
        "role": "assistant",
        "content": accumulated_content if accumulated_content else None,
    }

    if accumulated_reasoning:
        message_dict["reasoning_content"] = accumulated_reasoning

    if accumulated_tool_calls:
        message_dict["tool_calls"] = list(accumulated_tool_calls.values())

    final_response_dict = {
        "id": response_id or "chatcmpl-generated",
        "object": "chat.completion",
        "created": response_created or 0,
        "model": response_model or "unknown",
        "choices": [
            {
                "index": 0,
                "message": message_dict,
                "finish_reason": finish_reason or "stop"
            }
        ],
        "usage": usage_info or {}
    }

    # --- 关键修改：将字典转换为对象返回 ---
    return DictToObject(final_response_dict)


def print_stream_data(stream_obj):
    """
    【修复版】支持处理生成器对象
    """
    tool_buffer = {}
    final_content = ""
    curr_agentType=""
    curr_agentName=""
    # --- 修改点：判断是否为生成器或迭代器 ---
    if hasattr(stream_obj, '__iter__') and not isinstance(stream_obj, (dict, str)):
        # 如果是生成器，进行迭代
        for item in stream_obj:
            # item 的结构是: {"agentType": ..., "agentName": ..., "chunks": chunk}
            # 1. 提取 chunks 数据
            agentType = item.get("agentType","Unknown")
            agentName = item.get("agentName","Unknown")

            if curr_agentType != agentType:
                curr_agentType = agentType
                print(f"\033[70m======当前推理的agent类型是是{agentType}=======\033[0m")
            if curr_agentName != agentName:
                curr_agentName = agentName
                print(f"\033[70m    =======当前推理的agent名字是{agentName}=====\033[0m")

            chunk = item.get("chunks")
            # 2. 如果 chunks 为空（比如最后的聚合结果），则跳过
            if not chunk:
                continue
            # 3. 正常处理 chunk
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if hasattr(delta, 'reasoning_content') and delta.reasoning_content:
                print(f"\033[94m{delta.reasoning_content}\033[0m", end="", flush=True)  # 蓝色
            elif delta.content:
                print(f"\033[92m{delta.content}\033[0m", end="", flush=True)  # 绿色
                final_content += delta.content
            elif delta.tool_calls:
                for tc in delta.tool_calls:
                    if tc.function and tc.function.name:
                        print(f"\n\033[93m[调用工具]: {tc.function.name}...\033[0m", end="", flush=True)  # 黄色

    print("\n")
    return final_content
