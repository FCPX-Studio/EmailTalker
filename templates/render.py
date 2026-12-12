"""
Email bodies: one Jinja2 template per format and kind, <kind>.html and <kind>.txt in this folder.
HTML is autoescaped (product and customer names come from Paddle). Undefined variables raise: a typo in a
template fails the event (retried, then dead-lettered) instead of sending a broken email.
"""
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

_env = Environment(
    loader=FileSystemLoader(Path(__file__).parent),
    autoescape=select_autoescape(enabled_extensions=("html",), default_for_string=False),
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
)


def render(kind: str, **context: Any) -> tuple[str, str]:
    """
    Args:
        kind (str): Template name, e.g. "license"
        context: Template variables

    Returns:
        tuple[str, str]: (html, text)
    """
    html = _env.get_template(f"{kind}.html").render(**context)
    text = _env.get_template(f"{kind}.txt").render(**context)
    return html, text
