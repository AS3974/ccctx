"""Local generation via Ollama.

Only Steps 8 and 9 need a generative model, and both are batch jobs with a
low quality bar — the hard thinking already happened during chunking and
graph extraction. The model only narrates facts we hand it.
"""

import os

import ollama
from dotenv import load_dotenv

load_dotenv()

MODEL = os.getenv("CCCTX_LLM_MODEL", "qwen2.5:7b")


def generate(prompt: str, system: str | None = None, temperature: float = 0.2) -> str:
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    resp = ollama.chat(
        model=MODEL,
        messages=messages,
        options={"temperature": temperature},
    )
    return resp["message"]["content"].strip()
