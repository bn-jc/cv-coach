"""The product's name and tagline, in one place.

Change them with the BRAND_NAME / BRAND_TAGLINE environment variables; the
chat, the website and the link preview text all read from here. (The
link-preview image static/og.png has the name drawn in it, so regenerate it
if the name changes.) Internal names such as CV_COACH_MODEL stay as they are.
"""
import os

NAME = (os.getenv("BRAND_NAME") or "Mbora").strip()
TAGLINE = (os.getenv("BRAND_TAGLINE") or "O seu CV pronto e a vaga certa.").strip()
