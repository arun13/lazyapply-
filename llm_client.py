"""
Unified LLM client supporting Claude, OpenAI GPT, and Google Gemini.
Set LLM_MODEL in .env to choose:
  Claude  : claude-sonnet-4-6 | claude-opus-4-7 | claude-haiku-4-5
  OpenAI  : gpt-4o | gpt-4o-mini | o3 | o4-mini
  Gemini  : gemini-2.0-flash | gemini-2.0-flash-thinking | gemini-1.5-pro
"""

import os
from rich.console import Console

console = Console()


def _provider(model: str) -> str:
    if model.startswith("claude"):
        return "anthropic"
    if model.startswith(("gpt-", "o1", "o3", "o4")):
        return "openai"
    if model.startswith("gemini"):
        return "google"
    if model.startswith("ollama"):
        return "ollama"
    raise ValueError(f"Cannot determine provider for model: {model}")


def _ollama_complete(model: str, system: str, prompt: str, max_tokens: int) -> str:
    try:
        from openai import OpenAI
    except ImportError:
        raise ImportError("Run: pip install openai")

    # Ollama is compatible with OpenAI API on localhost:11434
    # Example model name: ollama/llama3.2
    model_name = model.split("/")[-1]
    client = OpenAI(base_url="http://localhost:11434/v1", api_key="ollama")
    response = client.chat.completions.create(
        model=model_name,
        max_tokens=max_tokens,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
    )
    return response.choices[0].message.content


def _ollama_vision(model: str, system: str, prompt: str, image_b64: str, max_tokens: int) -> str:
    try:
        from openai import OpenAI
    except ImportError:
        raise ImportError("Run: pip install openai")
    model_name = model.split("/")[-1]
    client = OpenAI(base_url="http://localhost:11434/v1", api_key="ollama")
    response = client.chat.completions.create(
        model=model_name,
        max_tokens=max_tokens,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image_b64}"}},
                {"type": "text", "text": prompt},
            ]},
        ],
    )
    return response.choices[0].message.content


def _anthropic_complete(model: str, system: str, prompt: str, max_tokens: int) -> str:
    try:
        import anthropic
    except ImportError:
        raise ImportError("Run: pip install anthropic")

    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        raise EnvironmentError("ANTHROPIC_API_KEY not set in .env")

    client = anthropic.Anthropic(api_key=api_key)
    response = client.messages.create(
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": prompt}],
    )
    return response.content[0].text


def _openai_complete(model: str, system: str, prompt: str, max_tokens: int) -> str:
    try:
        from openai import OpenAI
    except ImportError:
        raise ImportError("Run: pip install openai")

    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise EnvironmentError("OPENAI_API_KEY not set in .env")

    client = OpenAI(api_key=api_key)
    response = client.chat.completions.create(
        model=model,
        max_tokens=max_tokens,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
    )
    return response.choices[0].message.content


def _google_complete(model: str, system: str, prompt: str, max_tokens: int) -> str:
    try:
        from google import genai
        from google.genai import types
    except ImportError:
        raise ImportError("Run: pip install google-genai")

    api_key = os.getenv("GOOGLE_API_KEY")
    if not api_key:
        raise EnvironmentError("GOOGLE_API_KEY not set in .env")

    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(
        model=model,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=system,
            max_output_tokens=max_tokens,
        ),
    )
    return response.text


def _anthropic_vision(model: str, system: str, prompt: str, image_b64: str, max_tokens: int) -> str:
    try:
        import anthropic
    except ImportError:
        raise ImportError("Run: pip install anthropic")
    client = anthropic.Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))
    response = client.messages.create(
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": image_b64}},
            {"type": "text", "text": prompt},
        ]}],
    )
    return response.content[0].text


def _openai_vision(model: str, system: str, prompt: str, image_b64: str, max_tokens: int) -> str:
    try:
        from openai import OpenAI
    except ImportError:
        raise ImportError("Run: pip install openai")
    client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    response = client.chat.completions.create(
        model=model,
        max_tokens=max_tokens,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image_b64}"}},
                {"type": "text", "text": prompt},
            ]},
        ],
    )
    return response.choices[0].message.content


def _google_vision(model: str, system: str, prompt: str, image_b64: str, max_tokens: int) -> str:
    try:
        from google import genai
        from google.genai import types
    except ImportError:
        raise ImportError("Run: pip install google-genai")
    import base64 as _b64
    client = genai.Client(api_key=os.getenv("GOOGLE_API_KEY"))
    image_bytes = _b64.b64decode(image_b64)
    response = client.models.generate_content(
        model=model,
        contents=[
            types.Part.from_bytes(data=image_bytes, mime_type="image/png"),
            prompt,
        ],
        config=types.GenerateContentConfig(
            system_instruction=system,
            max_output_tokens=max_tokens,
        ),
    )
    return response.text


def complete_with_image(
    prompt: str,
    image_b64: str,
    system: str = "",
    max_tokens: int = 1000,
    model: str = None,
) -> str:
    """Send a screenshot + text prompt to a vision-capable LLM. Works with Claude, GPT-4o, Gemini."""
    model = model or os.getenv("LLM_MODEL", "claude-sonnet-4-6")
    provider = _provider(model)
    if provider == "anthropic":
        return _anthropic_vision(model, system, prompt, image_b64, max_tokens)
    if provider == "openai":
        return _openai_vision(model, system, prompt, image_b64, max_tokens)
    if provider == "google":
        return _google_vision(model, system, prompt, image_b64, max_tokens)
    if provider == "ollama":
        return _ollama_vision(model, system, prompt, image_b64, max_tokens)
    raise ValueError(f"No vision handler for provider: {provider}")


def complete(prompt: str, system: str = "", max_tokens: int = 2000, model: str = None) -> str:
    """Call whichever LLM is configured. Falls back through providers if key missing."""
    model = model or os.getenv("LLM_MODEL", "claude-sonnet-4-6")
    provider = _provider(model)
    console.print(f"  [dim]Using {provider} / {model}[/dim]")

    if provider == "anthropic":
        return _anthropic_complete(model, system, prompt, max_tokens)
    if provider == "openai":
        return _openai_complete(model, system, prompt, max_tokens)
    if provider == "google":
        return _google_complete(model, system, prompt, max_tokens)
    if provider == "ollama":
        return _ollama_complete(model, system, prompt, max_tokens)
    raise ValueError(f"No handler for provider: {provider}")
