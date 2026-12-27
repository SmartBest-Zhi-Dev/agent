import os
from functools import cache
from urllib.parse import urlsplit

import httpx
from langchain_openai import ChatOpenAI


@cache
def _local_client():
    return httpx.Client(trust_env=False)


def model_http_client(base_url):
    if urlsplit(base_url).hostname in {"localhost", "127.0.0.1", "::1"}:
        return _local_client()
    return None


def credential(model):
    if model.key_env:
        value = os.environ.get(model.key_env)
        if not value:
            raise ValueError("模型凭据环境变量未设置")
        return value
    return "ollama"


def chat_model(model):
    return ChatOpenAI(model=model.model, base_url=model.base_url, api_key=credential(model),
                      http_client=model_http_client(model.base_url),
                      reasoning_effort="none", timeout=120, max_retries=0)
