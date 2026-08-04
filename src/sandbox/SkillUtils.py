import logging
import os
import re
import subprocess
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional
from dotenv import load_dotenv,find_dotenv
from opensandbox.models import SearchEntry

_=load_dotenv(find_dotenv())
import locale

# 建议获取系统默认编码，兼容性更好
# 在中文 Windows 上通常返回 'gbk'
system_encoding = locale.getpreferredencoding(False)
import yaml

logger = logging.getLogger(__name__)

DEFAULT_SCRIPT_TIMEOUT = 60


# Skill的驱动引擎模块，用于管理Skill的加载和使用
@dataclass
class SkillMetadata:
    """Represents an Agent Skill with metadata parsed from SKILL.md frontmatter.

    see: AgentSkills Specification: https://agentskills.io/specification

    """

    name: str
    description: str
    path: str  # Absolute path to the skill directory
    license: Optional[str] = None
    compatibility: Optional[str] = None
    metadata: Dict[str, str] = field(default_factory=dict)
    allowed_tools: Optional[str] = None

# 解析 SKILL.md 文件头部的 YAML Frontmatter（元数据块）

def skills_to_xml(skills: List[SkillMetadata]) -> str:
    """
    将技能列表转换为结构化的 XML 字符串。
    安全性：对 description 字段进行了 XML 特殊字符转义（&, <, >），防止 XML 注入或格式错误。
    技能信息注入到 LLM 的系统提示词中，让模型知道有哪些技能可用。
    """
    if not skills:
        return ""

    lines = ["<available_skills>"]
    for skill in skills:
        lines.append("  <skill>")
        lines.append(f"    <name>{skill.name}</name>")
        # Escape XML special characters in description
        escaped_desc = (
            skill.description.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )
        lines.append(f"    <description>{escaped_desc}</description>")
        skill_md_path = str(Path(skill.path) / "SKILL.md")
        lines.append(f"    <location>{skill_md_path}</location>")
        lines.append("  </skill>")
    lines.append("</available_skills>")

    return "\n".join(lines)


def build_skills_system_prompt(skills: List[SkillMetadata]) -> str:
    """
    构建完整的系统提示词片段。
指令内容：明确告诉模型如何使用技能（先读 SKILL.md，再执行脚本）。
限制：明确指出“Must not use the skills as tools”，强调技能不是直接调用的工具，而是需要通过读取文件和执行脚本来实现的流程。
    """
    if not skills:
        return ""

    skills_xml = skills_to_xml(skills)

    return f"""
    <agent_skills>
    当用户要求你执行任务时，请检查下面列出的可用技能中，是否有能帮助更高效完成任务的选项。这些技能提供专门的能力和特定领域的知识。
    使用技能的步骤：
    
    使用 'load_skill_file' 工具读取相应位置的技能 SKILL.md 文件，以获取完整说明
    遵循技能内的说明完成任务
    技能可能包含可按需访问的脚本、参考资料和资源文件
    当技能需要时，使用 'execute_script' 工具执行脚本
    注意：
    你可以使用 'load_skill_file' 工具加载文件内容（包括 SKILL.md 或技能目录中的其他文件）
    仅在技能与当前任务相关时才使用
    不要多次加载同一个文件（SKILL.md 或其他参考资料文件）
    必须将技能作为工具使用，只能使用模型提供的工具
    
    {skills_xml}
    </agent_skills>
"""

async def discover_skills(sandbox, skill_directories:str) -> List[SkillMetadata]:
        """
        # 这部分用沙箱代码执行，寻找skill
        功能：在给定的目录列表中扫描技能。
        逻辑：遍历目录，寻找包含 SKILL.md 文件的子目录。如果找到，则调用上述解析函数。
        输出：返回一个 SkillMetadata 列表。
        """
        skills = []
        try:
            files = await sandbox.files.search(
                SearchEntry(
                    path=skill_directories,   # skill的目录
                    pattern="SKILL.md"
                )
            )
            for f in files:
                # print(f.path)
                skill =await parse_skill_frontmatter(sandbox,str(f.path))
                if skill:
                    skills.append(skill)
            # print(f"找到文件: {f.path}")
            return skills
        except Exception:
            return skills

async def parse_skill_frontmatter(sandbox,skill_md_path: str) -> Optional[SkillMetadata]:
        """
        Parse the YAML frontmatter from a SKILL.md file.
        Returns a Skill object with metadata, or None if parsing fails.
        """
        try:
            content = await sandbox.files.read_file(skill_md_path)
            frontmatter_match = re.match(r"^---\s*\n(.*?)\n---", content, re.DOTALL)
            if not frontmatter_match:
                return None

            frontmatter_yaml = frontmatter_match.group(1)
            frontmatter = yaml.safe_load(frontmatter_yaml)

            if not frontmatter:
                return None

            # Required fields
            name = frontmatter.get("name")
            description = frontmatter.get("description")

            if not name or not description:
                return None

            # Validate name format (lowercase, hyphens, no consecutive hyphens)
            if not re.match(r"^[a-z0-9]+(-[a-z0-9]+)*$", name):
                return None

            skill_dir = str(Path(skill_md_path).parent)

            return SkillMetadata(
                name=name,
                description=description,
                path=skill_dir,
                license=frontmatter.get("license"),
                compatibility=frontmatter.get("compatibility"),
                metadata=frontmatter.get("metadata", {}),
                # allowed_tools=frontmatter.get("allowed-tools"),
            )

        except Exception as e:
            logger.warning(f"Failed to parse skill at {skill_md_path}: {e}")
            return None


