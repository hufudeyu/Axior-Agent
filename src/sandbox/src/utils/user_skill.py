import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional
from dotenv import load_dotenv,find_dotenv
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
def parse_skill_frontmatter(skill_md_path: str) -> Optional[SkillMetadata]:
    """
    Parse the YAML frontmatter from a SKILL.md file.
    Returns a Skill object with metadata, or None if parsing fails.
    """
    try:
        with open(skill_md_path, mode="r", encoding="utf-8") as f:
            content = f.read()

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


def discover_skills(skill_directories: List[str]) -> List[SkillMetadata]:
    """
    # 这部分用沙箱代码执行，寻找skill
    功能：在给定的目录列表中扫描技能。
    逻辑：遍历目录，寻找包含 SKILL.md 文件的子目录。如果找到，则调用上述解析函数。
    输出：返回一个 SkillMetadata 列表。
    """
    skills = []
    try:
        for skill_root_dir in skill_directories:
            skill_path = Path(skill_root_dir)

            if not skill_path.exists() or not skill_path.is_dir():
                logger.warning(
                    f"Skill root directory does not exist or is not a directory, skipping: {skill_root_dir}"
                )
                continue
            for skill_dir in skill_path.iterdir():
                if not skill_dir.is_dir():
                    continue
                skill_md = skill_dir / "SKILL.md"
                if not skill_md.exists():
                    continue
                skill = parse_skill_frontmatter(str(skill_md))
                if skill:
                    skills.append(skill)
    except Exception as e:
        # print(traceback.format_exc())
        return []
    return skills

def skills_to_json(skills: List[SkillMetadata]):
    """
    将技能列表转换为结构化的 XML 字符串。
    安全性：对 description 字段进行了 XML 特殊字符转义（&, <, >），防止 XML 注入或格式错误。
    技能信息注入到 LLM 的系统提示词中，让模型知道有哪些技能可用。
    """
    if not skills:
        return ""

    data = []
    for skill in skills:
        name = skill.name
        description = skill.description
        data.append({"name": name, "description": description})

    return data