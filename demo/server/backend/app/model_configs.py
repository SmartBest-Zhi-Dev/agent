import os

from langchain_openai import ChatOpenAI


def credential(model):
    if model.key_env:
        value = os.environ.get(model.key_env)
        if not value:
            raise ValueError("模型凭据环境变量未设置")
        return value
    return "ollama"


def chat_model(model):
    return ChatOpenAI(model=model.model, base_url=model.base_url, api_key=credential(model),
                      timeout=120, max_retries=0)
