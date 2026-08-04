import base64
from typing import List
from dotenv import load_dotenv, find_dotenv
from openai import OpenAI
import os

from src.utils.utils import stream_forwarder

load_dotenv(find_dotenv())

client = OpenAI(
    api_key=os.getenv("OPENAI_API_KEY"),
    base_url=os.getenv("OPENAI_BASE_URL"),
)


def process_base64_img(imgs):
    def encode_image(image_path):
        with open(image_path, "rb") as image_file:
            return base64.b64encode(image_file.read()).decode('utf-8')

    base64_images = [encode_image(image_path) for image_path in imgs]
    img_content = []
    for base64_image in base64_images:
        img_content.append({
            "type": "image_url",
            "image_url": {
                "url": f"data:image/jpeg;base64,{base64_image}"
            },
        })
    return img_content

def visual_recognize_tool(prompt: str, imgs: List):
    """
    AI 图片识别工具，调用视觉模型分析图片信息。
    :param prompt  需要让VLM分析图片哪些信息的输入提示词，并限制相应的输出字数，以控制整体的输出长度:
    :param imgs   需要分析的图片存储地址,即本地计算机的存储地址:
    :return:
    """


    img_content = process_base64_img(imgs)
    img_content.append({"type": "text", "text": prompt})
    messages = [{"role":"system","content":"你是一个图片隐患识别分析专家"},{"role": "user", "content": img_content}]
    completion = client.chat.completions.create(
        model="qwen3.6-plus",
        messages=messages,
        extra_body={"enable_thinking": False},
        stream=True
    )
    # print(f"<thinking>\n{completion.choices[0].message.reasoning_content}\n</thinking>\n{completion.choices[0].message.content}")
    response=yield  from stream_forwarder(completion)
    return f"{response.choices[0].message.content}"


