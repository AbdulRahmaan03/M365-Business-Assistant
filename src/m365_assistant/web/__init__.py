"""The sign-in web app on 127.0.0.1:8000: /auth/login, /auth/callback and /healthz (02 §9)."""

from m365_assistant.web.app import BROWSER_COOKIE, build_web_app, web_server

__all__ = ["BROWSER_COOKIE", "build_web_app", "web_server"]
