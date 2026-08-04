import os
from src.agent.AgentTemplate import AgentTemplate
from src.tools.db_search import get_database_tables, query_database, get_table_structure
from src.tools.visual_recognition import visual_recognize_tool
from dotenv import load_dotenv, find_dotenv
from src.agent.prompt_template.PromptTemplate import FileProcessPrompt
from src.tools.ragtools import rag_Search
from src.utils.utils import print_stream_data
from src.sandbox.SandBoxEngine import SandboxEngine

load_dotenv(find_dotenv())

# 创建一个沙箱，并挂载skill
sandbox=SandboxEngine(skill_path="")
sandbox.initialize(user_id="123",session_id="")


mainagent = AgentTemplate(
    base_url=os.getenv("OPENAI_BASE_URL"),
    api_key=os.getenv("OPENAI_API_KEY"),
    model=os.getenv("OPENAI_MODEL"),
    tools= [get_database_tables,query_database,get_table_structure],
    system_prompt="你是一个任务调度分配员，你需要根据用户的需求，将任务调度分配给对应的agent处理,你需要严格控制输出字数，使其400字以内概括",
    name="mainAgent",
    subagent=[
        {
            "model": os.getenv("OPENAI_MODEL"),
            "base_url":os.getenv("OPENAI_BASE_URL"),
            "api_key":os.getenv("OPENAI_API_KEY"),
            "name": "FileProcess",
            "description": "文件管家，当用户需要对文件进行处理，包括文件生成，修改等等操作时，亦或者需要调用技能skill(包括创建技能)对文件进行处理，可以调用本智能体",
            "system_prompt":FileProcessPrompt ,
            "tools": []
        },
    ],
    sandbox=sandbox,  #沙箱类
)

if __name__ == "__main__":
    msg=[]
    while True:
        text = input("用户输入: > ")
        res = mainagent.run(prompt=text,messages=msg, stream=True, thinking=True)
        print_stream_data(res)
