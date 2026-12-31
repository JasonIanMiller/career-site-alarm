"""A small, forgiving HTML tree on the standard library's parser. Nothing is executed."""

from __future__ import annotations

from html.parser import HTMLParser

_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
         "source", "track", "wbr"}
_HIDDEN = {"script", "style", "template", "noscript", "head"}
_BLOCK = {"address", "article", "aside", "br", "dd", "div", "dl", "dt", "fieldset",
          "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "li",
          "main", "nav", "ol", "p", "section", "table", "tbody", "td", "th", "tr", "ul"}
_SELF_NESTING_ENDS = {"li": {"ul", "ol"}, "p": {"div", "td", "li", "section"},
                      "tr": {"table"}, "td": {"tr", "table"}, "option": {"select"}}


class Node:
    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag, attrs=(), parent=None):
        self.tag = tag
        self.attrs = {k: (v or "") for k, v in attrs}
        self.children = []
        self.parent = parent

    @property
    def classes(self) -> list[str]:
        return self.attrs.get("class", "").split()

    def walk(self):
        """Every node and text string below this one, in page order."""
        stack = list(reversed(self.children))
        while stack:
            item = stack.pop()
            yield item
            if isinstance(item, Node):
                stack.extend(reversed(item.children))

    def nodes(self, tag=None, cls=None):
        for item in self.walk():
            if isinstance(item, Node) and (tag is None or item.tag == tag) \
                    and (cls is None or cls in item.classes):
                yield item

    def ancestor(self, tag):
        node = self.parent
        while node is not None and node.tag != tag:
            node = node.parent
        return node

    def text(self) -> str:
        return " ".join(" ".join(self.strings()).split())

    def strings(self):
        """Visible text pieces, in page order."""
        stack = list(reversed(self.children))
        while stack:
            item = stack.pop()
            if isinstance(item, str):
                if item.strip():
                    yield " ".join(item.split())
            elif item.tag not in _HIDDEN:
                stack.extend(reversed(item.children))

    def lines(self) -> list[str]:
        """Visible text, split where a browser would start a new line."""
        out, current = [], []

        def flush():
            line = " ".join(" ".join(current).split())
            if line:
                out.append(line)
            current.clear()

        # An explicit stack: a hostile page can nest deeper than Python recurses.
        stack = [(child, False) for child in reversed(self.children)]
        while stack:
            item, closing = stack.pop()
            if closing:
                flush()
            elif isinstance(item, str):
                current.append(item)
            elif item.tag not in _HIDDEN:
                if item.tag in _BLOCK:
                    flush()
                    stack.append((item, True))
                stack.extend((child, False) for child in reversed(item.children))
        flush()
        return out


class _Builder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root")
        self.here = self.root

    def handle_starttag(self, tag, attrs):
        if tag in _SELF_NESTING_ENDS:
            node = self.here
            while node.parent is not None and node.tag not in _SELF_NESTING_ENDS[tag]:
                if node.tag == tag:
                    self.here = node.parent
                    break
                node = node.parent
        node = Node(tag, attrs, self.here)
        self.here.children.append(node)
        if tag not in _VOID:
            self.here = node

    def handle_startendtag(self, tag, attrs):
        self.here.children.append(Node(tag, attrs, self.here))

    def handle_endtag(self, tag):
        node = self.here
        while node.parent is not None:
            if node.tag == tag:
                self.here = node.parent
                return
            node = node.parent

    def handle_data(self, data):
        self.here.children.append(data)


def parse_html(text: str) -> Node:
    builder = _Builder()
    builder.feed(text)
    builder.close()
    return builder.root
