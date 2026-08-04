# ============================================================
# 精简版 Agent 沙箱镜像：核心依赖 + 中文环境
# ============================================================
FROM sandbox-registry.cn-zhangjiakou.cr.aliyuncs.com/opensandbox/code-interpreter:v1.0.2

USER root

# ===========================================
# 第1步：更换 apt 国内源（可选）
# ===========================================
# RUN sed -i 's|deb.debian.org|mirrors.aliyun.com|g' /etc/apt/sources.list \
#     && sed -i 's|security.debian.org|mirrors.aliyun.com|g' /etc/apt/sources.list

# ===========================================
# 第2步：安装系统依赖（只装核心的）
# ===========================================
RUN apt-get update && apt-get install -y --no-install-recommends \
    # --- 中文环境 ---
    locales \
    fonts-wqy-zenhei \
    fonts-noto-cjk \
    # --- Python 编译依赖 ---
    build-essential \
    python3-pip \
    # --- PDF 所需 ---
    poppler-utils \
    # --- 下载工具 ---
    curl \
    && sed -i '/zh_CN.UTF-8/s/^# //g' /etc/locale.gen \
    && locale-gen zh_CN.UTF-8 \
    && rm -rf /var/lib/apt/lists/*

ENV LANG=zh_CN.UTF-8 \
    LANGUAGE=zh_CN:zh \
    LC_ALL=zh_CN.UTF-8

# ===========================================
# 第3步：安装 Node.js（Node 18 LTS）
# ===========================================
RUN curl -fsSL https://deb.nodesource.com/setup_18.x | bash - \
    && apt-get install -y nodejs \
    && rm -rf /var/lib/apt/lists/*

# ===========================================
# 第4步：配置 pip 国内镜像 + 安装 Python 依赖
# ===========================================
RUN mkdir -p /etc/pip && \
    echo "[global]" > /etc/pip/pip.conf && \
    echo "index-url = https://mirrors.aliyun.com/pypi/simple/" >> /etc/pip/pip.conf && \
    echo "trusted-host = mirrors.aliyun.com" >> /etc/pip/pip.conf

## 增加 --timeout 120，并使用 -i 强制走阿里云镜像
#RUN pip3 install --break-system-packages --no-cache-dir --timeout 120 -i https://mirrors.aliyun.com/pypi/simple/ -r /tmp/requirements.txt \
#    && ln -sf /usr/local/bin/pip3 /usr/bin/pip \
#    && ln -sf /usr/local/bin/pip3 /usr/bin/pip3 \
#    && rm -rf /tmp/requirements.txt

COPY requirements.txt /tmp/requirements.txt

# 1. 使用 which 查找 pip3 的真实路径并赋值给变量
# 2. 根据真实路径创建 pip 软链接
# 3. 执行安装
RUN REAL_PIP3_PATH=$(which pip3) && \
    echo "Found pip3 at: ${REAL_PIP3_PATH}" && \
    ln -sf ${REAL_PIP3_PATH} /usr/bin/pip && \
    pip3 install --break-system-packages --no-cache-dir --timeout 120 -i https://mirrors.aliyun.com/pypi/simple/ -r /tmp/requirements.txt && \
    rm -rf /tmp/requirements.txt

# ===========================================
# 第5步：配置 npm 国内镜像 + 安装 Node.js 全局依赖
# ===========================================
RUN npm config set registry https://registry.npmmirror.com \
    && npm install -g pptxgenjs \
    && npm install -g docx \
    && npm install -g sharp

# ===========================================
# 第6步：清理
# ===========================================
RUN apt-get clean \
    && rm -rf /var/lib/apt/lists/* /tmp/* /var/tmp/* \
    && npm cache clean --force

# ===========================================
# 第7步：确保环境变量包含常用路径 (在切换用户前添加)
# ===========================================
ENV PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:${PATH}"



# USER sandbox
