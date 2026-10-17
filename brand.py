"""The site's name, the coach's name and the tagline, in one place.

The site (MeuCV) is what people type and share; the coach (Lena) is who talks
to them in the chat. Change them with environment variables:

  BRAND_NAME     site name                 (default "MeuCV")
  AGENT_NAME     coach's name              (default "Lena")
  AGENT_ARTICLE  "a" or "o", for Portuguese ("Sou a Lena") (default "a")
  BRAND_TAGLINE  one line under the name

The chat, the website and the link preview text all read from here. (The
link-preview image static/og.png has the names drawn in it, so regenerate it
if they change.) Internal names such as CV_COACH_MODEL stay as they are.
"""
import os

NAME = (os.getenv("BRAND_NAME") or "MeuCV").strip()
AGENT = (os.getenv("AGENT_NAME") or "Lena").strip()
ARTICLE = "o" if (os.getenv("AGENT_ARTICLE") or "a").strip().lower() == "o" else "a"
TAGLINE = (os.getenv("BRAND_TAGLINE") or "O seu CV pronto e a vaga certa.").strip()

# "Olá! Sou a *Lena*, do MeuCV."
HELLO = f"Olá! Sou {ARTICLE} *{AGENT}*, do {NAME}."
