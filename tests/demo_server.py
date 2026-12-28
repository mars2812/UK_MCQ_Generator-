"""Run the real app against the fake Groq server so the interface can be looked at without an API key:  python tests/demo_server.py"""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["UKMCQ_TESTING"] = "1"                 # the demo uses fakes only: never load the real .env keys
for _k in ("GEMINI_API_KEY", "MISTRAL_API_KEY", "NVIDIA_API_KEY", "HF_TOKEN", "HUGGINGFACE_API_KEY", "LLM_PROVIDERS", "LLM_PROVIDER"): os.environ.pop(_k, None)
os.environ.update(DATA_DIR=tempfile.mkdtemp(), GROQ_API_KEY="gsk_DEMO_ONLY", MAX_API_CALLS="40")
import tests.fakes
import uvicorn
from app.main import app
uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("PORT", "8123")), log_level="warning")