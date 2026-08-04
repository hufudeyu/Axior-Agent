import copy
import os
import threading
import traceback
from datetime import datetime
from tqdm import tqdm
from src.utils.utils import *
from src.utils.async_helper import safe_call
from openai import OpenAI
from dotenv import load_dotenv,find_dotenv
from src.sandbox.SandBoxEngine import SandboxEngine
load_dotenv(find_dotenv())
glabal_tool_count=0


class SubAgentTemplate():
    """
    子agent模板，
    流式返回结果：{agentType:sub_agent,agentName：规划agent代理,data:[原先openai的结果]}
    """
    def __init__(self,base_url,api_key,model,tools=[],rag={},system_prompt="",description="",name="",subagent=[],sandbox:SandboxEngine=None):

        self.client=OpenAI(
            base_url=base_url,
            api_key=api_key,
        )
        self.model = model
        self.skill_engine = None
        self.rag = None
        self.name = name
        self.description = description
        # 初始化
        self.tool = []
        self.function_map = {}
        self.subAgentMap = {}
        self.subAgentPrompt = ""
        self.skill_prompt = ""
        # 3、最后配置mcp工具
        if tools:
            self.tool = []
            self.tool.extend([function_to_schema(tool_function) for tool_function in tools])
            # 添加属于mcp的工具映射
            self.function_map.update({func.__name__: func for func in tools})

        if subagent:
            # 从配置中读取agent配置信息，并封装为一个子agent配置文件
            for sub in subagent:
                agent=SubAgentTemplate(
                                       api_key=sub["api_key"],
                                       base_url=sub["base_url"],
                                       model=sub["model"],
                                       tools=sub.get("tools",[]),
                                       system_prompt=sub.get("system_prompt",""),
                                       name=sub.get("name",""),
                                       description=sub.get("description","")
                                       )
                self.subAgentMap[sub["name"]]=agent
            # 全部子agent配置完后，配置子agent任务分配工具和对应的提示
            self.subAgentPrompt=self.config_subAgent()
            # 配置子agent工具映射
            self.tool.append(function_to_schema(self.execute_subAgent))
            # 添加属于mcp的工具映射
            self.function_map.update({self.execute_subAgent.__name__: self.execute_subAgent})


        self.sandbox = sandbox
        # 配置沙箱
        if self.sandbox:
            ## 如果沙箱类不空
            ## 则将skill及对应的沙箱执行工具，注入到沙箱中
            """
            1、第一步：配置沙箱的统一化执行接口execute（） #  执行ls，cmd等等工具
            2、第二步：读取文件和写入文件工具配置
            3、第三步：配置沙箱工具
            """

            sandbox_tool = [
                self.sandbox.run_sandbox_read_file,
                self.sandbox.run_sandbox_write_file,
                self.sandbox.run_sandbox_CODE,
                self.sandbox.run_sandbox_shell
            ]
            self.tool.extend([function_to_schema(tool_function) for tool_function in sandbox_tool])
            # 添加属于mcp的工具映射
            self.function_map.update({func.__name__: func for func in sandbox_tool})

            # 接着配置skill
            """
               skill配置，需要在沙箱中执行，因此需要将skill的目录文件注入到沙箱中。随后配置skill执行工具和读取工具，并初始化skill的系统提示词
               1、读取沙箱的skill文件（沙箱在创建时，就已经将skill挂载上了）
               2、系统提示：需要读取挂载的skill文件，去生成系统提示 

            """
            if self.sandbox.sandbox_skill_path:
                # 1、读取完整skill的信息，去封装为skill的工具2
                skill_tool = [self.sandbox.execute_script, self.sandbox.load_skill_file]
                self.tool.extend([function_to_schema(tool_function) for tool_function in skill_tool])
                # 添加属于mcp的工具映射
                self.function_map.update({func.__name__: func for func in skill_tool})
                # 2、 将skill对系统提示进行配置
                self.skill_prompt = self.sandbox.build_skill_prompt()
                pass

        self.system_prompt = self.format_sysprompt(system_prompt)


    # 函数运行入口
    # 函数运行入口
    def run(self, prompt, messages=[], stream=False, thinking=False):
        """
        流式响应：函数
        """
        if not messages:
            messages.append({"role": "system", "content": self.system_prompt})
            print(f"子agent的系统messages：{messages}")
        messages.append({"role": "user", "content": prompt})
        tools = copy.deepcopy(self.tool)

        while True:
            response = self.client.chat.completions.create(
                model=self.model, messages=messages, tools=tools, stream=stream,
                extra_body={"enable_thinking": thinking,
                            "chat_template_kwargs": {"enable_thinking": False},
                            'thinking': {'type': 'enabled' if thinking else 'disabled'}
                            },
            )
            resp = yield from stream_forwarder(response, agentType="SubAgent", agentName=self.name)
            response_msg = resp.choices[0].message

            # 将 OpenAI 消息对象转换为字典，保留 tool_calls 信息
            msg_dict = {
                "role": response_msg.role,
                "content": response_msg.content or "",
            }
            if response_msg.tool_calls:
                msg_dict["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": tc.type,
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments
                        }
                    }
                    for tc in response_msg.tool_calls
                ]
            messages.append(msg_dict)

            if response_msg.tool_calls:
                for tool_call in response_msg.tool_calls:
                    function_name = tool_call.function.name
                    raw_args = tool_call.function.arguments or "{}"
                    try:
                        function_args = json.loads(raw_args)
                        function_to_call = self.function_map.get(function_name)

                        if function_to_call is None:
                            function_response = json.dumps(
                                {"status": False, "error": f"未注册的工具: {function_name}"},
                                ensure_ascii=False,
                            )
                            # 未注册工具也包装成流式抛出
                            yield {
                                "agentType": "SubAgent",
                                "agentName": self.name,
                                "data": function_response
                            }
                        else:
                            # 【核心修改】：判断工具是否为生成器（流式）
                            import types
                            tool_result = safe_call(function_to_call, **function_args)

                            if isinstance(tool_result, types.GeneratorType):
                                # 如果是流式工具，使用 yield from 透传数据块，并获取最终返回值
                                function_response = yield from tool_result
                            else:
                                # 如果是非流式工具，手动包装成流式数据块向外抛出
                                content_str = tool_result if isinstance(tool_result, str) else json.dumps(tool_result,
                                                                                                          ensure_ascii=False)
                                yield {
                                    "agentType": "SubAgent",
                                    "agentName": self.name,
                                    "data": content_str
                                }
                                function_response = tool_result  # 保留原始结果用于后续消息拼接

                        # 确保最终拼接到 messages 中的是字符串
                        content_str = function_response if isinstance(function_response, str) else json.dumps(
                            function_response, ensure_ascii=False)
                        # print(f"[工具结果] {content_str}")

                        tool_response_msg = {
                            "tool_call_id": tool_call.id,
                            "role": "tool",
                            "name": function_name,
                            "content": content_str,
                        }
                        messages.append(tool_response_msg)

                    except Exception as e:
                        print("报错===>:", function_args, "\n结果===>", traceback.format_exc())
                        error_msg = str(e)
                        # 报错信息也包装成流式抛出
                        yield {
                            "agentType": "SubAgent",
                            "agentName": self.name,
                            "data": error_msg
                        }
                        tool_response_msg = {
                            "tool_call_id": tool_call.id,
                            "role": "tool",
                            "name": function_name,
                            "content": error_msg,
                        }
                        messages.append(tool_response_msg)
            else:
                final_res = response_msg.content
                break

        return messages
    def config_subAgent(self):
        """
        配置subagent
        :return:
        """
        sub_agent_prompt=("你拥有以下可以调用的子智能体：\n"
                          "<subAgentList>")
        for k,v in self.subAgentMap.items():
            sub_agent_prompt+=f"  <subagent>\n"
            sub_agent_prompt+=f"    <name>{v.name}</name>\n"
            sub_agent_prompt+=f"    <description>{v.description}</description>\n"
            sub_agent_prompt += "  </subagent>\n"

        sub_agent_prompt += "</subAgentList>\n"
        sub_agent_prompt+="当你需要调用到子智能体时，请使用execute_subAgent工具调用子智能体"
        return sub_agent_prompt

    def execute_subAgent(self, agentname: str, task: str):
        """
        用于调用子agent的工具，
        :param agentname  子agent的名字:
        :param task  交给子agent的详细任务描述信息，包括需要怎么做,任务目标是什么:
        :return:
        """
        agent = self.subAgentMap[agentname]
        res = yield from agent.run(
            prompt=task, stream=True, thinking=False
        )
        return res

    def format_sysprompt(self, system_prompt):
        # 初始化系统提示词
        sys_prompt = system_prompt

        if self.subAgentPrompt:
            sys_prompt += self.subAgentPrompt

        if self.sandbox:
                sys_prompt += """\n
        # 沙箱环境配置
            - 工作目录: `/mnt/workspace/process` (用于代码执行、文件读写及处理的唯一路径)
            - 交付目录: `/mnt/workspace/outputs` (用户下载文件的唯一接口)
            - 操作规范: 处理文件时默认使用工作目录；生成最终交付文件后，必须自动将其复制至交付目录以供用户下载。\n
        """
        if self.skill_prompt:
            sys_prompt += self.skill_prompt

        return sys_prompt


# if __name__ == "__main__":
#     # agent = SubAgentTemplate(os.getenv("OPENAI_BASE_URL"), os.getenv("OPENAI_API_KEY"),os.getenv("OPENAI_MODEL"),tools=[visual_recognize_tool])
#     # while True:
#     #     prompt=input("用户输入> ")
#     #     res=agent.run(prompt=prompt,stream=True)
#     #     print(res[-1])
#         # print_stream_data(res)