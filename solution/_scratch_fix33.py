from pathlib import Path

p = Path("tests/test_staging.py")
s = p.read_text(encoding="utf-8")
old = '''class TestMappingResolution:
    @pytest.fixture(scope="class")
    def table(self) -> AliasTable:
        return AliasTable.load("member_roster")
'''
new = '''class TestMappingResolution:
    @pytest.fixture()
    def table(self) -> AliasTable:
        return AliasTable.load("member_roster")
'''
assert old in s
s = s.replace(old, new, 1)
p.write_text(s, encoding="utf-8")
print("fixture scope fixed")
