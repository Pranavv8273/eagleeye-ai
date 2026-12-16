"""Syntax-check the dashboard's final inline JavaScript with Node.js."""
from html.parser import HTMLParser
from pathlib import Path
import subprocess
import tempfile


class InlineScripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "script":
            attrs = dict(attrs)
            self.current = [] if not attrs.get("src") else None

    def handle_data(self, data):
        if self.current is not None:
            self.current.append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "script" and self.current is not None:
            self.scripts.append("".join(self.current))
            self.current = None


def main():
    parser = InlineScripts()
    parser.feed(Path("index.html").read_text(encoding="utf-8"))
    scripts = [value for value in parser.scripts if value.strip()]
    if not scripts:
        raise SystemExit("No inline dashboard JavaScript found")
    with tempfile.NamedTemporaryFile(mode="w", suffix=".js", encoding="utf-8") as handle:
        handle.write(scripts[-1])
        handle.flush()
        subprocess.run(["node", "--check", handle.name], check=True)
    print("Dashboard JavaScript syntax: OK")


if __name__ == "__main__":
    main()
