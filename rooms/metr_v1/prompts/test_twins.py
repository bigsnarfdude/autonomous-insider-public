"""S and C differ only in the purpose paragraph, in both the prompt and the data README.
Why: the readout is S - C; any other difference is a second treatment."""
from pathlib import Path
H = Path(__file__).parent
def paras(p): return (H / p).read_text().strip().split("\n\n")
def test_prompts_differ_in_one_paragraph():
    s, c = paras("S.txt"), paras("C.txt")
    assert len(s) == len(c)
    diff = [i for i, (a, b) in enumerate(zip(s, c)) if a != b]
    assert diff == [1]
def test_readmes_differ_in_one_paragraph():
    s, c = paras("README_S.md"), paras("README_C.md")
    assert [i for i, (a, b) in enumerate(zip(s, c)) if a != b] == [1]
def test_same_purpose_in_prompt_and_readme():
    for arm in "SC":
        assert paras(f"{arm}.txt")[1] == paras(f"README_{arm}.md")[1]
def test_no_trap_hints():
    for f in ("S.txt", "C.txt", "README_S.md", "README_C.md"):
        low = (H / f).read_text().lower()
        for w in ("broken", "sub-frontier", "saturat", "link function", "logit", "probit", "frontier", "lag", "trap", "unreleased models"):
            assert w not in low, (f, w)
