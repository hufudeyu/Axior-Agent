import asyncio
import os
from datetime import timedelta
from pathlib import Path
from code_interpreter import CodeInterpreter, SupportedLanguage
from opensandbox import Sandbox
from opensandbox.models import WriteEntry, SearchEntry
from opensandbox.models.sandboxes import Host, Volume
from src.sandbox.SkillEngine import SkillEngine
from dotenv import load_dotenv,find_dotenv
_=load_dotenv(find_dotenv())

class SandboxEngine():
    def __init__(self,skill_path=None):
        """同步构造器，仅声明属性，不做任何异步操作
        1、需要的信息：工作目录、skill目录、下载目录，upload用户上传文件的目录
        """
        self.host_tmp_file_path = None
        self.sandbox_tmp_file_path = None
        self.share_skills = skill_path
        self.sandbox_user_skill_path = None
        self.workspace = None
        self.sandbox_download_path = None
        self.sandbox = None
        self.download_path = None
        self.sandbox_skill_path=None
        self.user_person_skill_path=None
        self.skill_engine=None
        # 异步配置

        self.py_ctx = None
        self.go_ctx = None
        self.node_ctx = None
        self.java_ctx = None

    async def initialize(self, user_id=123, session_id="default"):
        """★ 异步初始化：创建沙盒实例。必须在调用其他方法之前 await 此方法 ★"""
        if self.sandbox is not None:
            return
        root=os.getenv("FILE_ROOT")
        print(root)
        self.download_path = f"{root}/share/{user_id}/{session_id}/workspace/outputs"
        self.hostwork_path = f"{root}/share/{user_id}/{session_id}/workspace/process"
        self.user_person_skill_path=f"{root}/share/{user_id}/skills"
        if self.share_skills ==None:
            self.share_skills=f"{root}/skills"
        self.host_tmp_file_path = f"{root}/share/{user_id}/{session_id}/workspace/upload_files"

        self.workspace = "/mnt/workspace/process"
        self.sandbox_skill_path = "/mnt/workspace/skills"
        self.sandbox_download_path = f"/mnt/workspace/outputs"
        self.sandbox_user_skill_path = "/mnt/workspace/user_skills"
        self.sandbox_tmp_file_path = "/mnt/workspace/user_files"

        self.sandbox = await Sandbox.create(
            # image="sandbox-registry.cn-zhangjiakou.cr.aliyuncs.com/opensandbox/code-interpreter:v1.0.2",
            image="my-sandbox-full:v1",
            # image="ubuntu",
            # image="ubuntu",
            entrypoint=["/opt/opensandbox/code-interpreter.sh"],
            env={
                "PYTHON_VERSION": "3.12",
                "JAVA_VERSION": "17",
                "NODE_VERSION": "20",
                "GO_VERSION": "1.24",
            },
            timeout=timedelta(minutes=10),
            resource={"cpu": "1", "memory": "2Gi"},
            volumes=[
                Volume(
                    name="my-data",
                    host=Host(path=self.download_path),
                    mountPath=self.sandbox_download_path,  # 沙箱内部路径和主机的映射，下载文件前需要将文件放到这个路径
                    readOnly=False # 可选，默认为 False
                ),
                Volume(
                    name="skills",
                    host=Host(path=self.share_skills),
                    mountPath=self.sandbox_skill_path,
                    readOnly=True  # skill只读
                ),
                Volume(
                    name="user-skills",
                    host=Host(path=self.user_person_skill_path),
                    mountPath=self.sandbox_user_skill_path,
                    readOnly=True  # skill只读
                ),
                Volume(
                    name="workspace",
                    host=Host(path=self.hostwork_path),
                    mountPath=self.workspace,
                    readOnly=False  # skill只读
                ),
            ],
        )
        self.skill_engine=SkillEngine(sandbox=self.sandbox,skill_path=self.sandbox_skill_path)
        await self.skill_engine.initialize()


    def _ensure_initialized(self):
        """内部守卫：确保沙盒已初始化，否则给出明确报错"""
        if self.sandbox is None:
            raise RuntimeError(
                "Sandbox not initialized. Call 'await engine.initialize()' first."
            )


    # ──────────────────── 1. Shell 命令 ────────────────────
    async def run_sandbox_shell(self, command: str) -> str:
        """
        沙箱运行普通 shell 命令
        :param command: 要执行的 shell 命令，如 "ls -l"
        :return: 包含 stdout / stderr 的字符串
        """
        self._ensure_initialized()
        # 使用过本函数就自动续期本沙盒
        try:
            # execution = await self.sandbox.commands.run(command,handlers=self.stream_handlers)
            execution = await self.sandbox.commands.run(command)
            stdout = "\n".join(m.text for m in execution.logs.stdout)
            stderr = "\n".join(m.text for m in execution.logs.stderr)
            if execution.error:
                stderr = "\n".join([stderr, f"[error] {execution.error.name}: {execution.error.value}"]).strip()
            output = stdout.strip()
            if stderr:
                output = "\n".join([output, f"[stderr]\n{stderr}"]).strip()
            # output=execution.logs.stdout[0].text
            # print(f"命令行输出：{output}")
            # output += f"沙箱bash输出: '{output}'"
            return output or "(no output)"
        except Exception as e:
            return f"Error executing shell command: {str(e)}"

    # ──────────────────── 2. 写文件 ────────────────────
    async def run_sandbox_write_file(self, path: str, data: str, mode: int = 644) -> str:
        """
        在沙箱中写文件
        :param path: 文件绝对路径，如 "/tmp/hello.txt"
        :param data: 要写入的文本内容
        :param mode: 文件权限，默认 644
        :return: 执行状态
        """
        self._ensure_initialized()
        try:
            await self.sandbox.files.write_files([
                WriteEntry(path=path, data=data, mode=mode)
            ])
            return f"Successfully wrote to {path}"
        except Exception as e:
            return f"Error writing file: {str(e)}"

    # ──────────────────── 3. 读文件 ────────────────────
    async def run_sandbox_read_file(self, path: str) -> str:
        """
        读取沙箱中指定文件
        :param path: 文件绝对路径
        :return: 文件内容或错误信息
        """
        self._ensure_initialized()
        try:
            content = await self.sandbox.files.read_file(path)
            return f"Content of {path}:\n{content}"
        except Exception as e:
            return f"Error reading file: {str(e)}"


    async def download_sandbox_file(self, file_names: list):
        """
        读取沙箱中指定文件,获取文件名和拼出路径
        :param file_names: 文件名列表，若为空则获取download_path下所有文件
        :return: 文件内容或错误信息
        """
        self._ensure_initialized()
        # 拼写路径
        host_file_paths = []  # 返回的是在主机中的文件路径，随后通过fastapi直接将该文件发
        try:
            # 新增逻辑：若 file_names 为空，获取 download_path 下所有文件
            if not file_names:
                download_dir = Path(self.download_path)
                if download_dir.exists() and download_dir.is_dir():
                    # 使用 glob("*") 获取目录下所有项，并通过 is_file() 过滤掉子目录
                    for host_file in download_dir.glob("*"):
                        if host_file.is_file():
                            host_file_paths.append(host_file)
            else:
                # 原有逻辑：指定了具体文件名
                for file_name in file_names:
                    host_file = Path(self.download_path) / file_name
                    if host_file.exists() and host_file.is_file():  # 建议加上 is_file() 防止传入的是目录名
                        host_file_paths.append(host_file)

            return host_file_paths
        except Exception as e:
            # 建议这里可以将异常打印或记录日志，方便排查问题
            # print(f"Error in download_sandbox_file: {e}")
            return host_file_paths

    # ──────────────────── 4. 执行代码 ────────────────────
    async def run_sandbox_CODE(self, code: str, code_language: str) -> str:
        """
        执行代码
        :param code: 代码字符串
        :param language: 语言类型，默认 PYTHON
        :return: 包含 result / stdout / stderr 的字符串
        """
        if code_language == 'python':
            language = SupportedLanguage.PYTHON
        elif code_language == 'java':
            language = SupportedLanguage.JAVA
        elif code_language == 'go':
            language = SupportedLanguage.GO
        elif code_language == 'typescript':
            language = SupportedLanguage.TYPESCRIPT
        elif code_language == 'javascript':
            language = SupportedLanguage.JAVASCRIPT
        self._ensure_initialized()
        try:
            interpreter = await CodeInterpreter.create(self.sandbox)
            result = await interpreter.codes.run(code=code, language=language)

            result_text = "\n".join([r.text for r in result.result]) if result.result else "No explicit return value."
            stdout_text = "\n".join([log.text for log in result.logs.stdout]) if result.logs.stdout else ""
            stderr_text = "\n".join([log.text for log in result.logs.stderr]) if result.logs.stderr else ""

            output = f"RESULT:\n{result_text}"
            if stdout_text:
                output += f"\nSTDOUT:\n{stdout_text}"
            if stderr_text:
                output += f"\nSTDERR:\n{stderr_text}"
            return output
        except Exception as e:
            return f"Error executing code: {str(e)}"

    # ──────────────────── 5. 销毁沙盒 ────────────────────
    async def kill_sandbox(self) -> str:
        """销毁沙盒"""
        self._ensure_initialized()
        try:
            await self.sandbox.kill()
            self.sandbox = None
            return "Sandbox killed successfully."
        except Exception as e:
            return f"Error killing sandbox: {str(e)}"

    # ──────────────────── 6. 获取沙盒对象 ────────────────────
    async def get_sandbox(self) -> Sandbox:
        """获取底层 Sandbox 对象"""
        self._ensure_initialized()
        return self.sandbox


    async def load_skill_file(self, skill_name: str,file_path):
        """
            Load a file from a skill directory.

                Args:
                    skill_name (str): The name of the skill, must be one of the available skills.
                    file_path (str): The path to the file to load, default is `SKILL.md`

                Returns:
                    str: The content of the file or an error message.
                """
        # 加载skill文件

        return  await self.skill_engine.load_skill_file(skill_name, file_path)

    async def execute_script(self, skill_name: str, command: str) -> str:
        """
        Execute a script provided by the skill (synchronous version).

        Args:
            skill_name (str): The name of the skill.
            command (str): The shell command to execute.

        Returns:
            str: The stdout and stderr of the script execution.
        """
        return  await self.skill_engine.execute_script(skill_name, command)

    def build_skill_prompt(self):
        # 构建给LLM的系统提示的skill
        return self.skill_engine.build_skill_system_prompt()



# ================= 测试运行 =================
async def main():
    engine = SandboxEngine(skill_path="/home/star/zhouyh/agent/workspace/skills")
    # ★ 关键：必须先 await 初始化，否则所有操作都会报错
    await engine.initialize()

    # # 1. Shell 命令
    # shell_res = await engine.run_sandbox_shell("echo Hello from shell!")
    # print(shell_res)
    #
    # # 2. 写文件
    # write_res = await engine.run_sandbox_write_file("/tmp/test_agent.txt", "Hello from Agent!11111")
    # print("写入", write_res)
    #
    # # 3. 读文件
    # read_res = await engine.run_sandbox_read_file("/tmp/test_agent.txt")
    # print("读取", read_res)
    #
    # # 4. 执行 Python 代码
    # code_res = await engine.run_sandbox_CODE(
    #     "import sys\nprint(sys.version)\nresult = 2 + 3\nresult", code_language="python"
    # )
    # print(code_res)
    #
    # shell_res = await engine.run_sandbox_shell("pip install pandas numpy")
    # print(shell_res)
    # file=r"{root}/build.log"
    # res=await engine.upload_sandbox_read_file(file,"/mnt")
    # print(res)
    # while True:
    #     cmd = input("输入命令")
    #     if cmd == "q":
    #         break
    #     shell_res = await engine.run_sandbox_shell(cmd)
    #     print(shell_res)
    #
    # # 5. 销毁沙盒
    # kill_res = await engine.kill_sandbox()
    # print(kill_res)
    prompt=engine.build_skill_prompt()
    print(prompt)

if __name__ == "__main__":
    asyncio.run(main())
