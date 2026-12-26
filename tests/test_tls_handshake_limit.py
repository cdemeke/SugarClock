"""Every TLS client must bound its handshake.

WiFiClientSecure waits 120 s for a server that accepts the connection and then
goes silent; setTimeout() does not change that. Such a wait also holds the
network lease that glucose, weather and fleet requests share.
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
MAX_SECONDS = 15
# The reachability probe gets its own limit with the move off the main loop
# (PR #155). Remove this entry once that has merged.
EXEMPT = {"net_check.cpp"}


def strip(source):
    """Drop comments and string contents, so braces and names are only code."""
    return re.sub(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"',
                  lambda match: '""' if match[0][0] == '"' else " ", source, flags=re.DOTALL)


def rest_of_block(code, start):
    """Code from start to the brace closing the block that contains it."""
    depth = 0
    for index in range(start, len(code)):
        depth += {"{": 1, "}": -1}.get(code[index], 0)
        if depth < 0:
            return code[start:index]
    return code[start:]


def handshake_problem(code, block, name):
    """Why the client can connect without a limit, or None if it cannot."""
    use = re.search(rf"\b{name}\s*\.\s*(setHandshakeTimeout|connect)\s*\(([^;]*)\)\s*;"
                    rf"|\b(?!(?:if|while|for|switch|return)\b)(\w+)\s*\([^;{{}}]*?\b{name}\s*[,)]", block)
    if not use:
        return "never sets a handshake limit"
    if use[1] == "setHandshakeTimeout":
        # A plain number, with or without a C++ suffix such as 120UL.
        seconds = re.fullmatch(r"\s*(\d+)[uUlL]*\s*", use[2])
        if seconds and not 0 < int(seconds[1]) <= MAX_SECONDS:
            return f"handshake limit is {seconds[1]} s"
        return None
    # Handed to a helper: the helper has to set the limit before it connects.
    helper = use[3] and re.search(
        rf"\b{use[3]}\s*\([^;{{}}]*WiFiClientSecure\s*&\s*(\w+)[^;{{}}]*\)\s*\{{", code)
    if helper:
        return handshake_problem(code, rest_of_block(code, helper.end()), helper[1])
    return "is used before a handshake limit is set"


def check(source):
    """Return (number of TLS clients, problems) for one source file."""
    code = re.sub(r"#include[^\n]*", "", strip(source))
    clients, problems = 0, []
    for mention in re.finditer(r"\bWiFiClientSecure\b", code):
        after = code[mention.end():]
        if re.match(r"\s*&\s*\w+\s*[,)]", after):
            continue  # A borrowed client is checked where it is declared.
        clients += 1
        declared = re.match(r"\s+(\w+)\s*;", after)
        if not declared:
            problems.append("unrecognized WiFiClientSecure use: " + after[:40].strip())
            continue
        problem = handshake_problem(
            code, rest_of_block(code, mention.end() + declared.end()), declared[1])
        if problem:
            problems.append(f"client #{clients} ({declared[1]}) {problem}")
    return clients, problems


class TlsHandshakeLimitTests(unittest.TestCase):
    def test_every_tls_client_limits_its_handshake(self):
        found = {}
        for path in sorted([*(ROOT / "src").rglob("*.cpp"), *(ROOT / "src").rglob("*.h"),
                            *(ROOT / "include").rglob("*.h")]):
            if path.name in EXEMPT or path.name.startswith("web_assets"):
                continue
            clients, problems = check(path.read_text(encoding="utf-8"))
            if clients:
                found[path.name] = clients
            with self.subTest(source=path.name):
                self.assertEqual(problems, [])
        # Guards against the scan silently matching nothing.
        for name in ("http_client.cpp", "libre_client.cpp", "weather_client.cpp",
                     "ota_manager.cpp", "fleet_manager.cpp"):
            self.assertIn(name, found)

    def test_removing_any_limit_is_detected(self):
        for name in ("http_client.cpp", "libre_client.cpp", "weather_client.cpp",
                     "ota_manager.cpp", "fleet_manager.cpp"):
            source = (ROOT / "src" / name).read_text(encoding="utf-8")
            limits = list(re.finditer(r"\w+\.setHandshakeTimeout\([^;]*;", source))
            self.assertTrue(limits, name)
            for limit in limits:
                with self.subTest(source=name, offset=limit.start()):
                    removed = source[:limit.start()] + source[limit.end():]
                    self.assertTrue(check(removed)[1])
                    disabled = source[:limit.start()] + "// " + source[limit.start():]
                    self.assertTrue(check(disabled)[1])

    def test_late_missing_and_oversized_limits_are_detected(self):
        def problems(body):
            return check("void f() { WiFiClientSecure c; " + body + " }")[1]
        self.assertEqual(problems("c.setHandshakeTimeout(15); http.begin(c, url);"), [])
        self.assertTrue(problems("c.setTimeout(15); http.begin(c, url);"))
        self.assertTrue(problems("http.begin(c, url); c.setHandshakeTimeout(15);"))
        self.assertTrue(problems("c.connect(host, 443); c.setHandshakeTimeout(15);"))
        for seconds in ("0", "120", "120U", "120UL", "120ull"):
            self.assertTrue(problems(f"c.setHandshakeTimeout({seconds}); http.begin(c, url);"), seconds)
        self.assertEqual(problems("c.setHandshakeTimeout(15U); http.begin(c, url);"), [])
        self.assertTrue(check("auto c = std::make_unique<WiFiClientSecure>();")[1])


if __name__ == "__main__":
    unittest.main()
