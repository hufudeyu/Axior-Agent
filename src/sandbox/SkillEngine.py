import asyncio

from pathlib import Path


from src.sandbox.SkillUtils import (
    SkillMetadata,
    build_skills_system_prompt,
    discover_skills,
)
from dotenv import load_dotenv, find_dotenv

_ = load_dotenv(find_dotenv())

# 这个类用于管理所有skill，封装接口
class SkillEngine:
    # 当agent调用时，创建这个skillEngine，作为统一管理skill的类，
    def __init__(self, sandbox, skill_path: str= "/mnt/workspace/skills"):
        # 获取skill
        # 加载为工具
        self.tools = []
        self.functions_map={}
        self.sandbox = sandbox
        self.skill_path = skill_path
        self.skills = None
        self.skills_map = {}

    async def initialize(self):
        self.skills =  await discover_skills(self.sandbox, self.skill_path)
        # print(f"检索到skill")
        # for skill in self.skills:
        #     print(skill.name)
        self.skills_map = {skill.name: skill for skill in self.skills}

    async def load_skill_file(self, skill_name: str, file_path: str = "SKILL.md") -> str:
        """
         Load a file from a skill directory.

        Args:
            skill_name (str): The name of the skill, must be one of the available skills.
            file_path (str): The path to the file to load, default is `SKILL.md`

        Returns:
            str: The content of the file or an error message.
        """
        try:
            skill_root = Path(self.skills_map[skill_name].path).resolve()
            target_path = (skill_root / file_path).resolve()
            content = await self.sandbox.files.read_file(str(target_path))
            # print(f"load_skill_file=================:{content}")
            return content

        except Exception as e:
            return f"Error: Failed to load file {file_path} from skill {skill_name}: {str(e)}"

    async def execute_script(self, skill_name: str, command: str) -> str:
        """
        Execute a script provided by the skill (synchronous version).

        Args:
            skill_name (str): The name of the skill.
            command (str): The shell command to execute.

        Returns:
            str: The stdout and stderr of the script execution.
        """
        skill_root = Path(self.skills_map[skill_name].path).resolve()
        try:
            execution = await self.sandbox.commands.run(command, cwd=skill_root)
            stdout = "\n".join(m.text for m in execution.logs.stdout)
            stderr = "\n".join(m.text for m in execution.logs.stderr)
            if execution.error:
                stderr = "\n".join([stderr, f"[error] {execution.error.name}: {execution.error.value}"]).strip()
            output = stdout.strip()
            if stderr:
                output = "\n".join([output, f"[stderr]\n{stderr}"]).strip()
            output += f"execute_script工具输出: '{output}'"
            print(f"execute_script================:{output}")
            return output or "(no output)"
        except Exception as e:
            return f"Error executing shell command: {str(e)}"

    def build_skill_system_prompt(self):
        return build_skills_system_prompt(self.skills)


