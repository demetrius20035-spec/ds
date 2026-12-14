import json

from ds_orchestrator.artifacts import extract_python_blocks, replace_python_blocks, run_block
from ds_orchestrator.config import Settings
from ds_orchestrator.orchestrator import load_or_create_state, save_state
from ds_orchestrator.providers import get_provider, load_providers


def test_extract_and_replace():
    md = "a\n```python\nprint(1)\n```\nb\n```py\nprint(2)\n```\n```bash\nls\n```"
    assert extract_python_blocks(md) == ["print(1)\n", "print(2)\n"]
    out = replace_python_blocks(md, {1: "IMG"})
    assert "print(1)" in out and "print(2)" not in out and "IMG" in out and "ls" in out


def test_run_block(tmp_path):
    ok = run_block("open('x.txt','w').write('1')\n", tmp_path, "s1", 0)
    assert ok.ok and [p.name for p in ok.new_files] == ["x.txt"]
    bad = run_block("raise SystemExit('nope')\n", tmp_path, "s2", 1)
    assert not bad.ok and "nope" in bad.stderr
    slow = run_block("import time; time.sleep(5)\n", tmp_path, "s3", 2, timeout_s=1)
    assert not slow.ok and "Timeout" in slow.stderr


def test_state_follows_brief(tmp_path):
    s = Settings(root=tmp_path, work_dir=tmp_path / "work")
    brief = {"name": "j", "chapters": [{"id": "a", "title": "A", "prompt": "p1"}]}
    st = load_or_create_state(s, brief)
    st.chapters[0].status = "done"
    save_state(s, st)
    brief["chapters"].append({"id": "b", "title": "B", "prompt": "p2"})
    st = load_or_create_state(s, brief)
    assert [(c.id, c.status) for c in st.chapters] == [("a", "done"), ("b", "pending")]
    brief["chapters"][0]["prompt"] = "changed"
    st = load_or_create_state(s, brief)
    assert st.chapters[0].status == "pending"
    # old state files without prompt_hash still load
    path = tmp_path / "work" / "j" / "state.json"
    data = json.loads(path.read_text("utf-8"))
    for c in data["chapters"]:
        c.pop("prompt_hash")
    path.write_text(json.dumps(data), "utf-8")
    assert load_or_create_state(s, {"name": "j", "chapters": [{"id": "a", "title": "A", "prompt": "p1"}]}).chapters[0].status == "done"


def test_providers(tmp_path):
    assert {"deepseek", "chatgpt", "generic"} <= set(load_providers())
    (tmp_path / "providers.yaml").write_text("deepseek:\n  answer: ['.x']\n", "utf-8")
    spec = get_provider("deepseek", root=tmp_path)
    assert spec.answer == [".x"] and spec.url.startswith("https://chat.deepseek.com")
