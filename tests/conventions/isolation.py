"""m8.api is convention-free: nothing in it may import m8.conventions or hard-code 0xFE."""
import ast
import pathlib
import unittest

API = pathlib.Path(__file__).parent.parent.parent / "m8" / "api"
TOOLS = pathlib.Path(__file__).parent.parent.parent / "m8" / "tools"


def _modules(*roots):
    for root in roots:
        yield from sorted(root.rglob("*.py"))


class TestApiIsConventionFree(unittest.TestCase):
    def test_api_and_tools_never_import_conventions(self):
        for path in _modules(API, TOOLS):
            for node in ast.walk(ast.parse(path.read_text())):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                for name in names:
                    self.assertFalse(name.startswith("m8.conventions"),
                                     f"{path.name} imports {name}: conventions flow one way")

    def test_api_does_not_give_0xfe_a_meaning(self):
        for path in _modules(API):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Constant) and node.value == 0xFE and not isinstance(node.value, bool):
                    self.fail(f"{path.name}:{node.lineno} uses 0xFE; that reserved slot is a convention (m8.conventions.SILENT)")


if __name__ == "__main__":
    unittest.main()
