from ds_orchestrator.textutil import (
    has_end,
    looks_truncated,
    merge_chunks,
    normalize_chapter,
    open_fence,
    parse_continue,
    strip_markers,
)


def test_markers():
    assert has_end("text\n<<<END>>>")
    assert not has_end("пиши <<<END>>> в конце" + "x" * 400)
    assert parse_continue('a <<<CONTINUE id=s2 next="Раздел 3">>>') == {"id": "s2", "next": "Раздел 3"}
    assert parse_continue("a <<<CONTINUE>>>") == {}
    assert parse_continue("nothing") is None
    assert strip_markers("abc\n<<<CONTINUE id=x>>>") == "abc"
    assert strip_markers("abc\n<<<EN") == "abc"


def test_truncation():
    assert looks_truncated("```python\nx = 1\n")  # open code block, any length
    assert not looks_truncated("коротко без точки")
    long = "Слово " * 200
    assert looks_truncated(long + "и обрыв")
    assert not looks_truncated(long + "конец.")
    assert not looks_truncated(long + "\n\n| a | b |")
    assert not looks_truncated(long + "\n\n- пункт списка")
    assert not looks_truncated(long + "\n\n```python\nx=1\n```")


def test_merge_overlap_and_code():
    prev = "Первый абзац закончился и начался второй абзац про"
    nxt = "второй абзац про архитектуру."
    assert merge_chunks(prev, nxt) == "Первый абзац закончился и начался второй абзац про архитектуру."
    prev = "Код:\n\n```python\nimport os\nprint(1)"
    nxt = "```python\nprint(2)\n```\nГотово."
    merged = merge_chunks(prev, nxt)
    assert merged.count("```python") == 1
    assert "print(1)\nprint(2)\n```" in merged
    assert merge_chunks("Конец раздела.", "Продолжаю:\n## Дальше") == "Конец раздела.\n\n## Дальше"


def test_open_fence():
    assert open_fence("```\na")
    assert not open_fence("```\na\n```")


def test_normalize_chapter():
    md = "# Введение\n\nТекст\n\n# Раздел\n\n## Подраздел\n\n```python\n# comment\n```"
    out = normalize_chapter(md)
    assert out.startswith("Текст")
    assert "### Раздел" in out and "#### Подраздел" in out
    assert "# comment" in out and "### comment" not in out
