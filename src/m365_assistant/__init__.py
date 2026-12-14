"""M365 Business Assistant: an AI assistant for Microsoft Teams and Microsoft 365 (pilot).

The design lives in docs/blueprint. Rules for coding agents are in AGENTS.md.
"""

import os

# Some libraries call python-dotenv's load_dotenv() when they are imported (the Teams SDK does). That would copy
# .env, secrets included, into the process environment, where libraries read names such as CLIENT_ID and
# LANGSMITH_TRACING on their own. config.py reads .env itself, so implicit loading is switched off first.
os.environ["PYTHON_DOTENV_DISABLED"] = "1"

__version__ = "0.0.1"
