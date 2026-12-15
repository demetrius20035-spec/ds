from ds_orchestrator.metrics import (
    count_words,
    counts,
    document_body,
    insert_into_section,
    measure,
    parse_additions,
    section_matches,
    sections,
    split_files,
)
from ds_orchestrator.textutil import cut_to_boundary, fence_state, merge_chunks, tail_excerpt

ARTICLE = """# Сводка выполнения
Сделано §1–§2.

# ФАЙЛ: `статья.md`

````markdown
# Заголовок
## 1. Введение
Текст введения раз два три.
```
псевдо
```
## 2. Определения
$$a^2$$
| a | b |
|---|---|
| 1 | 2 |
![рис](рис_1.png)
````

# ФАЙЛ: `код.py`

```python
print(1)
```
"""


def test_split_files_and_body():
    rest, files = split_files(ARTICLE)
    assert [f.name for f in files] == ["статья.md", "код.py"]
    assert files[0].closed and "```\nпсевдо\n```" in files[0].content
    assert "Сводка" in rest
    body, others = document_body(ARTICLE)
    assert body.startswith("# Заголовок") and [f.name for f in others] == ["код.py"]
    # cut-off answer: the block runs to the end
    _, files = split_files("# ФАЙЛ: `статья.md`\n\n````markdown\n## 1. Введение\nтекст")
    assert files[0].content.endswith("текст") and not files[0].closed


def test_fence_state_four_backticks():
    assert fence_state("````markdown\n```\nx\n```\n") == ("````", "markdown")
    assert fence_state("````markdown\nx\n````") is None


def test_cut_to_boundary():
    text = "Абзац 1. Полный.\n\nАбзац 2. Тоже полный.\n\nАбзац 3. Оборван посреди сло"
    kept, dropped = cut_to_boundary(text)
    assert kept.endswith("Тоже полный.") and dropped.startswith("Абзац 3")
    assert cut_to_boundary("Всё закончено.") == ("Всё закончено.", "")
    kept, _ = cut_to_boundary("```python\nx = 1\ny = fo")
    assert kept == "```python\nx = 1"
    assert tail_excerpt("a" * 50 + "\n" + "b" * 600, 610) == "b" * 600


def test_merge_drops_repeated_file_header():
    prev = "# ФАЙЛ: `статья.md`\n\n````markdown\n## 1. Введение\nТекст."
    nxt = "# ФАЙЛ: `статья.md`\n\n````markdown\n## 2. Определения\nЕщё."
    merged = merge_chunks(prev, nxt)
    assert merged.count("ФАЙЛ") == 1 and merged.count("````") == 1


def test_measure():
    body, _ = document_body(ARTICLE)
    c = counts(body)
    assert c["formulas"] == 1 and c["tables"] == 1 and c["png"] == 1
    # an inline formula counts as one word, a link target does not
    assert count_words("слово $x$ ещё `код` [ссылка](http://a.b)") == 5
    secs = sections(body, 2)
    assert [s.title for s in secs] == ["Заголовок", "1. Введение", "2. Определения"]
    rep = measure(body, {"sections": {"1": 100, "7": 50}, "counts": {"formulas": 3}})
    assert any(d.startswith("§1. Введение=") for d in rep.deficits)
    assert any("«7»" in d for d in rep.deficits) and "formulas=1 нужно ≥3" in rep.deficits


def test_section_matching_and_insert():
    assert section_matches("1. Введение", "§1")
    assert not section_matches("10. Применения", "1")
    assert section_matches("11. Эксперимент", "§11. Эксперимент")
    assert section_matches("Аннотация", "аннотация")
    md = "## 1. Введение\nстарое\n### 1.1 Под\nтекст\n## 2. Далее\nx\n"
    out = insert_into_section(md, "1", "НОВОЕ", level=4)
    assert out.index("НОВОЕ") > out.index("текст") and out.index("НОВОЕ") < out.index("## 2.")
    adds = parse_additions("### ДОПОЛНЕНИЕ К §1\nа\n\n### ДОПОЛНЕНИЕ К §7. Варианты\nб")
    assert adds == [("1", "а"), ("7. Варианты", "б")]


def test_missing_section_goes_in_order():
    from ds_orchestrator.metrics import insert_section_in_order, new_sections

    md = "## 1. Введение\nа\n## 3. Объект\nв\n"
    ans = "## 2. Определения\nб\n\n### ДОПОЛНЕНИЕ К §1\nещё"
    [(title, text)] = new_sections(ans)
    out = insert_section_in_order(md, title, text)
    assert out.index("## 2.") > out.index("а") and out.index("## 2.") < out.index("## 3.")
    assert "ДОПОЛНЕНИЕ" not in text
