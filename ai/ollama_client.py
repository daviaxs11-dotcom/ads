import requests
from config import OLLAMA_URL

def list_models(base_url=None):
    base_url = (base_url or OLLAMA_URL).rstrip("/")
    response = requests.get(f"{base_url}/api/tags", timeout=8)
    response.raise_for_status()
    return [m.get("name", "") for m in response.json().get("models", []) if m.get("name")]

def generate(model: str, prompt: str, temperature: float = 0.7, base_url=None):
    base_url = (base_url or OLLAMA_URL).rstrip("/")
    payload = {"model": model, "prompt": prompt, "stream": False, "format": "json", "keep_alive": 0, "think": False,
               "options": {"temperature": 0.3, "num_ctx": 2048, "num_predict": 350, "num_thread": 4}}
    response = requests.post(f"{base_url}/api/generate", json=payload, timeout=900)
    response.raise_for_status()
    return response.json().get("response", "")
