from pathlib import Path

p = Path("unitcode.py")
s = p.read_text(encoding="utf-8")
old = '''            current = updated
            self._restore_chinese(current, trace)
            rebuilt, _ = self._normalize_parts(current, [])'''
new = '''            current = updated
            rebuilt, _ = self._normalize_parts(current, [])'''
assert old in s
s = s.replace(old, new, 1)
p.write_text(s, encoding="utf-8")
print("removed stale helper call")
