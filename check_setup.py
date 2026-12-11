"""Quick setup check: python check_setup.py

Verifies the Python version, packages, .env, database, and (if a key is set) lists the
Gemini models your key can use and makes one tiny test call.
"""
import importlib
import sys
from pathlib import Path

ok = True


def report(label, good, hint=""):
    global ok
    ok &= good
    print(f"[{'OK' if good else '!!'}] {label}" + (f"  ->  {hint}" if not good and hint else ""))


report(f"Python {sys.version.split()[0]}", sys.version_info >= (3, 10), "install Python 3.11 or 3.12")
for module, pip_name in (("streamlit", "streamlit"), ("dotenv", "python-dotenv"), ("pytest", "pytest"),
                         ("google.genai", "google-genai")):
    try:
        importlib.import_module(module)
        report(f"package {pip_name}", True)
    except ImportError:
        report(f"package {pip_name}", False, "pip install -r requirements.txt")

report(".env file exists", Path(".env").exists(), "copy .env.example to .env")

from config import settings  # noqa: E402

from database.seed import ensure_seeded  # noqa: E402
ensure_seeded()
report(f"database ready at {settings.database_path}", Path(settings.database_path).exists())

if settings.llm_provider == "gemini":
    if not settings.gemini_api_key or settings.gemini_api_key.startswith("your-"):
        report("GEMINI_API_KEY set", False, "put your key from Google AI Studio in .env")
    else:
        report("GEMINI_API_KEY set", True)
        try:
            from google import genai
            client = genai.Client(api_key=settings.gemini_api_key)
            names = sorted(m.name.replace("models/", "") for m in client.models.list())
            flash = [n for n in names if "flash" in n]
            print("     models with 'flash' available to your key:", ", ".join(flash[:12]) or "(none)")
            report(f"MODEL_NAME '{settings.model_name}' is available", settings.model_name in names,
                   "set MODEL_NAME in .env to one of the names listed above")
            report(f"ALT_MODEL_NAME '{settings.alt_model_name}' is available", settings.alt_model_name in names,
                   "set ALT_MODEL_NAME in .env to one of the names listed above")
            from llm.client import LLMClient
            response = LLMClient().generate("Reply with the single word OK.", [{"role": "user", "content": "ping"}],
                                            purpose="setup_check", max_tokens=20)
            report(f"test call ({response.input_tokens} in / {response.output_tokens} out tokens, "
                   f"{response.latency_ms} ms)", response.ok,
                   f"{response.error}  (if it mentions thinking, set THINKING_BUDGET= empty in .env)")
        except Exception as exc:  # network, key or quota problems
            report("Gemini reachable", False, f"{type(exc).__name__}: {str(exc)[:200]}")

print("\nAll good." if ok else "\nFix the items marked !! and run again.")
