"""The product's name, the coach's name and the tagline, in one place.

By default the product and the coach share one name, Lena (short for
Madalena). The web address is not named anywhere: link previews use
whatever address the site is served on. Change them with environment variables:

  AGENT_NAME     coach's name               (default "Lena")
  AGENT_ARTICLE  "a" or "o", for Portuguese ("Sou a Lena") (default "a")
  BRAND_NAME     site name, only if it differs from the coach's
                 (e.g. "MeuCV" gives "Olá! Sou a *Lena*, do MeuCV.")
  BRAND_TAGLINE  one line under the name

The chat, the website and the link preview text all read from here. (The
link-preview image static/og.png has the name drawn in it, and the icons
static/icon*.svg/png and apple-touch-icon.png show the letter L, so redraw
them if the name changes.) Internal names such as CV_COACH_MODEL stay as they are.
"""
import os

AGENT = (os.getenv("AGENT_NAME") or "Lena").strip()
ARTICLE = "o" if (os.getenv("AGENT_ARTICLE") or "a").strip().lower() == "o" else "a"
NAME = (os.getenv("BRAND_NAME") or AGENT).strip()
TAGLINE = (os.getenv("BRAND_TAGLINE") or "O seu CV pronto e a vaga certa.").strip()

# True when the site has its own name (e.g. MeuCV) besides the coach's.
SEPARATE_SITE = NAME.casefold() != AGENT.casefold()

# "Olá! Sou a *Lena*." or "Olá! Sou a *Lena*, do MeuCV."
HELLO = f"Olá! Sou {ARTICLE} *{AGENT}*" + (f", do {NAME}." if SEPARATE_SITE else ".")
# Under the name in the website header.
SUBTITLE = (f"Com {ARTICLE} {AGENT} · " if SEPARATE_SITE else "") + TAGLINE.rstrip(".")
# Who the LLM is told it is.
ROLE = (f"{ARTICLE} {AGENT}, {ARTICLE} assistente do {NAME}" if SEPARATE_SITE
        else f"{ARTICLE} {AGENT}, {'um' if ARTICLE == 'o' else 'uma'} assistente")
