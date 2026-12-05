"""Compatibilidade: delega para modules.llm (Ollama, Gemini e OpenRouter).

O provedor padrão escolhido em Configurações é tentado primeiro; se falhar,
os demais configurados são usados.
"""
from modules import llm


def generate_json(prompt, temperature=0.5, timeout=90, model=llm.GEMINI_MODEL):
    return llm.generate_json(prompt, temperature=temperature, timeout=timeout, model=model)
