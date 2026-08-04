import secrets
from pathlib import Path

# 针对文件的管理工具
# url文件真实映射字典
file_url_map={}


# 生成随机url地址
def generate_random_file_url(filename_list):
    """filename_list是真实的文件地址"""
    url_list=[]
    print(f"\033[94m传入的真实文件列表{filename_list}\033[0m")
    # for filename in filename_list:
    for file in filename_list:
        print(f"\033[94m{file}\033[0m")
        filename=file["filename"]
        filepath=file["filepath"]
        random_token = secrets.token_urlsafe(16)
        url_map={f"file-{random_token}":{"filename":filename,"filepath":Path(filepath)}}
        file_url_map.update(url_map)
        url_list.append({"filename":filename,"url":f"file-{random_token}"})
    return url_list


# 根据url地址，获取真实的文件地址映射，并发送文件，这块直接使用fastapi，通过文件地址发送过去好了
def get_file_by_url(url):
    host_file_path=file_url_map.get(url)
    # 返回{"filename":filename,"filepath":filepath}
    return host_file_path


